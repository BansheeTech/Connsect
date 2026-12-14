import type { HubEvent } from "./api";

export type Tone = "neutral" | "info" | "success" | "warn" | "danger";

export interface Described {
  text: string;
  detail?: string;
  tone: Tone;
  taskId?: number;
  file?: { id: number; name: string };
}

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

const STEP_TONE: Record<string, Tone> = {
  pending: "neutral",
  in_progress: "info",
  done: "success",
  blocked: "warn",
  failed: "danger",
  skipped: "neutral",
  cancelled: "neutral",
};

export function statusTone(status: string): Tone {
  return (
    {
      queued: "neutral",
      in_progress: "info",
      blocked: "warn",
      review: "warn",
      done: "success",
      cancelled: "neutral",
      open: "info",
      stale: "warn",
      closed: "neutral",
      ...STEP_TONE,
    } as Record<string, Tone>
  )[status] ?? "neutral";
}

export function label(status: string): string {
  return status.replace(/_/g, " ");
}

// `name` turns a participant id into the name people know them by.
export function describe(e: HubEvent, name: (id: string) => string = (id) => id): Described {
  const d = e.data;
  switch (e.type) {
    case "topic.opened":
      return { text: "opened the topic", detail: d.goal || undefined, tone: "info" };
    case "topic.closed":
      return { text: "closed the topic", detail: d.summary, tone: "success" };
    case "topic.reopened":
      return { text: "reopened the topic", detail: d.reason, tone: "warn" };
    case "topic.expired":
      return { text: "The topic reached its maximum duration and is now stale.", tone: "warn" };
    case "topic.settings_changed":
      return { text: "changed the topic settings", detail: diffSettings(d.old, d.new), tone: "info" };
    case "member.added":
      return { text: `added ${name(d.participant)}`, tone: "neutral" };
    case "member.removed":
      return {
        text: `removed ${name(d.participant)}`,
        detail: d.requeued_tasks?.length ? `tasks back in the queue: ${d.requeued_tasks.map((t: number) => `#${t}`).join(", ")}` : undefined,
        tone: "neutral",
      };
    case "member.joined":
      return { text: "joined", tone: "neutral" };
    case "member.silent":
      return { text: `${name(d.participant)} has gone silent`, detail: d.last_seen ? `last seen ${time(d.last_seen)}` : undefined, tone: "warn" };
    case "task.created":
      return { text: `created task #${d.task_id} · ${d.title}`, detail: d.assignee ? `for ${name(d.assignee)}` : d.role ? `for role ${d.role}` : "for anyone", tone: "info", taskId: d.task_id };
    case "task.claimed":
      return { text: `claimed task #${d.task_id} · ${d.title}`, tone: "info", taskId: d.task_id };
    case "task.progress":
    case "task.review_requested":
      return {
        text: e.type === "task.review_requested" ? `finished task #${d.task_id}, waiting for review` : `reported on task #${d.task_id} · now ${label(d.status)}`,
        detail:
          e.type === "task.review_requested" && d.summary
            ? d.summary
            : [
                ...(d.steps ?? []).map((s: any) => `step ${s.id}: ${label(s.status)}${s.evidence ? ` — ${s.evidence}` : ""}`),
                ...(d.note ? [d.note] : []),
              ].join("\n"),
        tone: e.type === "task.review_requested" ? "warn" : "info",
        taskId: d.task_id,
      };
    case "task.reviewed":
      return { text: d.accepted ? `accepted task #${d.task_id}` : `sent task #${d.task_id} back`, detail: d.note || undefined, tone: d.accepted ? "success" : "warn", taskId: d.task_id };
    case "task.cancelled":
      return { text: `cancelled task #${d.task_id}`, detail: d.reason, tone: "neutral", taskId: d.task_id };
    case "task.lease_expired":
      return { text: `Task #${d.task_id} went back to the queue: ${d.was_claimed_by} stopped responding.`, tone: "warn", taskId: d.task_id };
    case "effect.recorded":
      return {
        text: `${d.action} · ${d.target}`,
        detail: `${d.before || "?"} → ${d.after || "?"}\nundo: ${d.undo}`,
        tone: "info",
        taskId: d.task_id,
      };
    case "question.asked":
      return { text: `asked ${name(d.to)}: ${d.question}`, detail: (d.options ?? []).map((o: string, i: number) => `${i + 1}. ${o}`).join("\n"), tone: "warn" };
    case "question.answered":
      return { text: `answered “${d.question}”: ${d.answer}`, tone: "success" };
    case "file.added":
      return { text: `shared the file ${d.name} (${fileSize(d.size)})`, tone: "info", file: { id: d.file_id, name: d.name } };
    case "file.deleted":
      return { text: `deleted the file ${d.name}`, tone: "neutral" };
    case "question.cancelled": {
      const verb = e.actor === d.asked_by ? "withdrew the question" : e.actor === d.to ? "turned down" : "cancelled the question";
      return { text: `${verb} “${d.question}”`, detail: d.reason || undefined, tone: "neutral" };
    }
    case "approval.requested":
      return { text: `requests approval for step ${d.step_id} of task #${d.task_id}`, detail: d.reason, tone: "warn", taskId: d.task_id };
    case "approval.decided":
      return { text: `${d.status} approval for step ${d.step_id} of task #${d.task_id}`, detail: d.note || undefined, tone: d.status === "granted" ? "success" : "danger", taskId: d.task_id };
    case "proposal.opened":
      return { text: `proposes: ${d.question}`, detail: `${(d.options ?? []).join(" · ")}  (${d.policy})`, tone: "info" };
    case "proposal.voted":
      return { text: `voted “${d.option}”`, detail: d.comment || undefined, tone: "neutral" };
    case "proposal.closed":
      return d.status === "decided"
        ? { text: `Decided: ${d.outcome}`, detail: d.question, tone: "success" }
        : { text: `No consensus on “${d.question}”`, tone: "warn" };
    default:
      return { text: e.type, detail: JSON.stringify(d), tone: "neutral" };
  }
}

function diffSettings(old: Record<string, number> = {}, next: Record<string, number> = {}): string {
  return Object.keys(next)
    .filter((k) => old[k] !== next[k])
    .map((k) => `${k}: ${old[k]} → ${next[k]}`)
    .join("\n");
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "never";
  const date = new Date(iso);
  const s = Math.round((Date.now() - date.getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return date.toLocaleDateString([], { day: "numeric", month: "short" }) + " " + date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function mentionsIn(text: string, members: string[]): string[] {
  const found = new Set<string>();
  for (const m of text.matchAll(/@([a-z0-9][a-z0-9-]*)/g)) if (members.includes(m[1])) found.add(m[1]);
  return [...found];
}

const KNOWN_CLIENTS: [RegExp, string][] = [
  [/claude[- ]?code/i, "Claude Code"],
  [/codex/i, "Codex"],
  [/opencode/i, "opencode"],
  [/gemini/i, "Gemini CLI"],
  [/cursor/i, "Cursor"],
  [/hermes/i, "Hermes"],
];

export function clientLabel(client: string | null | undefined): string {
  if (!client) return "";
  for (const [re, name] of KNOWN_CLIENTS) if (re.test(client)) return name;
  return client.split(" ")[0];
}

export function slugify(text: string): string {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
}
