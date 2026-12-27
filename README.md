# Autonomous Agentic Platform

For SAP BTP Kyma container deployment with XSUAA login, see [deploy/kyma/README.md](deploy/kyma/README.md).

React agent workspace backed by FastAPI and SAP AI Core. The workflow builder lets users add nodes from a palette, connect them on a canvas, configure agents and tools, save named graphs, and run them. The tax calculator is a demonstration tool with a fixed **10% rate**, decimal arithmetic, and half-up rounding to two decimal places. It is not a jurisdiction-specific tax engine.

## Run locally

Keep your SAP configuration in the existing root `.env` file, including `AICORE_DEPLOYMENT_ID` and your SAP AI Core authentication settings. Credentials stay on the Python server.

```sh
my_tax_agent/bin/python -m pip install -r requirements.txt
cd frontend
npm install
npm run build
cd ..
my_tax_agent/bin/python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. Build the frontend before starting the API so it can serve the built files.

For frontend development, leave the API running and run `npm run dev` inside `frontend` in another terminal. Open the Vite URL (normally http://127.0.0.1:5173); `/api` requests are proxied to port 8000.

The command-line agent still works with `my_tax_agent/bin/python main.py`.

## Verification

```sh
my_tax_agent/bin/python -m unittest discover -s tests
cd frontend
npm run build
```

`POST /api/calculate` accepts `{"amount":"1000.00"}` and routes through the orchestrator. It returns decimal strings for `amount`, `tax`, `total`, the rate and the agent explanation only when the approved calculator ran with the requested amount. Invalid amounts return 422; provider failures or a missing/mismatched tool result return 502. `GET /api/health` checks the web server, not SAP availability.

This is a local application without authentication. Add authentication and deployment-specific controls before exposing it publicly.

## Chat assistant

Use **Ask the orchestrator** to open the React conversation panel. Ask “Calculate tax on 5000” and follow up with “What about 7500?” The latest 39 messages are sent as context; New conversation clears it. History stays in browser memory and is cleared on reload.

`POST /api/chat` accepts `{"messages":[{"role":"user","content":"Calculate tax on 5000"}]}`. Messages must alternate user/assistant and start and end with a user message. The response includes `status`, `message`, `agent`, `tools_used`, `attempts`, a `trace`, and a `tasks` array with each task's result. A mixed outcome has status `partial`.

### Supervisor workflow

- `agent_models.py`: typed task-plan, dependency, routing, and API response contracts.
- `tool_execution.py`: a registry for local Python tools and a generic dispatcher for registered HTTP/MCP tools.
- `result_rendering.py`: a generic formatter for repeated tool results, without tool-specific output columns.
- `specialists.py`: the shared SAP model and grounded answer formatter. Legacy specialist helpers remain for compatibility, but the platform API does not call them.
- `orchestrator.py`: plans up to 12 actions as a dependency graph. Each step routes through the supervisor and one approved tool. A dependent step receives its prerequisite's tool result. A `for_each` step repeats its selected action for up to 20 records, binding a requested value to one unambiguous field in the returned records. Tool permissions and arguments are checked in Python on every call. Each call can try up to eight agents without repeating one; at most two tool calls run concurrently.
- `api.py`: async chat and invoice endpoints with a 180-second workflow deadline. Both use the orchestrator; the standalone CLI still uses the original agent.
- `frontend/src/Chat.jsx`: sends conversation context, displays each task's answer and status, and restores failed drafts for retry. Routing metadata is not sent back as conversation content.

A specialist returning `unsupported` lets the supervisor choose another suitable specialist for that task. `needs_input` returns a clarification question for that task. A failed task does not discard another task's successful answer; the combined response reports each outcome. A single-task technical failure returns HTTP 502, and the workflow deadline returns 504. Unsupported tasks receive a specific reason when the tool planner can identify one, or a generic limitation message otherwise.

Planning and routing remain model decisions, not formal intent-classification guarantees. All calculations use the fixed 10% demonstration rule. History stays in the browser and is supplied per request; there is no shared server conversation state. Responses are not streamed. A normal step calls one tool; a `for_each` step calls one tool per source record. A dependent step is skipped when its prerequisite cannot complete. The API has a 180-second deadline, so long chains may need smaller requests or streaming in a future version.

HTTP and MCP tools registered through the connection library can be assigned to any enabled agent. Dependent steps use redacted structured tool results, and repeated steps can pass one field or the whole record to another agent. The executor selects a collection or field only when the actual result identifies it unambiguously. Plain unstructured text cannot supply records for a repeated step. Local Python tools still need an implementation in the tool registry.

After Python changes, restart the backend, or use `--reload` for local development. Use port 5173 for automatic CSS/React updates; port 8000 serves the last `npm run build` output.

Tests cover fallback, loop prevention, clarification, unsupported requests, tool-only answers, context forwarding, provider errors, deadline cancellation, and the existing invoice endpoint.

## Dynamic agent library

Click **Workflows** to open the workflow list, then choose **Create workflow** or open an existing one. On the canvas, drag or click blocks from the palette and connect their handles in this order: **Chat trigger → Orchestrator → Agent → Tool → Answer**. Select an Agent block to choose a saved specialist or create a new one in the inspector; select a Tool block to choose a built-in/API/MCP tool. **Save draft** keeps incomplete work. **Publish** requires a complete, approved path and stores a snapshot of the workflow graph. Later draft edits do not change that published snapshot until you publish again. **Run workflow** in the builder tests the saved draft. The orchestrator chooses among connected agents and their connected tools. An agent must also approve its connected tools in **Agent library** or when creating the agent in the inspector. The two tax specialists are seeded on first use and can be edited or disabled there.

Workflow endpoints: `GET/POST /api/workflows`, `GET/PUT /api/workflows/{id}`, `POST /api/workflows/{id}/publish` with `{"revision": n}`, `POST /api/workflows/{id}/run` for the draft, and `POST /api/workflows/{id}/published/run` for the published snapshot. Both run endpoints accept the same `messages` body as `/api/chat`. Saving and publishing use revision checks; invalid graphs or incomplete runs return 422. A published snapshot preserves its graph, but the referenced agent and tool registrations are still checked at run time. The builder supports branching from one orchestrator to several agents, and from each agent to several approved tools. Model-planned tasks can use those connected paths in sequence and repeat a call for each record returned by a prior task. Canvas edges still define allowed agent/tool paths rather than explicit data dependencies. Conditional branches and scheduled triggers are future capabilities.

A **skill** is a reusable procedure selected by the same orchestrator as an agent. These registrations use the configured SAP model; they do not import arbitrary executable code, external agent endpoints, or third-party skill packages. Names and descriptions cannot grant tools that are not in the catalog.

The **Read saved reference** tool supports new knowledge domains without adding Python tools. For example, create a Shipping policy skill, describe when to select it, choose this tool, and paste your policy. It returns the saved reference verbatim; this version is not document retrieval or free-form summarization. **Test the library** sends a fresh single-turn question through the real supervisor and displays the chosen specialist, response, tool names and attempt count. It uses saved configuration, not unsaved form edits.

Storage is local SQLite at `data/library.sqlite3` (excluded from Git). Set `AGENT_LIBRARY_DB` to override the path. Registrations survive server restarts. This is one local workspace library, not separate authenticated user libraries. Keep the app bound to localhost; authentication/authorization and per-user ownership are needed before a shared deployment. Changes use revision checks to prevent silently overwriting another editor's saved changes. The library supports up to 50 entries.

Library endpoints:

- `GET /api/library/tools`: approved tool catalog.
- `GET /api/library`: all saved entries, including disabled entries.
- `POST /api/library`: create an entry.
- `PUT /api/library/{id}`: replace configuration using the last read `revision`; stale revisions return 409.

Entry fields: `name`, `kind` (`agent` or `skill`), `description`, `instructions`, `tools` (catalog IDs), `reference_text`, `enabled`. Updates also require `revision`. Chat responses include `agent_name` for dynamic display labels. Registered instructions and reference text are sent to your configured SAP model when used for routing/execution.

New Python capabilities can be added by implementing a tool, adding its metadata to `tool_catalog.py`, and registering its implementation in `tool_execution.py`. Prompt-only registration cannot create a real external integration.

## HTTP API and MCP connections

Open **Agent library → API & MCP connections**. Save a connection, test it, enable its tool(s), then switch to **Agents & skills** and assign them to an agent. Its routing description should explain the questions the new tool can answer. No server restart is needed for configuration changes.

### HTTP APIs

One HTTP connection exposes one operation. Configure the complete endpoint URL, method (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`), a tool description and an object JSON schema. GET/DELETE arguments become query parameters; POST/PUT/PATCH arguments become a JSON body. Required path parameters such as `{city}` are substituted and URL-encoded. Public fixed query parameters in the endpoint are retained. An optional dotted response path (e.g. `data.current` or `results.0`) selects part of a JSON response.

