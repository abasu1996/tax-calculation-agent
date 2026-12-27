import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow, Background, Controls, Handle, MarkerType, MiniMap, Position,
  addEdge, useEdgesState, useNodesState,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import './workflow.css';
import { FormattedResponse } from './Chat';

const BLOCKS = [
  {kind:'trigger', category:'FLOW', name:'Chat trigger', icon:'↗', color:'#5CE1D0', description:'Starts when a user sends a request.'},
  {kind:'orchestrator', category:'AI', name:'Orchestrator', icon:'✦', color:'#76B8FF', description:'Chooses an agent and its tool.'},
  {kind:'agent', category:'AI', name:'Agent', icon:'▣', color:'#9A8CFF', description:'Use a specialist from your library.'},
  {kind:'tool', category:'ACTION', name:'Tool', icon:'⚙', color:'#FFAB70', description:'Use an approved API, MCP, or built-in tool.'},
  {kind:'answer', category:'FLOW', name:'Answer', icon:'✓', color:'#72DBA6', description:'Returns the grounded result.'},
];
const NEXT = {trigger:'orchestrator', orchestrator:'agent', agent:'tool', tool:'answer'};
const START_NAME = 'Untitled workflow';
const blankAgent = () => ({name:'',kind:'agent',description:'',instructions:'',tools:[],reference_text:'',enabled:true});
function canvasPreference(key) {
  try {return window.localStorage.getItem(key);} catch {return null;}
}
function saveCanvasPreference(key,value) {
  try {window.localStorage.setItem(key,value);} catch { /* The controls still work for this session. */ }
}

async function api(url, options={}) {
  const response = await fetch(url, {...options, headers:{'Content-Type':'application/json'}, signal:AbortSignal.timeout(210000)});
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : data.detail?.map(item=>item.msg).join(' ') || 'Request failed.';
    throw new Error(detail);
  }
  return data;
}

function palette(kind) {return BLOCKS.find(block=>block.kind===kind);}
function nodeFromSaved(item) {
  return {id:item.id, type:'builder', position:{x:item.x,y:item.y}, data:{kind:item.kind,label:item.label,ref_id:item.ref_id}};
}
function edgeFromSaved(item) {
  return {...item,type:'smoothstep',markerEnd:{type:MarkerType.ArrowClosed,color:'#456673'},style:{stroke:'#456673',strokeWidth:2}};
}
function serialize(name,nodes,edges) {
  return {name:name.trim(),nodes:nodes.map(node=>({id:node.id,kind:node.data.kind,label:node.data.label,ref_id:node.data.ref_id||'',x:Math.round(node.position.x),y:Math.round(node.position.y)})),edges:edges.map(edge=>({id:edge.id,source:edge.source,target:edge.target}))};
}

function BuilderNode({data}) {
  const block = palette(data.kind);
  return <div className={`builder-node ${data.kind} ${data.active?'active':''} ${data.thinking?'thinking':''} ${data.dimmed?'dimmed':''} ${data.unconfigured?'unconfigured':''} ${data.connectTargetType?`connect-target ${data.connectTargetType}`:''}`} style={{'--node-color':block.color}}>
    {data.kind!=='trigger'&&<Handle type="target" position={Position.Left} className="builder-handle"/>}
    <div className="builder-node-top"><span className="builder-node-icon">{block.icon}</span><span>{block.name}</span>{data.thinking?<b>Routing</b>:data.active&&<b>Used</b>}</div>
    <strong>{data.label}</strong>
    <small>{data.subtitle||block.description}</small>
    {data.kind!=='answer'&&<Handle type="source" position={Position.Right} className="builder-handle"/>}
  </div>;
}
const nodeTypes = {builder:BuilderNode};

function RunResults({run, tools}) {
  if (!run.tasks?.length || run.tasks.length === 1) {
    return <div className="studio-answer"><FormattedResponse content={run.message}/></div>;
  }
  return <div className="studio-task-results">{run.tasks.map((task,index)=><section className={`studio-task ${task.status}`} key={index}>
    <div className="studio-task-head"><span>Task {index+1} · {task.agent_name}</span><span className={`studio-task-status ${task.status}`}>{task.status.replace('_',' ')}</span></div>
    <h3>{task.request}</h3>
    <div className="studio-answer"><FormattedResponse content={task.message}/></div>
    {task.tools_used.length>0&&<small>Used {task.tools_used.map(id=>tools.find(tool=>tool.id===id)?.name||id).join(', ')}</small>}
  </section>)}</div>;
}

