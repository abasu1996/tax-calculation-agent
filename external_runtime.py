"""Execute configured HTTP/MCP tools. Credentials never become model arguments."""
import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import urlsplit, quote, quote_plus, parse_qsl
import httpx
import httpcore
from jsonschema import Draft202012Validator
from langchain_core.tools import StructuredTool
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.client.sse import sse_client
from connection_models import check_schema
from connections import get_connection, get_external_tool, store_discovery

MAX_RESPONSE_BYTES=256_000
MAX_RESULT_CHARS=3000
MAX_MCP_TOOLS=200

class ExternalToolError(Exception):
    pass


@dataclass(frozen=True)
class ExternalResult:
    text: str
    data: object

def origin(url):
    parsed=urlsplit(str(url))
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme=='https' else 80)

async def validate_destination(url, config):
    if origin(url)!=origin(config['url']):
        raise ExternalToolError('Requests must stay on the configured server origin.')
    parsed=urlsplit(str(url))
    if parsed.username or parsed.password or parsed.scheme not in {'https','http'}:
        raise ExternalToolError('Invalid destination.')
    addresses=await asyncio.get_running_loop().getaddrinfo(parsed.hostname,parsed.port or (443 if parsed.scheme=='https' else 80),type=socket.SOCK_STREAM)
    for address in addresses:
        ip=ipaddress.ip_address(address[4][0])
        if getattr(ip,'ipv4_mapped',None): ip=ip.ipv4_mapped
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise ExternalToolError('Metadata, link-local and reserved destinations are not allowed.')
        if not ip.is_global and not config['allow_private_network']:
            raise ExternalToolError('Enable private-network access for this local or private endpoint.')
    if parsed.scheme=='http' and config.get('_credential') and any(ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ExternalToolError('Use HTTPS when sending credentials to a public server.')
    return addresses

def auth(config):
    headers={};params={}
    secret=config.get('_credential','')
    if config['auth_type']=='bearer': headers['Authorization']='Bearer '+secret
    elif config['auth_type']=='header': headers[config['auth_name']]=secret
    elif config['auth_type']=='query': params[config['auth_name']]=secret
    return headers,params

class PinnedBackend(httpcore.AsyncNetworkBackend):
    """Connect to the validated IP, retaining HTTP core's original TLS server name."""
    def __init__(self, config):
        self.config=config
        self.backend=httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        expected=urlsplit(self.config['url'])
        if host.lower()!=expected.hostname.lower() or port!=(expected.port or (443 if expected.scheme=='https' else 80)):
            raise ExternalToolError('Connection destination changed.')
        addresses=await validate_destination(self.config['url'],self.config)
        # Pin the actual connection to a checked address to prevent DNS rebinding.
        return await self.backend.connect_tcp(addresses[0][4][0],port,timeout=timeout,
                                               local_address=local_address,socket_options=socket_options)

    async def connect_unix_socket(self, *args, **kwargs):
        raise ExternalToolError('Unix sockets are not supported.')

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)

def client_for(config, headers=None, timeout=None, auth=None, **kwargs):
    async def guard(request):
        await validate_destination(request.url,config)
    transport=httpx.AsyncHTTPTransport(retries=0)
    # HTTPX 0.28 has no public network_backend argument; this adapter is pinned and integration-tested.
    transport._pool._network_backend=PinnedBackend(config)
    return httpx.AsyncClient(transport=transport, headers=headers or {}, timeout=httpx.Timeout(20,read=30),
                             follow_redirects=False, trust_env=False, event_hooks={'request':[guard]})

def safe_text(value, secret, limit=MAX_RESULT_CHARS):
    text=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
    if secret:
        for encoded in {secret,quote(secret,safe=''),quote_plus(secret,safe=''),json.dumps(secret)[1:-1]}:
            text=text.replace(encoded,'[redacted]')
    if limit is not None and len(text)>limit:
        text=text[:limit-40]+'\n[Response truncated]'
    return text

@asynccontextmanager
async def mcp_session(config):
    headers,_=auth(config)
    if config['transport']=='streamable_http':
        async with client_for(config,headers) as client:
            async with streamable_http_client(config['url'],http_client=client) as (read,write,_):
                async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=25)) as session:
                    await session.initialize()
                    yield session
    else:
        def factory(**kwargs):
            return client_for(config,**kwargs)
        async with sse_client(config['url'],headers=headers,httpx_client_factory=factory) as (read,write):
            async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=25)) as session:
                await session.initialize()
                yield session

