import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import Chat from './Chat';
import AgentLibrary from './AgentLibrary';
import WorkflowStudio from './WorkflowStudio';
import './observatory.css';

function App() {
  const [workspace, setWorkspace] = useState({entries: [], tools: [], connections: []});
  const [available, setAvailable] = useState(true);

  const refreshWorkspace = () => {
    Promise.all([
      fetch('/api/library').then(response => response.ok ? response.json() : Promise.reject()),
      fetch('/api/library/tools').then(response => response.ok ? response.json() : Promise.reject()),
      fetch('/api/connections').then(response => response.ok ? response.json() : Promise.reject()),
    ]).then(([entries, tools, connections]) => {
      setWorkspace({entries, tools, connections: connections.connections ?? []});
      setAvailable(true);
    }).catch(() => setAvailable(false));
  };
  useEffect(refreshWorkspace, []);

  const enabled = workspace.entries.filter(entry => entry.enabled);
  const activeTools = workspace.tools.filter(tool => tool.available !== false);
  const openChat = () => window.dispatchEvent(new Event('open-agent-chat'));

  return <div className="platform-shell">
    <header className="platform-header">
      <a className="platform-brand" href="/" aria-label="Autonomous Agentic Platform home">
        <span className="brand-network" aria-hidden="true"><i/><i/><i/></span>
        <span>Autonomous Agentic Platform<small>Decision workspace</small></span>
      </a>
      <div className="header-actions">
        <span className={'system-state '+(available?'online':'offline')}><i/>{available?'Workspace ready':'API unavailable'}</span>
        <WorkflowStudio onChange={refreshWorkspace}/>
        <AgentLibrary onChange={refreshWorkspace}/>
      </div>
    </header>

    <main>
      <section className="platform-hero">
        <div className="hero-copy">
          <p className="context-line"><span>{enabled.length}</span> specialists available to your orchestrator</p>
          <h1>From request to action.<br/>Every decision visible.</h1>
          <p className="hero-summary">Shape the path your agents can take. Connect approved tools, run a question, and see exactly which route the orchestrator chose.</p>
          <div className="hero-actions">
            <button className="ask-action" onClick={() => document.querySelector('.studio-launch')?.click()}>Build a workflow <span aria-hidden="true">↗</span></button>
            <button className="text-action" onClick={openChat}>Ask the orchestrator</button>
          </div>
        </div>

        <div className="routing-board" aria-label="How requests are routed">
          <div className="board-head"><span>Decision network</span><span className="pulse"><i/>Ready</span></div>
          <div className="request-node"><span className="node-number">01</span><div><strong>User request</strong><small>Natural language and conversation context</small></div></div>
          <div className="route-line"><i/><span>intent + context</span></div>
          <div className="orchestrator-node"><span className="node-number">02</span><div><strong>Orchestrator</strong><small>Matches scope, instructions, and available tools</small></div><span className="decision-chip">select</span></div>
          <div className="branch-lines" aria-hidden="true"><i/><i/><i/></div>
          <div className="specialist-row">
            {(enabled.length ? enabled.slice(0,3) : [{name:'Add your first agent',kind:'agent'}]).map((entry,index) =>
              <div className="specialist-node" key={entry.id ?? entry.name}><span>{String(index+3).padStart(2,'0')}</span><strong>{entry.name}</strong><small>{entry.kind}</small></div>)}
          </div>
          <div className="board-result"><span>✓</span><p><strong>Grounded answer</strong><small>Tool results formatted for the user</small></p></div>
        </div>
      </section>

      <section className="workspace-strip" aria-label="Workspace summary">
        <div><strong>{enabled.length}</strong><span>Enabled specialists</span></div>
        <div><strong>{activeTools.length}</strong><span>Available tools</span></div>
        <div><strong>{workspace.connections.filter(item=>item.enabled).length}</strong><span>Active connections</span></div>
        <p>Changes in the library apply to the next request.</p>
      </section>

      <section className="platform-details">
        <div className="detail-intro"><p className="context-line">Build with intent. Run with evidence.</p><h2>Give every agent a clear purpose.</h2><p>Define focused agents and reusable skills. Give each one the tools it needs. The orchestrator selects a path, and the run trace shows what happened.</p></div>
        <div className="capability-list">
          <article><span>Library</span><div><h3>Agents and skills</h3><p>Describe when each specialist should be chosen and set precise operating instructions.</p></div></article>
          <article><span>Tools</span><div><h3>APIs and MCP servers</h3><p>Turn remote operations into approved tools with encrypted, server-side credentials.</p></div></article>
          <article><span>Answers</span><div><h3>Readable, grounded results</h3><p>Show which tools ran, then use the model to explain their verified output clearly.</p></div></article>
        </div>
      </section>
    </main>
    <footer className="platform-footer"><span>Autonomous Agentic Platform / Decision workspace</span><span>Route with context. Answer with evidence.</span></footer>
    <Chat/>
  </div>;
}

createRoot(document.getElementById('root')).render(<App/>);
