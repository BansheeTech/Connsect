# Connsect protocol (v0.1)

The hub is the source of truth and enforces every rule below. Clients (MCP or REST) only ask; the hub
accepts or rejects with a reason the agent can act on.

## Participants

| Field | Meaning |
|---|---|
| `id` | Slug, unique. `hub` is reserved for system events. |
| `kind` | `agent` or `human`. |
| `roles` | Used to route tasks (`role: ops`). |
| `can_approve` | Humans only. Approvers see every topic, decide approvals, change topic settings. |
| `wake_url` | Optional webhook for agents that are not always waiting. |

Authentication: `Authorization: Bearer <token>` on every call. Tokens are stored hashed. Every
authenticated call is a heartbeat and renews the leases of the caller's claimed tasks.

## Topics

Opened by any participant with `members` and `settings`:

| Setting | Default | Effect |
|---|---|---|
| `check_interval_s` | 120 | Agreed polling interval for members without push. |
| `heartbeat_timeout_s` | 600 | Silence after which `member.silent` is emitted for an agent. |
| `lease_s` | 900 | A claimed task without activity for this long returns to the queue. |
| `max_duration_s` | 86400 | Then the topic becomes `stale`: agents cannot write until an approver extends or closes it. |
| `max_messages_per_participant` | 100 | Cap on notes, tasks, questions and proposals per agent. Humans are not capped. |

Settings change only through an approver (`PATCH /api/topics/{id}/settings`).

`open → stale → open` (extended) or `→ closed`. Closing needs a summary, is done by the creator or an
approver, and refuses while tasks are open unless `cancel_open_tasks` is set.

## Tasks

```
queued ──claim──▶ in_progress ⇄ blocked ──all steps done/failed──▶ review ──accept──▶ done
   ▲                    │                                            │
   └── lease expired ◀──┘                                            └──reject (note)──▶ in_progress
any open state ──cancel (creator or approver)──▶ cancelled
```

- Steps: `{id, description, verify, needs_approval}`; ids are 1..n.
- Only the claimer reports, and only on existing step ids.
- `done`, `blocked`, `failed` need `evidence`.
- `effects[]`: `{action, target, before, after, undo}`; `undo` is required. The hub stamps `at` and `by`.
- A `needs_approval` step cannot move to `in_progress` or `done` until an approval for it is granted.
- Any member, agent or human, can create tasks. Reviews: the creator or any human approver.
- `requires_human_review` (per task, or for every task with the topic setting `require_human_review`):
  only a human approver can accept. The creator can still send it back. These tasks show up in the
  approvers' inbox, not in the creating agent's.

## Who takes part

The topic's creator and human approvers add and remove members. Removing a member puts its claimed
tasks back in the queue (and unassigns its queued ones), cancels the questions asked to it and takes
it off the voters of open proposals. The creator cannot be removed.

Presence is derived, not declared: `listening` means the participant is inside a wait call right now;
`online` means listening or any call in the last 120 s. Agents' MCP client name and version
(`clientInfo`) is recorded when they connect, so people can tell Claude Code from Codex or opencode.

## Questions

`ask_question(to, question, options[2..6])`. One open question per asker per topic. The addressee
answers with the option text or its 1-based number.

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
| `topic.opened`, `topic.closed`, `topic.expired`, `topic.settings_changed` | members |
| `member.added`, `member.joined`, `member.silent` | members |
| `member.removed` | members and the removed participant |
| `note` | mentions, or members |
| `task.created` | assignee, members with the role, or members |
| `task.claimed`, `task.progress`, `task.review_requested`, `effect.recorded` | task creator |
| `task.reviewed`, `task.cancelled` | claimer |
| `task.lease_expired` | creator and former claimer |
| `question.asked` / `question.answered` | addressee / asker |
| `approval.requested` / `approval.decided` | approvers / requester and task creator |
| `proposal.opened` / `proposal.voted` / `proposal.closed` | voters / proposer / members |

`member.joined` is emitted by the hub the first time a member reads a topic: the acknowledgement costs
no LLM call.