async def discover_mcp(connection_id):
    config=get_connection(connection_id,with_secret=True)
    if config['kind']!='mcp': raise ExternalToolError('Tool discovery is only for MCP connections.')
    try:
        async with asyncio.timeout(40):
            async with mcp_session(config) as session:
                discovered=[];cursor=None;seen=set()
                while True:
                    page=await session.list_tools(cursor=cursor)
                    for item in page.tools:
                        secret=config.get('_credential','')
                        if secret and secret in item.model_dump_json():
                            raise ExternalToolError('MCP server reflected a credential in tool metadata; import rejected.')
                        check_schema(item.inputSchema)
                        if item.name in seen: raise ExternalToolError('MCP server returned duplicate tool names.')
                        seen.add(item.name)
                        discovered.append({'name':item.name,'description':(item.description or item.name)[:1000],
                                           'input_schema':item.inputSchema})
                    if len(discovered)>MAX_MCP_TOOLS:
                        raise ExternalToolError(f'Import supports up to {MAX_MCP_TOOLS} MCP tools per server.')
                    if not page.nextCursor: break
                    if page.nextCursor==cursor: raise ExternalToolError('MCP pagination did not advance.')
                    cursor=page.nextCursor
        return store_discovery(connection_id,config['revision'],discovered)
    except ExternalToolError:
        raise
    except Exception:
        raise ExternalToolError('MCP discovery failed. Check the endpoint, transport, credentials and input schemas.') from None

async def execute_external_tool(external_id, arguments, *, manual_test=False, include_data=False):
    info=get_external_tool(external_id)
    if not info or (not manual_test and not info['available']):
        raise ExternalToolError('This tool is disabled or no longer available.')
    config=get_connection(info['connection_id'],with_secret=True)
    if not config['enabled']: raise ExternalToolError('Enable this connection before calling its tools.')
    if len(json.dumps(arguments))>30000: raise ExternalToolError('Tool arguments exceed 30 KB.')
    if not Draft202012Validator(info['input_schema']).is_valid(arguments):
        raise ExternalToolError('Arguments do not match the tool input schema.')
    try:
        async with asyncio.timeout(40):
            if config['kind']=='http':
                values=dict(arguments);url=config['url']
                for name in re.findall(r'\{([A-Za-z_][A-Za-z0-9_]*)\}',urlsplit(url).path):
                    value=values.pop(name)
                    if isinstance(value,(dict,list)) or str(value) in {'.','..'}:
                        raise ExternalToolError('Path inputs must be scalar values, not traversal segments.')
                    url=url.replace('{'+name+'}',quote(str(value),safe=''))
                headers,credentials=auth(config)
                params=values if config['method'] in {'GET','DELETE'} else {}
                params={**dict(parse_qsl(urlsplit(url).query)),**params,**credentials}
                body=values if config['method'] not in {'GET','DELETE'} else None
                async with client_for(config,headers) as client:
                    async with client.stream(config['method'],url,params=params,json=body) as response:
                        if not 200<=response.status_code<300:
                            raise ExternalToolError(f'API returned HTTP {response.status_code}. Check its settings and credentials.')
                        chunks=[];size=0
                        async for chunk in response.aiter_bytes():
                            size+=len(chunk)
                            if size>MAX_RESPONSE_BYTES: raise ExternalToolError('API response exceeds 256 KB. Narrow the request.')
                            chunks.append(chunk)
                        raw=b''.join(chunks).decode('utf-8',errors='replace')
                        try: result=json.loads(raw)
                        except ValueError: result=raw
                if config['response_path']:
                    for part in config['response_path'].split('.'):
                        result=result[int(part)] if isinstance(result,list) else result[part]
            else:
                async with mcp_session(config) as session:
                    response=await session.call_tool(info['remote_name'],arguments)
                    if response.isError: raise ExternalToolError('The MCP tool reported an error. Check the inputs and server.')
                    result=response.structuredContent
                    if result is None:
                        result='\n'.join(item.text for item in response.content if item.type=='text')
                        if not result: result='Tool completed without a text result.'
            secret=config.get('_credential','')
            display=safe_text(result,secret)
            if not include_data:
                return display
            full=safe_text(result,secret,limit=None)
            data=None
            if len(full.encode('utf-8'))<=MAX_RESPONSE_BYTES:
                try: data=json.loads(full)
                except ValueError: data=full
            return ExternalResult(display,data)
    except ExternalToolError:
        raise
    except Exception:
        raise ExternalToolError('Tool call failed. Check the endpoint, credentials, inputs and response path.') from None

def build_external_tool(info):
    async def invoke(**arguments):
        try:
            text=await execute_external_tool(info['id'],arguments)
            return text,{'external':True,'ok':True,'text':text}
        except ExternalToolError as error:
            return str(error),{'external':True,'ok':False,'text':str(error)}
    return StructuredTool.from_function(coroutine=invoke,name=info['id'],
        description=f"{info['name']}: {info['description']}",args_schema=info['input_schema'],
        response_format='content_and_artifact')
