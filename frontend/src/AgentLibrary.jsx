import React, { useEffect, useRef, useState } from "react";
import "./library.css";
import Connections from "./Connections";

const emptyEntry = () => ({
  name: "",
  kind: "agent",
  description: "",
  instructions: "",
  tools: [],
  reference_text: "",
  enabled: true,
});
function payload(entry) {
  return Object.fromEntries(
    [
      "name",
      "kind",
      "description",
      "instructions",
      "tools",
      "reference_text",
      "enabled",
    ].map((key) => [key, entry[key]]),
  );
}
async function request(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: { "Content-Type": "application/json" },
    signal: AbortSignal.timeout(120000),
  });
  const data = await response.json();
  if (!response.ok) {
    const detail =
      typeof data.detail === "string"
        ? data.detail
        : data.detail?.map((item) => item.msg).join(" ") ||
          "The request could not be completed.";
    throw new Error(detail);
  }
  return data;
}

export default function AgentLibrary({ onChange }) {
  const [view, setView] = useState("agents");
  const dialog = useRef(null),
    launcher = useRef(null);
  const [entries, setEntries] = useState([]),
    [catalog, setCatalog] = useState([]);
  const [draft, setDraft] = useState(emptyEntry),
    [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(false),
    [saving, setSaving] = useState(false);
  const [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [query, setQuery] = useState(""),
    [testing, setTesting] = useState(false),
    [testResult, setTestResult] = useState(null),
    [testError, setTestError] = useState("");
  const [filter, setFilter] = useState("");
  const saved = entries.find((entry) => entry.id === selected);
  const dirty = saved
    ? JSON.stringify(payload(saved)) !== JSON.stringify(payload(draft))
    : Boolean(
        draft.name ||
        draft.description ||
        draft.instructions ||
        draft.tools.length,
      );
  const blocked = loading || saving;
  const enabledCount = entries.filter((entry) => entry.enabled).length;

  async function load() {
    setLoading(true);
    setError("");
    try {
      const [list, tools] = await Promise.all([
        request("/api/library"),
        request("/api/library/tools"),
      ]);
      setEntries(list);
      setCatalog(tools);
      setSelected(null);
      setDraft(emptyEntry());
      setNotice("");
      setTestResult(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }
  function open() {
    setView("agents");
    dialog.current.showModal();
    load();
  }
  async function refreshCatalog() {
    try {
      setCatalog(await request("/api/library/tools"));
    } catch (err) {
      setError(err.message);
    }
  }
  function close() {
    dialog.current.close();
    launcher.current?.focus();
    onChange?.();
  }
  function edit(entry) {
    setDraft({ ...payload(entry) });
    setSelected(entry.id);
    setError("");
    setNotice("");
  }
  function create(kind = "agent") {
    setSelected(null);
    setDraft({ ...emptyEntry(), kind });
    setError("");
    setNotice("");
  }
  function change(key, value) {
    setDraft((current) => ({ ...current, [key]: value }));
    setNotice("");
  }
  async function save(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const body = selected
        ? { ...payload(draft), revision: saved.revision }
        : payload(draft);
      const result = await request(
        selected ? `/api/library/${selected}` : "/api/library",
        { method: selected ? "PUT" : "POST", body: JSON.stringify(body) },
      );
      setEntries((current) =>
        selected
          ? current.map((entry) => (entry.id === selected ? result : entry))
          : [...current, result],
      );
      setSelected(result.id);
      setDraft(payload(result));
      setTestResult(null);
      setNotice(
        result.enabled
          ? "Saved. Available to the supervisor on the next question."
          : "Saved as disabled. The supervisor will not select this entry.",
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }
  async function test(event) {
    event.preventDefault();
    if (!query.trim() || testing) return;
    setTesting(true);
    setTestResult(null);
    setTestError("");
    try {
      setTestResult(
        await request("/api/chat", {
          method: "POST",
          body: JSON.stringify({
            messages: [{ role: "user", content: query.trim() }],
          }),
        }),
      );
    } catch (err) {
      setTestError(
        err.name === "TimeoutError"
          ? "The routing test timed out. Try again."
          : err.message,
      );
    } finally {
      setTesting(false);
    }
  }
  useEffect(() => {
    const element = dialog.current;
    const cancel = (event) => {
      if (saving) event.preventDefault();
    };
    element.addEventListener("cancel", cancel);
    return () => element.removeEventListener("cancel", cancel);
  }, [saving]);

  return (
    <>
      <button ref={launcher} className="library-launch" onClick={open}>
        Agent library <span aria-hidden="true">⊞</span>
      </button>
      <dialog
        ref={dialog}
        className="library-dialog"
        aria-labelledby="library-title"
      >
        <div className="library-top">
          <div>
            <span className="library-eyebrow">Local workspace</span>
            <h1 id="library-title">A library that works with you.</h1>
            <p>
              Register a specialist. Define its scope. Let the supervisor find
              the right fit.
            </p>
          </div>
          <button
            className="library-close"
            disabled={saving}
            onClick={close}
            aria-label="Close agent library"
          >
            ×
          </button>
        </div>
        <div className="library-bar">
          <span>
            <strong>{enabledCount}</strong> enabled / {entries.length}{" "}
            registered
          </span>
          <span>Changes apply to the next question</span>
          <button type="button" onClick={load} disabled={blocked || dirty}>
            Reload library
          </button>
        </div>
        <div
          className="library-tabs"
          role="tablist"
          aria-label="Library sections"
        >
          <button
            role="tab"
            aria-selected={view === "agents"}
            disabled={saving}
            onClick={() => {
              setView("agents");
              refreshCatalog();
            }}
          >
            Agents &amp; skills
          </button>
          <button
            role="tab"
            aria-selected={view === "connections"}
            disabled={blocked || dirty}
            onClick={() => setView("connections")}
          >
            API &amp; MCP connections
          </button>
        </div>
        {view === "connections" ? (
          <Connections onCatalogChange={refreshCatalog} />
        ) : (
          <div className="library-body">
            <aside
              className="library-index"
              aria-label="Registered specialists"
            >
              <div className="library-index-title">
                <h2>Your specialists</h2>
                <button onClick={() => create()} disabled={blocked || dirty}>
                  + Register
                </button>
              </div>
              <label className="sr-label" htmlFor="library-filter">
                Filter specialists
              </label>
              <input
                id="library-filter"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Find an agent or skill"
              />
              {loading && <p role="status">Loading library…</p>}
              <div className="library-list">
                {entries
                  .filter((entry) =>
                    (entry.name + " " + entry.description)
                      .toLowerCase()
                      .includes(filter.toLowerCase()),
                  )
                  .map((entry) => (
                    <button
                      className={
                        "library-item " +
                        (selected === entry.id ? "selected" : "")
                      }
                      key={entry.id}
                      onClick={() => edit(entry)}
                      disabled={blocked || dirty}
                      aria-pressed={selected === entry.id}
                    >
                      <span className="library-item-head">
                        <span className="library-kind">
                          {entry.kind === "skill" ? "Skill" : "Agent"}
                        </span>
                        <span
                          className={
                            "library-state " + (entry.enabled ? "on" : "")
                          }
                        >
                          {entry.enabled ? "Enabled" : "Disabled"}
                        </span>
                      </span>
                      <strong>{entry.name}</strong>
                      <span className="library-item-description">
                        {entry.description}
                      </span>
                      <span className="library-tool-count">
                        {entry.tools.length}{" "}
                        {entry.tools.length === 1 ? "tool" : "tools"}
                      </span>
                    </button>
                  ))}
              </div>
              {!loading && !entries.length && (
                <p>No entries yet. Register your first specialist.</p>
              )}
              <div className="library-explainer">
                <strong>Agent or skill?</strong>
                <p>
                  An agent is a specialist with its own instructions. A skill is
                  a reusable procedure. Both run as specialists with the tools
                  you assign.
                </p>
                <p>
                  All entries use your configured SAP model. Add API or MCP
                  connections to make more tools available.
                </p>
              </div>
            </aside>
            <div className="library-content">
              <form onSubmit={save} className="library-editor">
                <div className="library-editor-title">
                  <div>
                    <h2>
                      {selected
                        ? "Configure specialist"
                        : "Register a specialist"}
                    </h2>
                    <p>
                      Be specific about the questions this entry can answer.
                    </p>
                  </div>
                  {selected && (
                    <span className="library-revision">
                      Version {saved?.revision}
                    </span>
                  )}
                </div>
                <fieldset disabled={blocked || testing}>
                  <legend className="sr-label">Specialist configuration</legend>
                  <div className="library-two">
                    <div>
                      <label htmlFor="entry-name">Name</label>
                      <input
                        id="entry-name"
                        value={draft.name}
                        onChange={(e) => change("name", e.target.value)}
                        required
                        minLength={2}
                        maxLength={80}
                        placeholder="e.g. Shipping policy"
                      />
                    </div>
                    <div>
                      <label htmlFor="entry-kind">Type</label>
                      <select
                        id="entry-kind"
                        value={draft.kind}
                        onChange={(e) => change("kind", e.target.value)}
                      >
                        <option value="agent">Agent</option>
                        <option value="skill">Skill</option>
                      </select>
                    </div>
                  </div>
                  <label htmlFor="entry-description">
                    When should the supervisor choose this?
                  </label>
                  <textarea
                    id="entry-description"
                    rows={2}
                    value={draft.description}
                    onChange={(e) => change("description", e.target.value)}
                    required
                    minLength={10}
                    maxLength={600}
                    placeholder="Use for questions about shipping times, delivery areas, and tracking."
                  />
                  <label htmlFor="entry-instructions">Instructions</label>
                  <textarea
                    id="entry-instructions"
                    rows={4}
                    value={draft.instructions}
                    onChange={(e) => change("instructions", e.target.value)}
                    required
                    minLength={10}
                    maxLength={4000}
                    placeholder="Describe the steps to follow, information to request, and requests to decline."
                  />
                  <div className="library-tools">
                    <h3>Assigned tools</h3>
                    <p>
                      Select at least one capability. A description alone does
                      not add a new tool.
                    </p>
                    {catalog.map((item) => (
                      <label
                        className={
                          "library-tool " +
                          (item.available === false ? "tool-unavailable" : "")
                        }
                        key={item.id}
                      >
                        <input
                          type="checkbox"
                          disabled={
                            item.available === false &&
                            !draft.tools.includes(item.id)
                          }
                          checked={draft.tools.includes(item.id)}
                          onChange={(e) =>
                            change(
                              "tools",
                              e.target.checked
                                ? [...draft.tools, item.id]
                                : draft.tools.filter((id) => id !== item.id),
                            )
                          }
                        />
                        <span>
                          <strong>{item.name}</strong>
                          <small>
                            {item.description}
                            {item.source && <> — {item.source}</>}
                            {item.available === false && (
                              <strong>
                                {" "}
                                · Unavailable: enable the connection and tool
                                first
                              </strong>
                            )}
                          </small>
                        </span>
                      </label>
                    ))}
                  </div>
                  {draft.tools.includes("read_registered_knowledge") && (
                    <div className="library-reference">
                      <label htmlFor="entry-reference">Saved reference</label>
                      <textarea
                        id="entry-reference"
                        rows={5}
                        value={draft.reference_text}
                        onChange={(e) =>
                          change("reference_text", e.target.value)
                        }
                        required
                        maxLength={3000}
                        placeholder="Paste the policy, FAQ, or procedure this specialist can return."
                      />
                      <p>
                        The tool returns this text as written. Include only
                        information you want it to answer with.
                      </p>
                    </div>
                  )}
                  <label className="library-enable">
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      onChange={(e) => change("enabled", e.target.checked)}
                    />
                    <span>
                      <strong>Enable in the library</strong>
                      <small>
                        Disabled entries are saved but excluded from routing.
                      </small>
                    </span>
                  </label>
                </fieldset>
                {error && (
                  <p className="error" role="alert">
                    {error}
                  </p>
                )}
                {notice && (
                  <p className="library-notice" role="status">
                    {notice}
                  </p>
                )}
                <div className="library-actions">
                  <span>
                    {dirty
                      ? "Unsaved changes"
                      : selected
                        ? "Saved configuration"
                        : "New registration"}
                  </span>
                  {dirty && (
                    <button
                      type="button"
                      className="library-secondary"
                      disabled={blocked}
                      onClick={() => (saved ? edit(saved) : create(draft.kind))}
                    >
                      Discard changes
                    </button>
                  )}
                  <button
                    className="library-primary"
                    type="submit"
                    disabled={
                      blocked ||
                      testing ||
                      !draft.tools.length ||
                      (!dirty && Boolean(selected))
                    }
                  >
                    {saving
                      ? "Saving…"
                      : selected
                        ? "Save changes"
                        : "Register specialist"}
                  </button>
                </div>
              </form>
              <section className="library-test">
                <div>
                  <h2>Test the library</h2>
                  <p>
                    Ask a question to see which enabled specialist the
                    supervisor selects. Uses saved configurations.
                  </p>
                </div>
                <form onSubmit={test}>
                  <label htmlFor="routing-question">Test question</label>
                  <div className="library-test-input">
                    <input
                      id="routing-question"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      maxLength={4000}
                      required
                      placeholder="What is our shipping policy?"
                      disabled={testing}
                    />
                    <button
                      className="library-primary"
                      disabled={testing || saving || dirty || !query.trim()}
                    >
                      {testing ? "Routing…" : "Test routing"}
                    </button>
                  </div>
                </form>
                {dirty && (
                  <p className="library-hint">
                    Save or discard changes before testing.
                  </p>
                )}
                {testError && (
                  <p className="error" role="alert">
                    {testError}
                  </p>
                )}
                {testResult && (
                  <div className="library-test-result" role="status">
                    <div>
                      <strong>{testResult.agent_name}</strong>
                      <span>{testResult.status.replaceAll("_", " ")}</span>
                    </div>
                    <p>{testResult.message}</p>
                    <small>
                      {testResult.attempts.length} specialist{" "}
                      {testResult.attempts.length === 1
                        ? "attempt"
                        : "attempts"}
                      {testResult.tools_used.length
                        ? " · " +
                          testResult.tools_used
                            .map(
                              (id) =>
                                catalog.find((t) => t.id === id)?.name || id,
                            )
                            .join(", ")
                        : ""}
                    </small>
                  </div>
                )}
              </section>
            </div>
          </div>
        )}
      </dialog>
    </>
  );
}
