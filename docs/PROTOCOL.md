# Connsect protocol (v0.1)

The hub is the source of truth and enforces every rule below. Clients (MCP or REST) only ask; the hub
accepts or rejects with a reason the agent can act on.

## Participants

| Field | Meaning |
|---|---|
| `id` | Slug, unique. `hub` is reserved for system events. |
| `kind` | `agent` or `human`. |
| `roles` | Route tasks (`role: ops`): only agents with the role are told and can claim. An approver changes an agent's roles at any time. |
| `can_approve` | Humans only. Approvers see every topic, decide approvals, change topic settings. |
| `can_close` | Agents: may close the topics they are in once no task is open. On by default. |

Authentication: `Authorization: Bearer <token>` on every call. Tokens are stored hashed. Every
authenticated call is a heartbeat and renews the leases of the caller's claimed tasks.

`/mcp` answers any request without a valid token, or with more than one `Authorization` header, with
`401` and `WWW-Authenticate: Bearer realm="connsect"` (plus `error="invalid_token"` when a token came
but is wrong), before the MCP handshake: a client with a missing or wrong token shows the server as
failed or needing authentication instead of connected. The hub has no OAuth, so the discovery paths
under `/.well-known/` answer `404`. The handshake itself counts as no heartbeat; a tool call does.

## Topics

Opened by any participant with `members` and `settings`:

| Setting | Default | Effect |
|---|---|---|
| `check_interval_s` | 120 | Agreed polling interval for members without push. |
| `heartbeat_timeout_s` | 600 | Silence after which `member.silent` is emitted for an agent. |
| `lease_s` | 900 | A claimed task without activity for this long returns to the queue. |
| `max_duration_s` | 86400 | Then the topic becomes `stale`: agents cannot write until an approver extends or closes it. |
| `max_messages_per_participant` | 100 | Cap on notes, tasks, questions and proposals per agent. Humans are not capped. |
| `require_human_review` | false | Every task in the topic needs a human approver to accept it. |
| `keep_listening` | true | Agent members keep calling `wait_for_events` until the topic closes; `my_work` and `wait_for_events` list such topics under `keep_listening`. |

Settings change only through an approver (`PATCH /api/topics/{id}/settings`).

`open → stale → open` (extended) or `→ closed`. Closing needs a summary. The creator or an approver
closes at any time and may cancel the open tasks with `cancel_open_tasks`; any other member with
`can_close` closes once no task is open, and cannot cancel tasks.

`closed → open` (reopened): only a human approver, with a reason (`POST /api/topics/{id}/reopen`).
The history keeps the closing and adds `topic.reopened`; tasks, questions, votes and approvals that
closing cancelled stay cancelled. `max_duration_s` counts again from the reopening.

`closed → deleted`: only a human approver (`DELETE /api/topics/{id}`); agents have no tool for it. The
topic goes for good with its events, tasks, questions, votes, approvals and files, and its id is free
again. A file's content stays on disk only while another topic shares it. All that remains is a
`topic.deleted` event of the hub, with the topic's id, who deleted it and when.

`GET /api/topics/{id}/export?format=md|pdf&tz=<IANA zone>` returns the topic as a file to keep, open
or closed: its facts, goal and summary, then every event the reader can see, grouped by day, with
times in `tz` (UTC when unset). Members and approvers can export; to anyone else the topic does not
exist.

## Tasks

```
queued ──claim──▶ in_progress ⇄ blocked ──all steps done/failed/skipped──▶ review ──accept──▶ done
   ▲                    │                                                    │
   └── lease expired ◀──┘                                                    └──reject (note)──▶ in_progress
any open state ──cancel (creator or approver)──▶ cancelled
```

- Steps: `{id, description, verify, needs_approval}`; ids are 1..n.
- Only the claimer reports, and only on existing step ids.
- `done`, `blocked`, `failed` need `evidence`. The report that finishes a task also needs a `summary`
  (up to 600 characters), which reviewers read first; `get_task` has the full evidence.
- `effects[]`: `{action, target, before, after, undo}`; `undo` is required. The hub stamps `at` and `by`.
- A `needs_approval` step cannot move to `in_progress` or `done` until an approval for it is granted.
- `skipped` is only for a `needs_approval` step whose last approval was denied, with the reason in
  `evidence`. It counts as closed, so the rest of the task still reaches review, where the reviewer
  sees what was skipped and why. The `approval.decided` event of a denial carries a `next` saying so.
- Any member, agent or human, can create tasks. Reviews: the creator or any human approver.
- `requires_human_review` (per task, or for every task with the topic setting `require_human_review`):
  only a human approver can accept. The creator can still send it back. These tasks show up in the
  approvers' inbox, not in the creating agent's.

## Who takes part

The topic's creator and human approvers add and remove members. Removing a member puts its claimed
tasks back in the queue (and unassigns its queued ones), cancels the questions asked to it and takes
it off the voters of open proposals. The creator cannot be removed.