function ExecutionPath({run}) {
  const tasks=run.tasks||[];
  const taskNumber=new Map(tasks.map((task,index)=>[task.id,index+1]));
  const label=step=>`${step.kind==='agent'?'Agent':'Tool'}: ${step.name}`;
  return <ol className="studio-trace">
    <li>Chat trigger</li>
    <li>Orchestrator</li>
    {tasks.length ? tasks.map((task,index)=>{
      const steps=task.trace||run.trace?.filter(step=>step.task_index===index)||[];
      const source=taskNumber.get(task.for_each);
      const dependencies=task.depends_on?.map(id=>taskNumber.get(id)).filter(Boolean)||[];
      const dependencyText=source?`Uses results from Task ${source}`:dependencies.length?`After ${dependencies.map(number=>`Task ${number}`).join(', ')}`:'Independent';
      const itemSteps=Array.from({length:task.item_count||0},(_,itemIndex)=>steps.filter(step=>step.item_index===itemIndex));
      return <li className="studio-trace-task" key={task.id||index}>
        <div className="studio-trace-task-head"><span>Task {index+1}</span><strong>{task.request}</strong></div>
        <small>{dependencyText} · {task.status.replace('_',' ')}</small>
        {task.for_each && task.item_count>0 ? <details className="studio-trace-loop">
          <summary>For each · {task.item_count} {task.item_count===1?'record':'records'} <span>Show calls</span></summary>
          <ol>{itemSteps.map((calls,itemIndex)=><li key={itemIndex}><b>{calls[0]?.item_label||`Item ${itemIndex+1}`}</b><span>{calls.length?calls.map(label).join(' → '):'No tool call'}</span></li>)}</ol>
        </details> : steps.length>0 ? <div className="studio-trace-route">{steps.map(label).join(' → ')}</div> : null}
      </li>;
    }) : run.trace?.map((step,index)=><li key={index}>{label(step)}</li>)}
    {['completed','partial'].includes(run.status)&&<li>Answer</li>}
  </ol>;
}

