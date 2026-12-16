export interface Participant {
  id: string;
  kind: "agent" | "human";
  display_name: string;
  roles: string[];
  can_approve: boolean;
  can_close: boolean;
  client?: string | null;
  icon?: Icon | null;
  last_seen?: string | null;
  online?: boolean;
  listening?: boolean;
  listened_at?: string | null;
}

export interface Icon {
  seed?: string;
  color?: number;
}

export interface HubEvent {
  seq: number;
  topic: string | null;
  type: string;
  actor: string;
  at: string;
  data: Record<string, any>;
}

export interface TopicSettings {
  check_interval_s: number;
  heartbeat_timeout_s: number;
  lease_s: number;
  max_duration_s: number;
  max_messages_per_participant: number;
  require_human_review: boolean;
  keep_listening: boolean;
}

export interface Topic {
  id: string;
  title: string;
  goal: string;
  status: "open" | "stale" | "closed";
  created_by: string;
  created_at: string;
  expires_at: string;
  closed_at: string | null;
  close_summary: string | null;
  settings: TopicSettings;
  members: string[];
  tasks: { open: number; done: number };
  last_activity: string | null;
}

export interface Effect {
  action: string;
  target: string;
  before: string;
  after: string;
  undo: string;
  at?: string;
  by?: string;
}

export interface Step {
  id: number;
  description: string;
  verify: string;
  needs_approval: boolean;
  approved: boolean;
  status: "pending" | "in_progress" | "done" | "blocked" | "failed" | "skipped" | "cancelled";
  evidence: string;
  effects: Effect[];
}

export interface Task {
  id: number;
  topic: string;
  title: string;
  instructions: string;
  status: "queued" | "in_progress" | "blocked" | "review" | "done" | "cancelled";
  created_by: string;
  assignee: string | null;
  role: string | null;
  claimed_by: string | null;
  lease_until: string | null;
  summary: string | null;
  review_note: string | null;
  requires_human_review: boolean;
  steps: Step[];
  created_at: string;
  updated_at: string;
}

export interface TopicStatus {
  topic: Topic;
  members: {
    id: string;
    kind: string;
    display_name: string;
    client: string | null;
    joined: boolean;
    last_seen: string | null;
    online: boolean;
    listening: boolean;
    listened_at: string | null;
    silent: boolean;
    messages_sent: number;
  }[];
  tasks: {
    id: number;
    title: string;
    status: Task["status"];
    assignee: string | null;
    role: string | null;
    claimed_by: string | null;
    created_by: string;
    requires_human_review: boolean;
    summary: string | null;
    steps: { id: number; status: Step["status"]; evidence: string }[];
  }[];
  open_questions: { id: number; from: string; to: string; question: string; options: string[]; task_id: number | null }[];
  pending_approvals: { id: number; task_id: number; step_id: number; requested_by: string; reason: string }[];
  open_proposals: { id: number; question: string; options: string[]; policy: string; votes: Record<string, string>; missing_votes: string[] }[];
  waiting_on: { who: string; what: string }[];
  recent_effects: (Effect & { seq: number; task_id: number; step_id: number })[];
  files: SharedFile[];
}

export interface SharedFile {
  id: number;
  topic: string;
  name: string;
  size: number;
  mime: string;
  text: boolean;
  sha256: string;
  uploaded_by: string;
  uploaded_at: string;
}

export interface MyWork {
  me: Participant;
  head_seq: number;
  topics: { id: string; title: string; status: string }[];
  claimable_tasks: { id: number; topic: string; title: string }[];
  my_tasks: { id: number; topic: string; title: string; status: string }[];
  to_review: { id: number; topic: string; title: string; created_by: string; requires_human_review: boolean }[];
  questions_for_me: { id: number; topic: string; from: string; question: string; options: string[] }[];
  votes_for_me: { id: number; topic: string; question: string; options: string[] }[];
  approvals_to_decide: { id: number; topic: string; task_id: number; step_id: number; reason: string; requested_by: string }[];
}

export interface StepInput {
  description: string;
  verify: string;
  needs_approval: boolean;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { "X-Connsect": "1" };
  // A file goes as the body itself; anything else as JSON.
  const raw = body instanceof Blob;
  if (body !== undefined) headers["Content-Type"] = raw ? "application/octet-stream" : "application/json";
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers,
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    signal,
  });
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text };
  }
  if (!res.ok) {
    const detail = Array.isArray(data?.detail) ? data.detail.map((d: any) => `${d.loc?.slice(1).join(".")}: ${d.msg}`).join("; ") : data?.detail;
    throw new ApiError(res.status, data?.error ?? detail ?? res.statusText);
  }
  return data as T;
}

/** Fetches a file with the session's headers and hands it to the browser as a download. */
async function download(path: string, filename: string): Promise<void> {
  const res = await fetch(path, { credentials: "same-origin", headers: { "X-Connsect": "1" } });
  if (!res.ok) {
    const text = await res.text();
    let message = res.statusText;
    try {
      message = JSON.parse(text).error ?? message;
    } catch {
      /* not JSON: keep the status text */
    }
    throw new ApiError(res.status, message);
  }
  const url = URL.createObjectURL(await res.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: filename });
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const q = encodeURIComponent;

