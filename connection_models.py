"""Public connection settings. Secret input is write-only."""
import json
import re
from typing import Literal
from urllib.parse import urlsplit, parse_qsl
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

EMPTY_SCHEMA = {'type':'object', 'properties':{}, 'additionalProperties':False}

def check_schema(schema):
    if len(json.dumps(schema)) > 30000 or schema.get('type') != 'object':
        raise ValueError('Input schema must be a JSON object schema under 30 KB.')
    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {'$ref', '$dynamicRef'} and (not isinstance(item, str) or not item.startswith('#')):
                    raise ValueError('Only local JSON schema references are supported.')
                if key == '$id':
                    raise ValueError('Schema $id is not supported.')
                visit(item)
        elif isinstance(value,list):
            for item in value:
                visit(item)
    visit(schema)
    Draft202012Validator.check_schema(schema)
    return schema

class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=2,max_length=80)
    kind: Literal['http','mcp'] = 'http'
    url: str = Field(min_length=8,max_length=2000)
    enabled: bool = True
    allow_private_network: bool = False
    auth_type: Literal['none','bearer','header','query'] = 'none'
    auth_name: str = Field(default='',max_length=80)
    credential: SecretStr | None = None
    clear_credential: bool = False
    method: Literal['GET','POST','PUT','PATCH','DELETE'] = 'GET'
    description: str = Field(default='',max_length=1000)
    result_note: str = Field(default='',max_length=300)
    input_schema: dict = Field(default_factory=lambda:dict(EMPTY_SCHEMA))
    response_path: str = Field(default='',max_length=200)
    transport: Literal['streamable_http','sse'] = 'streamable_http'

    @model_validator(mode='after')
    def validate_config(self):
        url=urlsplit(self.url)
        if url.scheme not in {'http','https'} or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError('Use an HTTP(S) endpoint without embedded credentials or fragments.')
        if '{' in url.netloc or '}' in url.netloc:
            raise ValueError('Hostnames cannot contain input placeholders.')
        try:
            url.port
        except ValueError:
            raise ValueError('Invalid endpoint port.') from None
        if any(re.search(r'key|token|secret|password|signature|authorization',key,re.I) for key,_ in parse_qsl(url.query)):
            raise ValueError('Put credentials in the authentication fields, not in the URL.')
        if self.auth_type in {'header','query'} and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,79}',self.auth_name):
            raise ValueError('Set a valid authentication header or query parameter name.')
        if self.auth_type=='header' and self.auth_name.lower() in {'host','content-length','transfer-encoding','connection','cookie'}:
            raise ValueError('This authentication header is not supported.')
        if self.kind=='mcp' and self.auth_type=='query':
            raise ValueError('MCP supports bearer tokens or API-key headers, not query authentication.')
        if self.credential is not None:
            value=self.credential.get_secret_value()
            if not value or len(value)>8192 or '\n' in value or '\r' in value:
                raise ValueError('Credential must be a nonempty single line of at most 8192 characters.')
        if self.kind=='http':
            if len(self.description.strip())<10:
                raise ValueError('Describe what this API tool does in at least 10 characters.')
            try:
                check_schema(self.input_schema)
            except Exception:
                raise ValueError('Invalid input schema. Use an object schema with only local references.') from None
            placeholders=set(re.findall(r'\{([A-Za-z_][A-Za-z0-9_]*)\}',url.path))
            if not placeholders <= set(self.input_schema.get('required',[])):
                raise ValueError('Every path placeholder must be a required input property.')
            if not placeholders <= set(self.input_schema.get('properties',{})):
                raise ValueError('Every path placeholder must appear in the input schema.')
            if self.auth_type=='query' and self.auth_name in self.input_schema.get('properties',{}):
                raise ValueError('Do not include the credential parameter in the input schema.')
        elif '{' in self.url or '}' in self.url:
            raise ValueError('MCP URLs cannot contain placeholders.')
        return self

class ConnectionUpdate(ConnectionInput):
    revision: int = Field(ge=1)

class ToolToggle(BaseModel):
    enabled: bool
    revision: int = Field(ge=1)

class ToolTest(BaseModel):
    arguments: dict = Field(default_factory=dict)
