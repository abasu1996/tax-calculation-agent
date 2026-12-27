import React, {useEffect, useState} from 'react';

const schemaExample={type:'object',properties:{q:{type:'string',description:'City and country, for example Bengaluru, India'}},required:['q'],additionalProperties:false};
const fresh=()=>({name:'',kind:'http',url:'',enabled:true,allow_private_network:false,auth_type:'none',auth_name:'',credential:'',method:'GET',description:'',result_note:'',input_schema:schemaExample,response_path:'',transport:'streamable_http'});
const fields=['name','kind','url','enabled','allow_private_network','auth_type','auth_name','method','description','result_note','input_schema','response_path','transport'];
function settings(value){return Object.fromEntries(fields.map(key=>[key,value[key]]));}
async function api(url,options={}){
  const response=await fetch(url,{...options,headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(60000)});
  const data=await response.json();
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'Check the connection settings and try again.');
  return data;
}

export default function Connections({onCatalogChange}) {
  const [items,setItems]=useState([]),[tools,setTools]=useState([]),[selected,setSelected]=useState(null);
  const [draft,setDraft]=useState(fresh),[schema,setSchema]=useState(JSON.stringify(schemaExample,null,2));
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [testTool,setTestTool]=useState(''),[args,setArgs]=useState('{}'),[output,setOutput]=useState(null);
  const saved=items.find(item=>item.id===selected);
  const dirty=Boolean(draft.credential)||(saved?JSON.stringify(settings(saved))!==JSON.stringify(settings(draft))||schema!==JSON.stringify(saved.input_schema,null,2):Boolean(draft.name||draft.url||draft.description));
  const connectionTools=tools.filter(item=>item.connection_id===selected);
  const testInfo=connectionTools.find(item=>item.id===testTool);
  function edit(item){setSelected(item.id);setDraft({...settings(item),credential:''});setSchema(JSON.stringify(item.input_schema,null,2));setError('');setNotice('');setOutput(null);setTestTool('');setArgs('{}');}
  function add(){setSelected(null);setDraft(fresh());setSchema(JSON.stringify(schemaExample,null,2));setError('');setNotice('');setOutput(null);setTestTool('');}
  function change(key,value){setDraft(current=>({...current,[key]:value}));setNotice('');}
  async function load(){
    setBusy(true);setError('');
    try{const data=await api('/api/connections');setItems(data.connections);setTools(data.tools);}
    catch(err){setError(err.message);}finally{setBusy(false);}
  }
  useEffect(()=>{load();},[]);
  async function save(event){
    event.preventDefault();setError('');setNotice('');
    let parsed;
    try{parsed=draft.kind==='http'?JSON.parse(schema):{type:'object',properties:{}};}catch{setError('Input schema must be valid JSON.');return;}
    setBusy(true);
    try{
      const body={...settings(draft),input_schema:parsed,credential:draft.credential||null};
      if(selected)body.revision=saved.revision;
      const result=await api(selected?`/api/connections/${selected}`:'/api/connections',{method:selected?'PUT':'POST',body:JSON.stringify(body)});
      const data=await api('/api/connections');setItems(data.connections);setTools(data.tools);edit(result);
      setNotice(result.kind==='mcp'?'Saved. Discover tools, then enable the ones agents may call.':'Saved. Test the API, then enable its tool for agents.');
      onCatalogChange();
    }catch(err){setError(err.message);}finally{setBusy(false);}
  }
  async function discover(){
    setBusy(true);setError('');setNotice('');setOutput(null);
    try{const result=await api(`/api/connections/${selected}/discover`,{method:'POST'});setTools(current=>[...current.filter(item=>item.connection_id!==selected),...result]);setNotice(`Discovered ${result.length} tools. New or changed tools start disabled.`);onCatalogChange();}
    catch(err){setError(err.message);}finally{setBusy(false);}
  }
  async function toggle(item){
    setBusy(true);setError('');
    try{const result=await api(`/api/connections/tools/${item.id}`,{method:'PATCH',body:JSON.stringify({enabled:!item.enabled,revision:item.revision})});setTools(current=>current.map(tool=>tool.id===result.id?result:tool));setNotice(result.enabled?'Tool enabled. Assign it to an agent in Agents & skills.':'Tool disabled. Agents using it will be excluded from routing.');onCatalogChange();}
    catch(err){setError(err.message);}finally{setBusy(false);}
  }
  async function test(event){
    event.preventDefault();setError('');setOutput(null);
    let argumentsValue;
    try{argumentsValue=JSON.parse(args);if(!argumentsValue||Array.isArray(argumentsValue)||typeof argumentsValue!=='object')throw new Error();}catch{setError('Test inputs must be a JSON object.');return;}
    setBusy(true);
    try{setOutput((await api(`/api/connections/tools/${testTool}/test`,{method:'POST',body:JSON.stringify({arguments:argumentsValue})})).result);}
    catch(err){setError(err.message);}finally{setBusy(false);}
  }
  return <div className="library-body"><aside className="library-index"><div className="library-index-title"><h2>Connections</h2><button type="button" onClick={add} disabled={busy||dirty}>+ Add</button></div><p className="connection-hint">Connect once. Assign tools to any specialist.</p><div className="library-list">{items.map(item=><button key={item.id} type="button" className={'library-item '+(selected===item.id?'selected':'')} onClick={()=>edit(item)} disabled={busy||dirty}><span className="library-item-head"><span className="library-kind">{item.kind==='http'?'HTTP API':'MCP server'}</span><span className={'library-state '+(item.enabled?'on':'')}>{item.enabled?'Enabled':'Disabled'}</span></span><strong>{item.name}</strong><span className="connection-address">{item.url}</span><small>{item.has_credential?'Credential stored':'No stored credential'}</small></button>)}</div>{!items.length&&<p className="connection-hint">No connections yet. Start with an API endpoint or remote MCP server.</p>}<div className="library-explainer"><strong>Credentials stay on the server</strong><p>Secrets are encrypted locally and injected into requests. They are never included in the tool inputs sent to the model.</p><p>Remote MCP supports Streamable HTTP and SSE. Local stdio commands and interactive OAuth login are not supported here.</p></div></aside>
    <div className="library-content"><form className="library-editor" onSubmit={save}><div className="library-editor-title"><div><h2>{selected?'Configure connection':'Connect an API or MCP server'}</h2><p>Save the endpoint and authentication, then choose which tools agents can call.</p></div></div>
      <fieldset disabled={busy}><legend className="sr-label">Connection configuration</legend><div className="library-two"><div><label htmlFor="connection-name">Connection name</label><input id="connection-name" value={draft.name} onChange={e=>change('name',e.target.value)} minLength={2} maxLength={80} required placeholder="Weather service"/></div><div><label htmlFor="connection-kind">Connection type</label><select id="connection-kind" value={draft.kind} onChange={e=>change('kind',e.target.value)}><option value="http">HTTP API</option><option value="mcp">MCP server</option></select></div></div>
      <label htmlFor="connection-url">Endpoint URL</label><input id="connection-url" type="text" value={draft.url} onChange={e=>change('url',e.target.value)} required maxLength={2000} placeholder={draft.kind==='http'?'https://api.example.com/weather':'https://example.com/mcp'}/><p className="connection-hint">Use the credential fields below for secrets. Path inputs may use {'{city}'} in HTTP URLs.</p>
      {draft.kind==='http'?<><div className="library-two"><div><label htmlFor="connection-method">HTTP method</label><select id="connection-method" value={draft.method} onChange={e=>change('method',e.target.value)}>{['GET','POST','PUT','PATCH','DELETE'].map(method=><option key={method}>{method}</option>)}</select></div><div><label htmlFor="response-path">Response path (optional)</label><input id="response-path" value={draft.response_path} onChange={e=>change('response_path',e.target.value)} placeholder="data.current"/></div></div><label htmlFor="connection-description">What does this tool do?</label><textarea id="connection-description" value={draft.description} onChange={e=>change('description',e.target.value)} rows={2} required minLength={10} maxLength={1000} placeholder="Retrieve current weather for a city. Input q is a city and country."/><label htmlFor="input-schema">Input JSON schema</label><textarea id="input-schema" className="connection-code" value={schema} onChange={e=>{setSchema(e.target.value);setNotice('');}} rows={9} required spellCheck={false}/><p className="connection-hint">GET and DELETE inputs become query parameters. POST, PUT and PATCH inputs become a JSON body. Required path inputs replace URL placeholders. Do not declare credentials as inputs.</p></>:<><label htmlFor="mcp-transport">MCP transport</label><select id="mcp-transport" value={draft.transport} onChange={e=>change('transport',e.target.value)}><option value="streamable_http">Streamable HTTP</option><option value="sse">SSE (legacy)</option></select></>}
      <label htmlFor="connection-result-note">Result note (optional)</label><textarea id="connection-result-note" value={draft.result_note||''} onChange={e=>change('result_note',e.target.value)} rows={2} maxLength={300} placeholder="These results come from a historical demonstration dataset."/><p className="connection-hint">Shown with every answer from this connection. Use it for source context or important limitations.</p>
      <div className="connection-auth"><h3>Authentication</h3><label htmlFor="auth-type">Authentication method</label><select id="auth-type" value={draft.auth_type} onChange={e=>change('auth_type',e.target.value)}><option value="none">No authentication</option><option value="bearer">Bearer token</option><option value="header">API key in header</option>{draft.kind==='http'&&<option value="query">API key in query parameter</option>}</select>{['header','query'].includes(draft.auth_type)&&<><label htmlFor="auth-name">{draft.auth_type==='header'?'Header name':'Query parameter name'}</label><input id="auth-name" value={draft.auth_name} onChange={e=>change('auth_name',e.target.value)} required placeholder={draft.auth_type==='header'?'X-API-Key':'key'}/></>}{draft.auth_type!=='none'&&<><label htmlFor="connection-secret">Credential {saved?.has_credential?'(leave blank to keep stored value)':''}</label><input id="connection-secret" type="password" autoComplete="new-password" value={draft.credential} onChange={e=>change('credential',e.target.value)} required={!saved?.has_credential} placeholder={saved?.has_credential?'Stored securely — enter a replacement to rotate':'Paste API key or access token'}/><p className="connection-hint">Changing the endpoint or authentication method requires re-entering the credential. Selecting No authentication removes it.</p></>}</div>
      <label className="library-enable"><input type="checkbox" checked={draft.allow_private_network} onChange={e=>change('allow_private_network',e.target.checked)}/><span><strong>Allow this local or private-network endpoint</strong><small>Enable for localhost MCP servers or internal APIs you trust.</small></span></label><label className="library-enable"><input type="checkbox" checked={draft.enabled} onChange={e=>change('enabled',e.target.checked)}/><span><strong>Enable connection</strong><small>Disabling it makes all its tools unavailable to agents.</small></span></label>
      </fieldset>{error&&<p className="error" role="alert">{error}</p>}{notice&&<p className="library-notice" role="status">{notice}</p>}<div className="library-actions"><span>{dirty?'Unsaved changes':selected?`Saved · Version ${saved.revision}`:'New connection'}</span>{dirty&&<button type="button" className="library-secondary" disabled={busy} onClick={()=>saved?edit(saved):add()}>Discard changes</button>}<button className="library-primary" disabled={busy}>{busy?'Working…':'Save connection'}</button></div></form>
      {selected&&<section className="library-test"><div className="connection-tools-heading"><div><h2>Tools from this connection</h2><p className="connection-hint">Enabled tools can be assigned to agents and called automatically. Test calls execute the real operation, including any writes.</p></div>{saved.kind==='mcp'&&<button type="button" className="library-primary" disabled={busy||dirty} onClick={discover}>Discover tools</button>}</div>{!connectionTools.length&&<p className="connection-hint">Discover tools to import this server’s input schemas.</p>}{connectionTools.map(item=><div className="connection-tool" key={item.id}><div><strong>{item.name}</strong><p>{item.description}</p></div><button type="button" className="library-secondary" disabled={busy||dirty} onClick={()=>toggle(item)}>{item.enabled?'Disable tool':'Enable tool'}</button></div>)}
      {connectionTools.length>0&&<form onSubmit={test} className="connection-test"><h3>Test a tool</h3><label htmlFor="test-tool">Tool to test</label><select id="test-tool" value={testTool} onChange={e=>{setTestTool(e.target.value);setOutput(null);}} required disabled={busy}><option value="">Select a tool</option>{connectionTools.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select>{testInfo&&<details><summary>View input schema</summary><pre>{JSON.stringify(testInfo.input_schema,null,2)}</pre></details>}<label htmlFor="test-arguments">Test arguments (JSON)</label><textarea id="test-arguments" className="connection-code" rows={4} value={args} onChange={e=>setArgs(e.target.value)} spellCheck={false} disabled={busy}/><button className="library-primary" disabled={busy||dirty||!testTool}>Run test call</button>{output!==null&&<pre className="connection-output" role="status">{output}</pre>}</form>}
      </section>}
    </div></div>;
}
