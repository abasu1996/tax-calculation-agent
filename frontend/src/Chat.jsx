import React, { useEffect, useRef, useState } from "react";
const agentLabels = {
  calculation: "Calculation assistant",
  rules: "Tax rules assistant",
  supervisor: "Orchestrator",
};

function inlineContent(text) {
  return text
    .split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
    .filter(Boolean)
    .map((part, index) => {
      if (part.startsWith("**") && part.endsWith("**"))
        return <strong key={index}>{part.slice(2, -2)}</strong>;
      if (part.startsWith("`") && part.endsWith("`"))
        return <code key={index}>{part.slice(1, -1)}</code>;
      return part;
    });
}

function cells(line) {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((value) => value.trim());
}

export function FormattedResponse({ content }) {
  const lines = content.replace(/\r/g, "").split("\n"),
    blocks = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index].trim();
    if (!line) {
      index += 1;
      continue;
    }
    if (
      line.includes("|") &&
      index + 1 < lines.length &&
      /^\s*\|?\s*:?-{3,}/.test(lines[index + 1])
    ) {
      const headers = cells(line),
        rows = [];
      index += 2;
      while (index < lines.length && lines[index].includes("|"))
        rows.push(cells(lines[index++]));
      blocks.push(
        <div className="response-table-wrap" key={`table-${index}`}>
          <table>
            <thead>
              <tr>
                {headers.map((header, cell) => (
                  <th key={cell}>{inlineContent(header)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {headers.map((_, cell) => (
                    <td key={cell}>{inlineContent(row[cell] ?? "")}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^#{1,3}\s+/.test(line)) {
      blocks.push(
        <h3 key={`heading-${index}`}>
          {inlineContent(line.replace(/^#{1,3}\s+/, ""))}
        </h3>,
      );
      index += 1;
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      const items = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index]))
        items.push(lines[index++].replace(/^\s*[-*]\s+/, ""));
      blocks.push(
        <ul key={`list-${index}`}>
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{inlineContent(item)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    if (/^\d+[.)]\s+/.test(line)) {
      const items = [];
      while (index < lines.length && /^\s*\d+[.)]\s+/.test(lines[index]))
        items.push(lines[index++].replace(/^\s*\d+[.)]\s+/, ""));
      blocks.push(
        <ol key={`ordered-${index}`}>
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{inlineContent(item)}</li>
          ))}
        </ol>,
      );
      continue;
    }
    const paragraph = [line];
    index += 1;
    while (
      index < lines.length &&
      lines[index].trim() &&
      !/^#{1,3}\s+|^\s*[-*]\s+|^\s*\d+[.)]\s+/.test(lines[index]) &&
      !(
        lines[index].includes("|") &&
        index + 1 < lines.length &&
        /^\s*\|?\s*:?-{3,}/.test(lines[index + 1])
      )
    )
      paragraph.push(lines[index++].trim());
    blocks.push(
      <p key={`paragraph-${index}`}>{inlineContent(paragraph.join(" "))}</p>,
    );
  }
  return <div className="formatted-response">{blocks}</div>;
}

const processingStages = [
  "Understanding your tasks",
  "Routing to specialists",
  "Calling approved tools",
  "Shaping the final answer",
];
function ProcessingState() {
  const [stage, setStage] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(
      () =>
        setStage((current) =>
          Math.min(current + 1, processingStages.length - 1),
        ),
      1400,
    );
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="processing-card" role="status" aria-live="polite">
      <div className="processing-orbit" aria-hidden="true">
        <i />
        <i />
        <span>✦</span>
      </div>
      <div className="processing-copy">
        <strong>Orchestrating your request</strong>
        <ol>
          {processingStages.map((label, index) => (
            <li
              className={
                index < stage ? "done" : index === stage ? "active" : ""
              }
              key={label}
            >
              <i />
              {label}
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

export default function Chat() {
  const [open, setOpen] = useState(false),
    [messages, setMessages] = useState([]),
    [draft, setDraft] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [toolLabels, setToolLabels] = useState({});
  const input = useRef(null),
    end = useRef(null),
    launcher = useRef(null);
  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);
  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener("open-agent-chat", show);
    return () => window.removeEventListener("open-agent-chat", show);
  }, []);
  useEffect(() => {
    if (!open) return;
    fetch("/api/library/tools", { signal: AbortSignal.timeout(10000) })
      .then((response) => (response.ok ? response.json() : []))
      .then((tools) =>
        setToolLabels(
          Object.fromEntries(tools.map((tool) => [tool.id, tool.name])),
        ),
      )
      .catch(() => {});
  }, [open]);
  useEffect(() => {
    if (open) end.current?.scrollIntoView({ block: "nearest" });
  }, [messages, busy, open]);
  function close() {
    setOpen(false);
    launcher.current?.focus();
  }
  async function send(e) {
    e.preventDefault();
    if (busy || !draft.trim()) return;
    const content = draft.trim(),
      history = [...messages, { role: "user", content }];
    setMessages(history);
    setDraft("");
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: history
            .slice(-39)
            .map(({ role, content }) => ({ role, content })),
        }),
        signal: AbortSignal.timeout(210000),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(
          typeof data.detail === "string"
            ? data.detail
            : "The message could not be processed. Please try again.",
        );
      setMessages([
        ...history,
        {
          role: "assistant",
          content: data.message,
          agent: data.agent,
          agentName: data.agent_name,
          status: data.status,
          toolsUsed: data.tools_used ?? [],
          tasks: data.tasks ?? [],
        },
      ]);
    } catch (err) {
      setMessages(history.slice(0, -1));
      setDraft(content);
      setError(
        err.name === "TimeoutError"
          ? "The agent timed out. Please try again."
          : err instanceof TypeError
            ? "Cannot reach the server. Check your connection."
            : err.message,
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        ref={launcher}
        className="chat-launch"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-controls="agent-chat"
      >
        {open ? "Hide chat" : "Ask orchestrator"}
      </button>
      {open && (
        <section
          className="chat-panel"
          id="agent-chat"
          role="region"
          aria-label="Agent orchestrator"
          onKeyDown={(e) => {
            if (e.key === "Escape") close();
          }}
        >
          <div className="chat-heading">
            <div>
              <h2>Orchestrator</h2>
              <p>Ask once. I’ll coordinate the right specialists.</p>
            </div>
            <button onClick={close} aria-label="Close chat">
              ×
            </button>
          </div>
          <div className="chat-thread" role="log" aria-live="polite">
            <p className="chat-welcome">
              Ask about one or several tasks covered by your enabled agents.
              The orchestrator will route each task and show what it could complete.
            </p>
            {messages.map((m, i) => (
              <div key={i} className={"chat-message " + m.role}>
                <strong>
                  {m.role === "user"
                    ? "You"
                    : (m.agentName ?? agentLabels[m.agent] ?? "Orchestrator")}
                </strong>
                {m.role === "assistant" && m.tasks?.length > 1 ? (
                  <div className="chat-task-list">
                    {m.tasks.map((task, taskIndex) => (
                      <section className={`chat-task ${task.status}`} key={taskIndex}>
                        <div className="chat-task-head">
                          <span>Task {taskIndex + 1} · {task.agent_name}</span>
                          <span className={`chat-task-status ${task.status}`}>{task.status.replace('_', ' ')}</span>
                        </div>
                        <h3>{task.request}</h3>
                        <FormattedResponse content={task.message} />
                      </section>
                    ))}
                  </div>
                ) : m.role === "assistant" ? (
                  <FormattedResponse content={m.content} />
                ) : (
                  <p>{m.content}</p>
                )}
                {m.role === "assistant" && m.toolsUsed?.length > 0 && (
                  <div
                    className="chat-tools"
                    aria-label={`Tools called: ${m.toolsUsed.map((id) => toolLabels[id] ?? id).join(", ")}`}
                  >
                    <span>
                      {m.toolsUsed.length === 1
                        ? "Tool called"
                        : "Tools called"}
                    </span>
                    <ul>
                      {m.toolsUsed.map((id) => (
                        <li key={id}>{toolLabels[id] ?? id}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {m.status === "needs_input" && (
                  <span className="chat-status">More information needed</span>
                )}
                {m.status === "partial" && (
                  <span className="chat-status">Some tasks could not be completed</span>
                )}
              </div>
            ))}
            {busy && <ProcessingState />}
            <div ref={end} />
          </div>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <form onSubmit={send} className="chat-compose">
            <label htmlFor="chat-input">Your message</label>
            <textarea
              ref={input}
              id="chat-input"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              maxLength={4000}
              rows={2}
              placeholder="What can my agents help with?"
              disabled={busy}
              required
            />
            <div>
              <button
                type="button"
                disabled={busy || !messages.length}
                onClick={() => {
                  setMessages([]);
                  setError("");
                  setDraft("");
                  input.current?.focus();
                }}
              >
                New conversation
              </button>
              <button type="submit" disabled={busy || !draft.trim()}>
                Send
              </button>
            </div>
          </form>
        </section>
      )}
    </>
  );
}