export const api = {
  signIn: (token: string) => call<Participant>("POST", "/api/session", { token }),
  signOut: () => call<{ ok: boolean }>("DELETE", "/api/session"),
  me: () => call<MyWork>("GET", "/api/me"),
  participants: () => call<Participant[]>("GET", "/api/participants"),
  inviteAgent: (body: { participant_id: string; display_name: string; roles: string[]; can_close: boolean }) =>
    call<Participant & { token: string }>("POST", "/api/participants", body),
  setCapabilities: (id: string, body: { roles?: string[]; can_close?: boolean }) =>
    call<Participant>("PUT", `/api/participants/${q(id)}/capabilities`, body),
  resetAgentToken: (id: string) => call<{ token: string }>("POST", `/api/participants/${q(id)}/token`),
  deleteAgent: (id: string) => call<{ ok: boolean }>("DELETE", `/api/participants/${q(id)}`),
  setName: (id: string, display_name: string) =>
    call<Participant>("PUT", `/api/participants/${q(id)}/name`, { display_name }),
  setIcon: (id: string, icon: Icon) => call<Participant>("PUT", `/api/participants/${q(id)}/icon`, icon),
  events: (after: number, timeoutS: number, signal?: AbortSignal) =>
    call<{ events: HubEvent[]; last_seq: number }>("GET", `/api/events?after=${after}&timeout_s=${timeoutS}`, undefined, signal),

  topics: (includeClosed = false) => call<Topic[]>("GET", `/api/topics?include_closed=${includeClosed}`),
  openTopic: (body: { topic_id: string; title: string; goal: string; members: string[]; settings?: Partial<TopicSettings> }) =>
    call<Topic>("POST", "/api/topics", body),
  topic: (id: string) => call<TopicStatus>("GET", `/api/topics/${q(id)}`),
  history: (id: string, limit = 300) => call<HubEvent[]>("GET", `/api/topics/${q(id)}/events?limit=${limit}`),
  exportTopic: (id: string, format: "md" | "pdf") => {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return download(`/api/topics/${q(id)}/export?format=${format}&tz=${q(tz)}`, `${id}.${format}`);
  },
  updateSettings: (id: string, changes: Partial<TopicSettings>) => call<Topic>("PATCH", `/api/topics/${q(id)}/settings`, changes),
  addMember: (id: string, participantId: string) => call<Topic>("POST", `/api/topics/${q(id)}/members`, { participant_id: participantId }),
  removeMember: (id: string, participantId: string) => call<Topic>("DELETE", `/api/topics/${q(id)}/members/${q(participantId)}`),
  close: (id: string, summary: string, cancelOpenTasks: boolean) =>
    call<Topic>("POST", `/api/topics/${q(id)}/close`, { summary, cancel_open_tasks: cancelOpenTasks }),
  reopen: (id: string, reason: string) => call<Topic>("POST", `/api/topics/${q(id)}/reopen`, { reason }),
  deleteTopic: (id: string) => call<{ deleted: boolean }>("DELETE", `/api/topics/${q(id)}`),
  note: (id: string, text: string, mentions: string[]) => call<{ ok: boolean }>("POST", `/api/topics/${q(id)}/notes`, { text, mentions }),
  createTask: (
    id: string,
    body: { title: string; steps: StepInput[]; instructions: string; assignee: string | null; role: string | null; requires_human_review: boolean },
  ) =>
    call<Task>("POST", `/api/topics/${q(id)}/tasks`, body),
  propose: (id: string, body: { question: string; options: string[]; policy: string; voters: string[] | null }) =>
    call<{ proposal_id: number }>("POST", `/api/topics/${q(id)}/proposals`, body),

  task: (id: number) => call<Task>("GET", `/api/tasks/${id}`),
  claim: (taskId: number) => call<{ task: Task | null }>("POST", "/api/tasks/claim", { task_id: taskId }),
  review: (id: number, accept: boolean, note: string) => call<Task>("POST", `/api/tasks/${id}/review`, { accept, note }),
  cancel: (id: number, reason: string) => call<Task>("POST", `/api/tasks/${id}/cancel`, { reason }),

  answer: (questionId: number, option: string) => call<{ answer: string }>("POST", `/api/questions/${questionId}/answer`, { option }),
  uploadFile: (topicId: string, file: File) =>
    call<SharedFile>("POST", `/api/topics/${q(topicId)}/files?name=${q(file.name)}`, file),
  downloadFile: (file: { id: number; name: string }) => download(`/api/files/${file.id}`, file.name),
  deleteFile: (fileId: number) => call<{ deleted: boolean }>("DELETE", `/api/files/${fileId}`),
  cancelQuestion: (questionId: number, reason = "") =>
    call<{ status: string }>("POST", `/api/questions/${questionId}/cancel`, { reason }),
  decide: (approvalId: number, approve: boolean, note: string) =>
    call<{ status: string }>("POST", `/api/approvals/${approvalId}/decide`, { approve, note }),
  vote: (proposalId: number, option: string, comment = "") =>
    call<{ status: string; outcome: string | null }>("POST", `/api/proposals/${proposalId}/vote`, { option, comment }),
};