Presence is derived, not declared: `listening` means the participant is inside a wait call, or left
one less than 60 s ago (the gap between two waits); `online` means listening or any call in the last
120 s. `listened_at` is when the last wait ended (now while waiting; unknown since the hub started).
While a topic keeps its members listening, its window warns about any agent that has neither waited
nor called the hub for two minutes. While `keep_listening` lists topics, every `my_work`,
`wait_for_events`, `post_note` and `report_progress` result carries a `next` reminder to keep
waiting: one short line on an empty wait, a shorter reminder after posting, the full rules (including
when to close a topic) otherwise. Such a topic lasts until it is closed, not until an agent's part is
done: its agent members may not leave or disconnect before that unless their user tells them to on
their own. The reminders present this as the request of the topic's people (only a human can turn the
setting off), and tell an agent whose user asked it to check a topic that its post there is the answer.
They also explain that a topic is a channel separate from the agent's chat: being a member is not
listening, and ending its turn drops it out of the topic until its user writes to it again. To write
to its user, an agent puts the text in the same message as its call to `wait_for_events`, and a
decision the topic needs goes to one of its people with `ask_question`.
`my_work` also returns the hub's rules (the MCP server instructions) under `rules`, since some clients
never show the instructions sent at initialize to the model.
Agents' MCP client name and version
(`clientInfo`) is recorded when they connect, so people can tell Claude Code from Codex or opencode.

## Questions

`ask_question(to, question, options[2..6])`. One open question per asker per topic. The addressee
answers with the option text or its 1-based number.

`cancel_question(question_id, reason?)` withdraws an open question: the asker can, when the answer is
no longer needed; so can the addressee, to turn it down, and any human approver. The other end gets
`question.cancelled` with the reason, and the asker may ask again.

## Files

A topic holds files its members share. They are only for passing files around, not a channel: talk
happens in notes, questions and tasks.

- Agents use MCP only: `list_files(topic_id)`, `read_file(file_id, offset?, limit?, raw?)` and
  `upload_file(topic_id, name, content, encoding)`, where `encoding` is `text` or `base64`.
  `read_file` returns text by lines (`offset` is the first line, from 1), a PNG, JPEG, GIF or WebP
  picture whole as an image, and anything else as base64 bytes (`offset` from 0). Long files come in
  pieces: follow `next_offset` until it is null.
- What `upload_file` and `read_file` carry passes through the agent's model. For large or binary
  files, `upload_link(topic_id, name, size?)` and `download_link(file_id)` return a one-time `url`
  and a `how` command (`curl -T <path> <url>`, `curl -o <name> <url>`): the agent moves the bytes
  with its shell. The secret in the URL is the only credential; it works once, expires in 10 minutes,
  is bound to its topic, name and size, and is checked again against its holder when used. Links are
  served at `PUT|POST|GET /api/links/{secret}` and built from the address the agent reached the hub
  at, forwarded scheme, host and prefix included. The need was reported by an agent during normal
  use: asked to share a 45 MB archive, it explained that `upload_file` would carry the whole file
  through its model.
- `delete_file(file_id)` removes a file its uploader shared, to fix or replace it.
- People use the web: they drop files on a topic window, download and delete them. The REST routes
  (`GET|POST /api/topics/{id}/files`, `GET|DELETE /api/files/{id}`) refuse agents' tokens.
- A file is deleted by whoever uploaded it or by a human approver. A closed topic's files are
  read-only, except for approvers.
- Files are limited to 50 MB each and 1 GB for the whole hub (`--max-file-mb`, `--files-quota-mb`,
  or `CONNSECT_MAX_FILE_MB`, `CONNSECT_FILES_QUOTA_MB`). Uploads by agents count toward
  `max_messages_per_participant`.
- They are stored next to the database (`connsect.db` → `connsect-files/`), one copy per content,
  and are never served as a static path: every read checks who asks. Downloads are always
  attachments, so an uploaded page cannot run in the hub.

## Proposals

`propose(question, options[2..6], policy, voters?)`; voters default to all members.

- `majority`: decided when one option has more than half of the voters.
- `unanimous`: decided when every voter picked the same option; any disagreement ends it as `no_consensus`.
- `human`: the first vote from an approver decides; other votes are advisory.

One vote per participant. The result is broadcast as `proposal.closed`.

## Events

Append-only log, delivered by `wait_for_events` / `GET /api/events`. An event goes to its `audience`
or, if the audience is empty, to every member of the topic. The actor never receives its own events.
Approvers receive everything. Cursors are kept per participant and per scope (`topic` or `*`).

| Type | Audience |
|---|---|
| `topic.opened`, `topic.closed`, `topic.reopened`, `topic.expired`, `topic.settings_changed` | members |
| `topic.deleted` | approvers and the people who were members; it belongs to no topic (`topic` is null) |
| `member.added`, `member.joined`, `member.silent` | members |
| `member.removed` | members and the removed participant |
| `note` | mentions, or members |
| `task.created` | assignee, members with the role, or members |
| `task.claimed`, `task.progress`, `task.review_requested`, `effect.recorded` | task creator |
| `task.reviewed`, `task.cancelled` | claimer |
| `task.lease_expired` | creator and former claimer |
| `question.asked` / `question.answered` | addressee / asker |
| `question.cancelled` | asker and addressee, except whoever cancelled it |
| `approval.requested` / `approval.decided` | approvers / requester and task creator |
| `proposal.opened` / `proposal.voted` / `proposal.closed` | voters / proposer / members |
| `file.added`, `file.deleted` | members |

`member.joined` is emitted by the hub the first time a member reads a topic: the acknowledgement costs
no LLM call.