function WorkflowHome({workflows, busy, search, setSearch, filter, setFilter, onCreate, onOpen}) {
  const matches=workflows.filter(item=>(filter==='all'||item.status===filter) &&
    item.name.toLowerCase().includes(search.trim().toLowerCase()));
  const counts={all:workflows.length,draft:workflows.filter(item=>item.status==='draft').length,
    published:workflows.filter(item=>item.status==='published').length};
  return <section className="studio-home">
    <div className="studio-home-intro">
      <div><h2>Your workflows</h2><p>Build on the canvas, save work in progress, and publish a version when it is ready.</p></div>
      <button className="studio-home-create" onClick={onCreate} disabled={busy}><span aria-hidden="true">＋</span>Create workflow</button>
    </div>
    <div className="studio-home-toolbar">
      <label>Search workflows<input value={search} onChange={event=>setSearch(event.target.value)} placeholder="Search by name"/></label>
      <div className="studio-home-filters" role="group" aria-label="Filter workflows">
        {['all','draft','published'].map(value=><button key={value} aria-pressed={filter===value} onClick={()=>setFilter(value)}>{value==='all'?'All':value==='draft'?'Drafts':'Published'} <span>{counts[value]}</span></button>)}
      </div>
    </div>
    {busy && !workflows.length ? <div className="studio-home-empty"><h3>Loading workflows…</h3></div> : matches.length ? <div className="studio-home-list" role="list">
      {matches.map(item=><article className="studio-home-row" role="listitem" key={item.id}>
        <div className="studio-home-mark" aria-hidden="true">▤</div>
        <div className="studio-home-identity"><h3>{item.name}</h3><p>{item.nodes.length} {item.nodes.length===1?'node':'nodes'} · Updated {new Date(item.updated_at).toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'})}</p></div>
        <div className="studio-home-status"><span className={`studio-home-badge ${item.status}`}>{item.status==='published'?'Published':'Draft'}</span>{item.has_unpublished_changes&&<small>Draft changes</small>}</div>
        <button className="studio-home-open" onClick={()=>onOpen(item)}>Open canvas <span aria-hidden="true">↗</span></button>
      </article>)}
    </div> : <div className="studio-home-empty"><span aria-hidden="true">◇</span><h3>{workflows.length?'No workflows in this view':'No workflows yet'}</h3><p>{workflows.length?'Change the search or status filter.':'Create a workflow to start building on the canvas.'}</p>{!workflows.length&&<button onClick={onCreate}>Create workflow</button>}</div>}
  </section>;
}

export default function WorkflowStudio({onChange}) {
  const dialog = useRef(null), launcher = useRef(null), flow = useRef(null), newNodeTimer = useRef(null);
  const [view,setView] = useState('list');
  const [workflows,setWorkflows] = useState([]), [current,setCurrent] = useState(null);
  const [workflowSearch,setWorkflowSearch] = useState(''), [workflowFilter,setWorkflowFilter] = useState('all');
  const [entries,setEntries] = useState([]), [tools,setTools] = useState([]);
  const [name,setName] = useState(START_NAME), [nodes,setNodes,onNodesChange] = useNodesState([]), [edges,setEdges,onEdgesChange] = useEdgesState([]);
  const [selectedNode,setSelectedNode] = useState(null), [selectedEdge,setSelectedEdge] = useState(null);
  const [inspector,setInspector] = useState('settings'), [query,setQuery] = useState(''), [run,setRun] = useState(null);
  const [revealCount,setRevealCount] = useState(0);
  const [busy,setBusy] = useState(false), [running,setRunning] = useState(false), [error,setError] = useState(''), [notice,setNotice] = useState('');
  const [search,setSearch] = useState('');
  const [showMiniMap,setShowMiniMap] = useState(() => {
    const saved=canvasPreference('studio:minimap');
    return saved ? saved !== 'hidden' : !window.matchMedia('(max-width: 700px)').matches;
  });
  const [snapToGrid,setSnapToGrid] = useState(() => canvasPreference('studio:snap-grid') === 'on');
  const [connectingFrom,setConnectingFrom] = useState(null), [newNodeId,setNewNodeId] = useState(null), [draggingPalette,setDraggingPalette] = useState(false);
  const [creatingAgent,setCreatingAgent] = useState(false), [agentDraft,setAgentDraft] = useState(blankAgent);
  const node = nodes.find(item=>item.id===selectedNode);
  const edge = edges.find(item=>item.id===selectedEdge);
  const currentPayload = useMemo(()=>serialize(name,nodes,edges),[name,nodes,edges]);
  const dirty = !current || JSON.stringify(currentPayload)!==JSON.stringify({name:current.name,nodes:current.nodes,edges:current.edges});

  useEffect(() => {saveCanvasPreference('studio:minimap',showMiniMap?'shown':'hidden');},[showMiniMap]);
  useEffect(() => {saveCanvasPreference('studio:snap-grid',snapToGrid?'on':'off');},[snapToGrid]);
  useEffect(() => () => window.clearTimeout(newNodeTimer.current),[]);

  useEffect(() => {
    if (!run) return;
    const lastStep=(run.trace?.length||0)+3;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setRevealCount(lastStep);
      return;
    }
    let step=0;
    const timer=window.setInterval(()=>{
      step+=1;
      setRevealCount(step);
      if (step>=lastStep) window.clearInterval(timer);
    },320);
    return ()=>window.clearInterval(timer);
  },[run]);

  function pick(workflow, force=false) {
    if (!force && view==='editor' && dirty && (nodes.length || current) && !window.confirm('Discard unsaved workflow changes?')) return false;
    setCurrent(workflow); setName(workflow?.name||START_NAME);
    setNodes((workflow?.nodes||[]).map(nodeFromSaved));
    setEdges((workflow?.edges||[]).map(edgeFromSaved));
    setSelectedNode(null);setSelectedEdge(null);setRun(null);setError('');setNotice('');setInspector('settings');setCreatingAgent(false);setConnectingFrom(null);setNewNodeId(null);setDraggingPalette(false);
    if (workflow?.nodes?.length) requestAnimationFrame(()=>flow.current?.fitView({padding:.2,maxZoom:1}));
    return true;
  }
  function openEditor(workflow) {
    if (pick(workflow)) setView('editor');
  }
  function backToList() {
    if (view==='editor' && dirty && (nodes.length || current) && !window.confirm('Discard unsaved workflow changes?')) return;
    pick(null,true);setView('list');setError('');setNotice('');
  }
  async function open() {
    dialog.current.showModal();pick(null,true);setView('list');setBusy(true);setError('');
    try {
      const [saved,agents,catalog] = await Promise.all([api('/api/workflows'),api('/api/library'),api('/api/library/tools')]);
      setWorkflows(saved);setEntries(agents);setTools(catalog);
    } catch(err) {setError(err.message);}
    finally {setBusy(false);}
  }
  function close(force=false) {
    if (!force && view==='editor' && dirty && (nodes.length || current) && !window.confirm('Discard unsaved workflow changes?')) return;
    dialog.current.close();launcher.current?.focus();
  }
  async function manageLibrary() {
    try {if (dirty && (nodes.length || current)) await persist();}
    catch {return;}
    close(true);document.querySelector('.library-launch')?.click();
  }
  function addNode(kind,position) {
    if (!palette(kind)) return;
    if (['trigger','orchestrator','answer'].includes(kind) && nodes.some(item=>item.data.kind===kind)) {
      setError(`This workflow already has a ${palette(kind).name} node.`);return;
    }
    const id='node_'+crypto.randomUUID().replaceAll('-','').slice(0,16);
    const location=position||{x:80+(nodes.length%4)*270,y:90+Math.floor(nodes.length/4)*180};
    setNodes(old=>[...old,{id,type:'builder',position:location,data:{kind,label:palette(kind).name,ref_id:''}}]);
    setNewNodeId(id);
    window.clearTimeout(newNodeTimer.current);
    newNodeTimer.current=window.setTimeout(()=>setNewNodeId(old=>old===id?null:old),520);
    setSelectedNode(id);setSelectedEdge(null);setInspector('settings');setRun(null);setError('');
  }
  const onDrop=useCallback(event=>{
    event.preventDefault();
    setDraggingPalette(false);
    const kind=event.dataTransfer.getData('application/workflow-node');
    if (kind && flow.current) addNode(kind,flow.current.screenToFlowPosition({x:event.clientX,y:event.clientY}));
  },[nodes]);
  function connect(connection) {
    const source=nodes.find(item=>item.id===connection.source), target=nodes.find(item=>item.id===connection.target);
    if (!source||!target||NEXT[source.data.kind]!==target.data.kind) {
      setError('Connect nodes in this order: Trigger → Orchestrator → Agent → Tool → Answer.');return;
    }
    if (edges.some(item=>item.source===source.id&&item.target===target.id)) return;
    if (source.data.kind==='trigger' && edges.some(item=>item.source===source.id)) {
      setError('A trigger can connect to only one orchestrator.');return;
    }
    if (source.data.kind==='agent' && source.data.ref_id && target.data.ref_id) {
      const agent=entries.find(item=>item.id===source.data.ref_id);
      if (!agent?.tools.includes(target.data.ref_id)) {
        setError(`“${agent?.name||source.data.label}” has not approved “${target.data.label}”. Choose one of its approved tools or update the agent.`);return;
      }
    }
    setEdges(old=>addEdge(edgeFromSaved({id:'edge_'+crypto.randomUUID().replaceAll('-','').slice(0,16),source:source.id,target:target.id}),old));
    setError('');setRun(null);
  }
  function toolAllowedForNode(toolId,nodeId) {
    const connectedAgents=edges.filter(item=>item.target===nodeId).map(item=>nodes.find(node=>node.id===item.source)).filter(item=>item?.data.kind==='agent'&&item.data.ref_id);
    return connectedAgents.every(item=>entries.find(entry=>entry.id===item.data.ref_id)?.tools.includes(toolId));
  }
  function updateNode(patch) {
    const selected=nodes.find(item=>item.id===selectedNode);
    if (selected?.data.kind==='tool' && patch.ref_id && !toolAllowedForNode(patch.ref_id,selectedNode)) {
      setError('This tool is not approved by every connected agent. Choose an approved tool or update the agent.');return;
    }
    if (selected?.data.kind==='agent' && patch.ref_id) {
      const agent=entries.find(item=>item.id===patch.ref_id);
      const required=edges.filter(item=>item.source===selectedNode).map(item=>nodes.find(node=>node.id===item.target)?.data.ref_id).filter(Boolean);
      if (required.some(id=>!agent?.tools.includes(id))) {
        setError(`“${agent?.name||'This agent'}” has not approved every connected tool.`);return;
      }
    }
    setNodes(old=>old.map(item=>item.id===selectedNode?{...item,data:{...item.data,...patch}}:item));setRun(null);setError('');
  }
  function removeNode() {setNodes(old=>old.filter(item=>item.id!==selectedNode));setEdges(old=>old.filter(item=>item.source!==selectedNode&&item.target!==selectedNode));setSelectedNode(null);setRun(null);}
  function removeEdge() {setEdges(old=>old.filter(item=>item.id!==selectedEdge));setSelectedEdge(null);setRun(null);}
  async function createAgent(event) {
    event.preventDefault();setBusy(true);setError('');
    try {
      const required=edges.filter(item=>item.source===selectedNode).map(item=>nodes.find(node=>node.id===item.target)?.data.ref_id).filter(Boolean);
      if (required.some(id=>!agentDraft.tools.includes(id))) throw new Error('Select every tool connected to this agent.');
      const created=await api('/api/library',{method:'POST',body:JSON.stringify(agentDraft)});
      setEntries(old=>[...old,created]);
      setNodes(old=>old.map(item=>item.id===selectedNode?{...item,data:{...item.data,ref_id:created.id,label:created.name}}:item));setRun(null);
      setCreatingAgent(false);setAgentDraft(blankAgent());setNotice(`${created.name} created and assigned to this node.`);onChange?.();
    } catch(err) {setError(err.message);}
    finally {setBusy(false);}
  }
  async function persist() {
    if (!name.trim()||name.trim().length<3) throw new Error('Give the workflow a name of at least 3 characters.');
    setBusy(true);setError('');
    try {
      const body=current?{...currentPayload,revision:current.revision}:currentPayload;
      const saved=await api(current?`/api/workflows/${current.id}`:'/api/workflows',{method:current?'PUT':'POST',body:JSON.stringify(body)});
      setCurrent(saved);setName(saved.name);
      setWorkflows(old=>[saved,...old.filter(item=>item.id!==saved.id)]);
      setNotice('Draft saved.');return saved;
    } catch(err) {setError(err.message);throw err;}
    finally {setBusy(false);}
  }
  async function publish() {
    try {
      const saved=dirty?await persist():current;
      if (!saved) throw new Error('Save a draft before publishing.');
      setBusy(true);setError('');
      const published=await api(`/api/workflows/${saved.id}/publish`,{
        method:'POST',body:JSON.stringify({revision:saved.revision})});
      setCurrent(published);setWorkflows(old=>[published,...old.filter(item=>item.id!==published.id)]);
      setNotice('Published. The published version is ready to run.');
    } catch(err) {setError(err.message);}
    finally {setBusy(false);}
  }
  async function test(event) {
    event.preventDefault();if(!query.trim()||running) return;
    setRunning(true);setRun(null);setRevealCount(0);setError('');setNotice('');setInspector('result');
    try {
      const saved=dirty?await persist():current;
      const result=await api(`/api/workflows/${saved.id}/run`,{method:'POST',body:JSON.stringify({messages:[{role:'user',content:query.trim()}]})});
      setRun(result);setInspector('result');
    } catch(err) {setError(err.name==='TimeoutError'?'The workflow timed out.':err.message);}
    finally {setRunning(false);}
  }
  const traceIds=new Set(run?.trace?.slice(0,Math.max(0,revealCount-2)).map(step=>step.id)||[]);
  const answerLit=Boolean(['completed','partial'].includes(run?.status)&&revealCount>=(run.trace?.length||0)+3);
  const connectionOrigin=nodes.find(item=>item.id===connectingFrom?.nodeId);
  const displayNodes=nodes.map(item=>{
    const ref=item.data.ref_id;
    const source=item.data.kind==='agent'?entries.find(entry=>entry.id===ref):item.data.kind==='tool'?tools.find(tool=>tool.id===ref):null;
    const active=Boolean(run&&(traceIds.has(ref)||item.data.kind==='trigger'&&revealCount>=1||item.data.kind==='orchestrator'&&revealCount>=2||item.data.kind==='answer'&&answerLit));
    const connectionSource=connectingFrom?.handleType==='source'?connectionOrigin:item;
    const connectionTarget=connectingFrom?.handleType==='source'?item:connectionOrigin;
    const compatible=connectionOrigin && item.id!==connectionOrigin.id &&
      NEXT[connectionSource.data.kind]===connectionTarget.data.kind &&
      !edges.some(edge=>edge.source===connectionSource.id&&edge.target===connectionTarget.id) &&
      !(connectionSource.data.kind==='trigger'&&edges.some(edge=>edge.source===connectionSource.id)) &&
      !(connectionSource.data.kind==='agent'&&connectionSource.data.ref_id&&connectionTarget.data.ref_id&&
        !entries.find(entry=>entry.id===connectionSource.data.ref_id)?.tools.includes(connectionTarget.data.ref_id));
    return {...item,className:item.id===newNodeId?'recent-node':'',data:{...item.data,subtitle:source?.description||palette(item.data.kind).description,
      unconfigured:['agent','tool'].includes(item.data.kind)&&!ref,
      active,thinking:running&&['trigger','orchestrator'].includes(item.data.kind),dimmed:Boolean(run&&!active),
      connectTargetType:compatible?(connectingFrom.handleType==='source'?'target':'source'):null}};
  });
  const displayEdges=edges.map(item=>{
    const from=nodes.find(node=>node.id===item.source),to=nodes.find(node=>node.id===item.target);
    const active=Boolean(run && (from?.data.kind==='trigger'&&revealCount>=2||from?.data.kind==='orchestrator'&&traceIds.has(to?.data.ref_id)||traceIds.has(from?.data.ref_id)&&traceIds.has(to?.data.ref_id)||from?.data.kind==='tool'&&traceIds.has(from?.data.ref_id)&&to?.data.kind==='answer'&&answerLit));
    const thinking=Boolean(running&&from?.data.kind==='trigger'&&to?.data.kind==='orchestrator');
    return {...item,animated:thinking,className:thinking?'signal-edge is-running':active?'signal-edge is-complete':'',style:{stroke:active||thinking?'#5CE1D0':'#456673',strokeWidth:active||thinking?3:2},markerEnd:{type:MarkerType.ArrowClosed,color:active||thinking?'#5CE1D0':'#456673'}};
  });
  const groups=['FLOW','AI','ACTION'];

  return <>
    <button ref={launcher} className="studio-launch" onClick={open}>Workflows <span aria-hidden="true">↗</span></button>
    <dialog ref={dialog} className="studio-dialog" aria-labelledby="studio-title" onCancel={event=>{if(view==='editor' && dirty && (nodes.length||current) && !window.confirm('Discard unsaved workflow changes?')) event.preventDefault();}}>
      <div className="studio-shell">
        {view==='list' ? <header className="studio-head studio-head-home"><div className="studio-head-title"><span className="studio-kicker">AUTONOMOUS AGENTIC PLATFORM</span><h1 id="studio-title">Workflows</h1></div><button className="studio-close" onClick={()=>close()} aria-label="Close workflows">×</button></header>
          : <header className="studio-head"><button className="studio-back" onClick={backToList} aria-label="Back to workflows">←</button><div className="studio-head-title"><span className="studio-kicker">WORKFLOWS / CANVAS</span><h1 id="studio-title">Workflow editor</h1></div><input className="studio-workflow-name" aria-label="Workflow name" value={name} onChange={event=>setName(event.target.value)} maxLength={100}/><div className="studio-head-actions"><span className="studio-save-state">{dirty?'● Unsaved changes':current?.has_unpublished_changes?'● Draft changes':current?.status==='published'?'✓ Published':'✓ Draft saved'}</span><button className="studio-head-save" onClick={()=>persist().catch(()=>{})} disabled={busy||!dirty}>Save draft</button><button className="studio-head-publish" onClick={publish} disabled={busy||running||(!dirty&&current?.status==='published'&&!current?.has_unpublished_changes)}>Publish</button><button className="studio-close" onClick={()=>close()} aria-label="Close workflow builder">×</button></div></header>}
        {view==='list' ? <WorkflowHome workflows={workflows} busy={busy} search={workflowSearch} setSearch={setWorkflowSearch} filter={workflowFilter} setFilter={setWorkflowFilter} onCreate={()=>{setWorkflowSearch('');setWorkflowFilter('all');openEditor(null);}} onOpen={openEditor}/>
          : <div className="studio-body">
          <aside className="studio-rail"><div className="studio-rail-section"><div className="studio-rail-heading"><span>WORKFLOWS</span><button onClick={()=>pick(null)}>+ New</button></div><div className="studio-workflow-list">{workflows.map(item=><button key={item.id} className={current?.id===item.id?'selected':''} onClick={()=>pick(item)}><span>▤</span><strong>{item.name}</strong><small>›</small></button>)}{!workflows.length&&<p>No saved workflows yet.</p>}</div></div><div className="studio-rail-section studio-palette"><div className="studio-rail-heading"><span>NODE PALETTE</span><small>DRAG OR CLICK</small></div><input aria-label="Search nodes" value={search} onChange={event=>setSearch(event.target.value)} placeholder="Search nodes…"/>{groups.map(group=><div key={group} className="studio-palette-group"><span>{group}</span>{BLOCKS.filter(block=>block.category===group&&`${block.name} ${block.description}`.toLowerCase().includes(search.toLowerCase())).map(block=><button key={block.kind} draggable onDragStart={event=>{event.dataTransfer.setData('application/workflow-node',block.kind);setDraggingPalette(true);}} onDragEnd={()=>setDraggingPalette(false)} onClick={()=>addNode(block.kind)}><i style={{background:block.color}}>{block.icon}</i><span><strong>{block.name}</strong><small>{block.description}</small></span><b>＋</b></button>)}</div>)}</div><button className="studio-library-link" onClick={manageLibrary}>Manage agents & tools ↗</button></aside>
          <div className="studio-center"><div className="studio-canvas-bar"><div><span className="studio-dot"/> CANVAS <small>{nodes.length} nodes · {edges.length} connections</small></div><span>Drag nodes from the palette. Connect their handles to define the path.</span><div className="studio-canvas-actions" role="group" aria-label="Canvas controls"><button type="button" onClick={()=>flow.current?.fitView({padding:.2,maxZoom:1.1,duration:window.matchMedia('(prefers-reduced-motion: reduce)').matches?0:450})} disabled={!nodes.length} title="Fit all nodes in view">Fit</button><button type="button" className={snapToGrid?'is-active':''} onClick={()=>setSnapToGrid(value=>!value)} aria-pressed={snapToGrid} title="Snap dragged nodes to the grid">Snap</button><button type="button" className={showMiniMap?'is-active':''} onClick={()=>setShowMiniMap(value=>!value)} aria-pressed={showMiniMap} title={showMiniMap?'Hide mini map':'Show mini map'}>{showMiniMap?'Hide map':'Show map'}</button></div></div><div className={`studio-canvas ${connectingFrom?'is-connecting':''} ${draggingPalette?'is-drop-target':''}`} onDragOver={event=>{event.preventDefault();event.dataTransfer.dropEffect='copy';}} onDrop={onDrop}>
            <ReactFlow nodes={displayNodes} edges={displayEdges} nodeTypes={nodeTypes} colorMode="dark" onInit={instance=>{flow.current=instance;}} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={connect} onConnectStart={(_,params)=>setConnectingFrom(params)} onConnectEnd={()=>setConnectingFrom(null)} onNodeClick={(_,item)=>{setSelectedNode(item.id);setSelectedEdge(null);setInspector('settings');setCreatingAgent(false);}} onEdgeClick={(_,item)=>{setSelectedEdge(item.id);setSelectedNode(null);setInspector('settings');setCreatingAgent(false);}} onPaneClick={()=>{setSelectedNode(null);setSelectedEdge(null);setCreatingAgent(false);}} onNodesDelete={removed=>{setEdges(old=>old.filter(item=>!removed.some(node=>node.id===item.source||node.id===item.target)));setSelectedNode(null);setRun(null);}} onEdgesDelete={()=>{setSelectedEdge(null);setRun(null);}} snapToGrid={snapToGrid} snapGrid={[24,24]} fitView minZoom={.35} maxZoom={1.6} proOptions={{hideAttribution:true}}><Background gap={24} size={1} color="#24414B" bgColor="#091820"/><Controls showInteractive={false}/>{showMiniMap&&<MiniMap pannable zoomable nodeColor={item=>palette(item.data.kind)?.color||'#aaa'}/>}</ReactFlow>
            {running&&<div className="studio-canvas-status" role="status"><i/>Orchestrator is routing this request</div>}
            {!nodes.length&&<div className="studio-canvas-empty"><span>✦</span><h2>Start with a blank canvas</h2><p>Drag a Chat trigger from the palette, then add an Orchestrator, Agents, Tools, and an Answer.</p></div>}
          </div><form className="studio-runbar" onSubmit={test}><div><span className="studio-run-icon">▶</span><label htmlFor="studio-query">TEST WORKFLOW<small>Runs the graph you built</small></label></div><input id="studio-query" value={query} onChange={event=>setQuery(event.target.value)} placeholder="Enter a request to test this workflow…" maxLength={4000}/><button disabled={running||busy||!query.trim()}>{running?'Running…':'Run workflow ↗'}</button></form></div>
          <aside className="studio-inspector"><div className="studio-tabs"><button className={inspector==='settings'?'active':''} onClick={()=>setInspector('settings')}>NODE SETTINGS</button><button className={inspector==='result'?'active':''} onClick={()=>setInspector('result')}>RUN RESULT {run&&<i/>}</button></div>
            {inspector==='result' ? <div className="studio-inspector-content">{run?<><span className="studio-field-label">LATEST RUN</span><h2>{run.status==='completed'?'Workflow completed':run.status==='partial'?'Workflow partly completed':run.status==='needs_input'?'More input needed':run.status==='failed'?'Workflow could not complete':'Request unsupported'}</h2><p className="studio-run-meta">{run.tasks?.length>1?`${run.tasks.length} tasks · `:run.agent_name+' · '}{run.tools_used.map(id=>tools.find(tool=>tool.id===id)?.name||id).join(', ')||'No tool called'}</p><RunResults run={run} tools={tools}/><span className="studio-field-label">EXECUTION PATH</span><ExecutionPath run={run}/></>:running?<div className="studio-run-progress" role="status"><span>✦</span><h2>Following the signal</h2><p>The orchestrator is selecting agents and approved tools.</p><div className="studio-progress-bar"><i/></div></div>:<div className="studio-empty"><span>▶</span><h2>Ready to run</h2><p>Connect the nodes, enter a request, and run the workflow to see its path.</p></div>}</div>
              : node ? <div className="studio-inspector-content studio-form">
                <span className="studio-field-label">{node.data.kind.toUpperCase()} NODE</span><h2>{palette(node.data.kind).name}</h2>
                <label>Node name<input value={node.data.label} maxLength={80} onChange={event=>updateNode({label:event.target.value})}/></label>
                {node.data.kind==='agent'&&<div className="studio-agent-picker"><label>Choose an agent<select value={node.data.ref_id||''} onChange={event=>{const entry=entries.find(item=>item.id===event.target.value);updateNode({ref_id:event.target.value,label:entry?.name||'Agent'});}}><option value="">Select an agent…</option>{entries.map(item=><option key={item.id} value={item.id}>{item.name}{item.enabled?'':' (disabled)'}</option>)}</select></label><button onClick={()=>setCreatingAgent(value=>!value)}>{creatingAgent?'Cancel creation':'+ Create new agent'}</button></div>}
                {creatingAgent&&node.data.kind==='agent'&&<form className="studio-quick-agent" onSubmit={createAgent}>
                  <span className="studio-field-label">NEW LIBRARY AGENT</span>
                  <label>Name<input required minLength={2} maxLength={80} value={agentDraft.name} onChange={event=>setAgentDraft({...agentDraft,name:event.target.value})}/></label>
                  <label>When should it be used?<textarea required minLength={10} maxLength={600} rows={3} value={agentDraft.description} onChange={event=>setAgentDraft({...agentDraft,description:event.target.value})}/></label>
                  <label>Instructions<textarea required minLength={10} maxLength={4000} rows={4} value={agentDraft.instructions} onChange={event=>setAgentDraft({...agentDraft,instructions:event.target.value})}/></label>
                  <span className="studio-field-label">APPROVED TOOLS</span>
                  <div className="studio-quick-tools">{tools.filter(tool=>tool.available!==false).map(tool=><label key={tool.id}><input type="checkbox" checked={agentDraft.tools.includes(tool.id)} onChange={()=>setAgentDraft(old=>({...old,tools:old.tools.includes(tool.id)?old.tools.filter(id=>id!==tool.id):[...old.tools,tool.id]}))}/>{tool.name}</label>)}</div>
                  {agentDraft.tools.includes('read_registered_knowledge')&&<label>Saved reference<textarea required maxLength={3000} rows={3} value={agentDraft.reference_text} onChange={event=>setAgentDraft({...agentDraft,reference_text:event.target.value})}/></label>}
                  <button type="submit" disabled={busy||!agentDraft.tools.length}>Create and assign agent</button>
                </form>}
                {node.data.kind==='tool'&&<label>Choose a tool<select value={node.data.ref_id||''} onChange={event=>{const tool=tools.find(item=>item.id===event.target.value);updateNode({ref_id:event.target.value,label:tool?.name||'Tool'});}}><option value="">Select a tool…</option>{tools.map(item=><option key={item.id} value={item.id} disabled={item.available===false||!toolAllowedForNode(item.id,node.id)}>{item.name}{item.available===false?' (unavailable)':!toolAllowedForNode(item.id,node.id)?' (not approved by connected agent)':''}</option>)}</select></label>}
                <div className="studio-node-help">{palette(node.data.kind).description}{node.data.kind==='tool'&&<p>The connected agent must approve this tool in the agent library.</p>}{node.data.kind==='orchestrator'&&<p>This required node makes every agent and tool choice at run time.</p>}</div>
                <div className="studio-connection-hint">NEXT STEP <strong>{NEXT[node.data.kind]?palette(NEXT[node.data.kind]).name:'Workflow finishes here'}</strong></div><button className="studio-remove" onClick={removeNode}>Remove node</button>
              </div>
              : edge ? <div className="studio-inspector-content studio-form"><span className="studio-field-label">CONNECTION</span><h2>Connected path</h2><p>{nodes.find(item=>item.id===edge.source)?.data.label} → {nodes.find(item=>item.id===edge.target)?.data.label}</p><button className="studio-remove" onClick={removeEdge}>Remove connection</button></div>
              : <div className="studio-inspector-content studio-empty"><span>✦</span><h2>Build your workflow</h2><p>Add nodes from the left palette, connect them, then select a node to configure it.</p><div className="studio-order">TRIGGER → ORCHESTRATOR<br/>→ AGENT → TOOL → ANSWER</div></div>}
          </aside>
        </div>}{(error||notice)&&<div className={`studio-toast ${error?'error':''}`} role="status">{error||notice}<button onClick={()=>{setError('');setNotice('');}} aria-label="Dismiss message">×</button></div>}
      </div>
    </dialog>
  </>;
}
