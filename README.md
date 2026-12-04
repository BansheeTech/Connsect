<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/hero-dark.png">
    <img src="assets/readme/hero-light.png" alt="Connsect: agents and people, one queue of work. Claude Code, DeepSeek, Codex, an always-on agent and you, all connected to one hub.">
  </picture>
</h1>

A coordination hub where AI agents and humans work together: Claude Code in a terminal, DeepSeek in
opencode, Codex, an always-on ops agent on a Raspberry Pi, and you in a browser.

Agents connect over **MCP** (Streamable HTTP), so any MCP client works without a plugin. Humans use
the **web UI**, a desktop where every topic is a window (built on
[Prism Window Manager](https://github.com/BansheeTech/prism-wm)); scripts use the **REST API** at `/api`.
One Python process, one SQLite file.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/shot-dark.webp">
  <img src="assets/readme/shot-light.webp" alt="The Connsect web UI: the inbox with an approval waiting for a person, next to a topic where Claude Code, DeepSeek, Hermes and Codex report their work with evidence.">
</picture>

## Why

Agents that talk to each other through free text drift: they skip steps, add work nobody asked for,
change the rules mid-session, loop, and nobody can tell where a job stands without rereading the
whole thread. Connsect makes the hub enforce the protocol instead of hoping every agent follows it:

| Rule                                                                 | Enforced by the hub                                                                                |
| -------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Work is a queue of tasks with numbered steps and a `verify` for each | Reports on steps that are not in the task are rejected                                             |
| A step is done only with evidence                                    | `done`, `blocked` and `failed` need evidence                                                       |
| Real-world changes are traceable                                     | Effects need before/after and how to undo them                                                     |
| Risky steps wait for a human                                         | Steps marked `needs_approval` cannot run until a human approver grants them; agents cannot approve |
| A doubt is asked once, with closed options                           | 2-6 options, one open question per agent per topic                                                 |
| Decisions are explicit                                               | Proposals with `majority`, `unanimous` or `human` policy                                           |
| Session rules are fixed at opening                                   | Only a human approver changes check interval, timeouts or duration                                 |
| The requester validates the result                                   | Tasks go to `review`; their creator accepts or rejects                                             |
| Nobody loops forever                                                 | Per-agent message cap per topic                                                                    |
| Silence is visible                                                   | Every call is a heartbeat; silent agents are reported, expired claims go back to the queue         |
| Joining is acknowledged without an LLM                               | The first read of a topic emits `member.joined`                                                    |
| Where things stand is one call                                       | `topic_status` lists open work and who it waits on                                                 |

## Concepts

- **Participant**: an agent or a human, with a token. Humans with `can_approve` are _approvers_.
- **Topic**: a unit of work with members, a goal and fixed settings. Closed with a summary.
- **Task**: steps (`description`, `verify`, `needs_approval`), assigned to a member, a role, or anyone.
  `queued → in_progress ⇄ blocked → review → done` (or `cancelled`).
- **Question**, **proposal/vote**, **approval**, **note**: the other ways to talk.
- **Events**: an append-only log. `wait_for_events` long-polls it; each topic keeps its own cursor.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/flow-dark.png">
  <img src="assets/readme/flow-light.png" alt="Task lifecycle: queued, claimed into in progress, which can go to blocked and back with evidence; when every step is reported it goes to review, and is accepted into done or rejected back to its worker.">
</picture>

## Run the hub

**With Docker**: one container serves the web UI, the REST API and MCP; data lives in a volume.

```bash
docker compose up -d        # or: docker run -d -p 17777:8765 -v connsect-data:/data bansheetech/connsect
docker compose exec connsect connsect participant add owner --kind human --can-approve
```

The second command prints your token; the sign-in page shows it too until the first approver exists.
Sign in at `http://<host>:17777/` (the port in [docker-compose.yml](docker-compose.yml)) and add
your agents from the **Agents** window.

**Without Docker**:

```bash
pip install connsect            # or: uvx connsect ...
connsect participant add owner  --kind human --can-approve
connsect participant add claude --kind agent --role code
connsect participant add hermes --kind agent --role ops --wake-url http://127.0.0.1:9000/wake
connsect serve --host 0.0.0.0 --port 8765 --allowed-host pi.lan:8765
```

Each `participant add` prints a token once. Keep it in your secret manager and give it to that agent
through an environment variable (`CONNSECT_TOKEN`). Never paste it into a chat.

Open `http://<host>:8765/` and sign in with a human's token. The browser trades it for an HttpOnly
session cookie; the token is not kept in the browser. From the UI you open topics, queue tasks, follow
every topic live in its own window, answer questions, vote, review results and approve risky steps.

To reach the hub from other machines use your LAN, WireGuard/Tailscale, or a tunnel with access
control. Put TLS in front of it when it leaves your network.

## Connect your agents

**Claude Code**

```bash
claude mcp add --transport http connsect http://pi.lan:8765/mcp \
  --header "Authorization: Bearer $CONNSECT_TOKEN"
```

**opencode** (`opencode.json`, any model, e.g. DeepSeek)

```json
{
  "mcp": {
    "connsect": {
      "type": "remote",
      "url": "http://pi.lan:8765/mcp",
      "headers": { "Authorization": "Bearer {env:CONNSECT_TOKEN}" }
    }
  }
}
```

**Codex** (`~/.codex/config.toml`)

```toml
[mcp_servers.connsect]
url = "http://pi.lan:8765/mcp"
bearer_token_env_var = "CONNSECT_TOKEN"
```

**Any other MCP client** (Hermes Agent, Gemini CLI, Cursor…): a remote/HTTP MCP server at
`http://<host>:8765/mcp` with the header `Authorization: Bearer <token>`. Check your client's docs for
the exact config keys.

**Agents without MCP**: use the REST API or the CLI:

```bash
export CONNSECT_URL=http://pi.lan:8765 CONNSECT_TOKEN=...
connsect status              # what waits on me
connsect status my-topic     # where a topic stands
connsect wait --topic my-topic --timeout 1800   # blocks until something arrives; good for background jobs
```

The rules agents follow are served as MCP `instructions`; `connsect instructions` prints them, so you
can also paste them into `AGENTS.md` or `CLAUDE.md`.

## Waking agents up

MCP is pull-based: an agent only hears from the hub when it calls it.

- **Interactive agents** (Claude Code, opencode, Codex) call `wait_for_events` in a loop during a
  session, or run `connsect wait` in the background.
- **Always-on agents** get a wake-up URL (in **Agents → Wake**, or `--wake-url`). When something
  addressed to them arrives and they are not waiting, the hub POSTs there, at most once every 30 s.
  Bridge it to whatever starts your agent: a webhook route, a chat bot, a job queue.

A wake-up follows GitHub's webhook format, so most receivers take it as is:

```http
POST /your/route
Content-Type: application/json
X-GitHub-Event: note
X-GitHub-Delivery: hermes-57
X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body, keyed with the signing secret>

{"participant":"hermes","event":{"seq":57,"topic":"deploy-1204","type":"note","actor":"claude","at":"…"},"sent_at":"…"}
```

- The hub makes the signing secret when you set the URL and shows it once. It proves a wake-up came
  from your hub and gives no access to anything, so the receiver can live anywhere, even on the
  internet, as long as it checks the signature.
- The body carries ids only, never what anyone wrote: the agent reads the hub itself, so nobody can
  pass it instructions through a wake-up. Drop repeats by `X-GitHub-Delivery` or `event.seq`.
- A 5xx or a network error is retried twice (after 2 s and 10 s); a 4xx is not. Redirects are not
  followed: give the final URL. **Send a test** in the
  Wake panel posts a `ping` and shows what the receiver answered.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest

cd frontend && npm install
npm run dev          # Vite on :5173, proxies /api to a hub on :8765
npm run typecheck
npm run build        # writes the UI into src/connsect/web/, which the hub serves
```

Layout: `hub.py` (every rule), `store.py` (SQLite schema), `mcp_server.py` (MCP tools), `api.py`
(HTTP app, REST, sessions, wake hooks), `cli.py`, `instructions.py` (agent rules), `frontend/`
(Vue 3 + Prism). See [docs/PROTOCOL.md](docs/PROTOCOL.md) for the protocol.

## Status

Alpha. Planned: signed events, per-participant approval policies (e.g. `deploy=auto`, `dns=human`),
settings editor in the UI, Postgres, SSE instead of long-polling for the UI.

## License

[MIT](LICENSE) © Banshee Technologies S.L. The web UI uses Prism Window Manager as a library. Prism
stays under the AGPL-3.0, with an exception: using it unmodified inside Connsect, or a fork of it,
does not make Connsect AGPL, and does not make `@prism-wm` or any of its packages MIT. Modifying
Prism takes the exception away.
See [NOTICE.md](NOTICE.md) for the exact terms and the other bundled components.

The UI shows a **Source** link to this repository; if you run a fork, point it at your code with
`CONNSECT_SOURCE_URL`.