The local **Product Service** is configured against a public OData demonstration dataset. Its tool schema accepts `$top` (1–10), `$orderby` (including `ReleaseDate desc`), and an optional `$filter`; its response path is `value`. “Latest 10 products” means the ten most recent **release dates within that historical sample**. The sample does not provide live Northwind inventory, suppliers, or categories. The connection's **Result note** is appended to answers to keep that limitation visible. Connection and agent configuration are stored in local SQLite, so a separate Kyma workspace needs the same configuration when it is deployed later.

Authentication supports no auth, bearer tokens, API-key headers and API-key query parameters. Use the credential field, not the URL or JSON schema. Credentials are not model inputs. Query credentials override model arguments. The test button makes a real API request, including writes for operations that perform them; saving does not execute the operation. A tool can be tested before it is enabled for agents.

The optional **Result note** is shown after formatted answers from that connection. Use it for source context or limits that must remain visible even when the model's summary omits them. Editing a connection disables its tools until they are tested and re-enabled.

### MCP servers

Configure a remote **Streamable HTTP** or legacy **SSE** endpoint. Authentication supports bearer tokens or API-key headers. Click **Discover tools** to import tool names, descriptions and JSON input schemas, then enable individual tools. New tools and tools whose schemas/descriptions change start disabled. Rediscovery removes tools no longer advertised by the server. The maximum is 200 tools per server.

The client initializes a fresh MCP session for each discovery/call. It supports text and structured tool results, not MCP resources/prompts, interactive elicitation, OAuth login/refresh flows, local stdio command execution, or workflows that depend on a persistent session across calls. Use a remotely served endpoint and a valid manually supplied token for providers requiring OAuth access tokens.

### Credentials and execution boundaries

Credentials are encrypted with Fernet in SQLite. A separate OS-user-readable key file defaults to `data/library.key`; `CONNECTION_KEY_PATH` can override it. Keep this key with database backups: losing it requires re-entering credentials. GET responses reveal only `has_credential`. Blank credential fields retain the existing secret; supplying a value rotates it; selecting no authentication removes it. Changing the destination or authentication settings requires re-entering the secret. Configuration edits disable existing tools until re-enabled. Credential-only rotations retain tool enablement.

This is still a local, single-workspace app. It binds to localhost, validates Host/Origin, and does not offer user accounts or tenant isolation. Credentials, requests and upstream results must only be used with trusted destinations. Before shared hosting, add authenticated administrative access and per-user authorization. Agent tool results go to the configured SAP model and the chat UI; credential values are redacted from returned tool text, but other sensitive API results are not automatically classified or removed.

Requests stay on the configured origin, do not follow redirects, use normal TLS verification, and have bounded timeouts. Local/private destinations require an explicit connection checkbox; metadata/link-local/reserved targets remain blocked. Validated DNS addresses are pinned for actual socket connections. Sending credentials to a public HTTP endpoint is rejected; use HTTPS. Tool outputs are limited to 3,000 characters, and HTTP response bodies to 256 KB. Only local JSON Schema references are supported. Network errors and validation errors do not echo credentials.

Enabled operations may execute automatically when an agent chooses them. The connection tester shows the raw, redacted result; chat uses tool-backed text rather than an invented model response. An entry remains routable when at least one assigned tool is available; unavailable tools are removed from that task's permitted choices.

Connection endpoints:

- `GET/POST /api/connections`: list/create connections (credentials are write-only).
- `PUT /api/connections/{id}`: update with a revision check.
- `POST /api/connections/{id}/discover`: discover MCP tools.
- `PATCH /api/connections/tools/{id}`: enable/disable a tool using its revision.
- `POST /api/connections/tools/{id}/test`: execute with `{"arguments": {...}}`.

Tests include local HTTP and real MCP protocol fixtures for both remote transports. They do not query live weather or use user credentials.
