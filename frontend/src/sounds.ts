// Short cues for what happens in the hub, synthesised with Web Audio: no sound files. Each kind of
// event has its own cue, and each cue can be turned off; the choice is kept in this browser.

import { reactive, watch } from "vue";
import type { HubEvent, Participant } from "./api";

export type SoundKind = "question" | "approval" | "answer" | "warning" | "done" | "note";

export const SOUND_KINDS: { id: SoundKind; label: string; hint: string }[] = [
  { id: "question", label: "Questions for you", hint: "An agent asks you something, or a vote waits on you." },
  { id: "approval", label: "Approvals", hint: "A step waits for a human approver." },
  { id: "answer", label: "Answers", hint: "Someone answers a question or casts a vote." },
  { id: "warning", label: "Warnings", hint: "An agent goes silent, a task is sent back or drops its claim, a topic runs out of time or is reopened." },
  { id: "done", label: "Done", hint: "A task is accepted, a vote is decided, a topic is closed." },
  { id: "note", label: "Notes and files", hint: "Every new note or shared file in your topics." },
];

// When several events arrive together, one cue plays: the one that most needs you.
const PRIORITY: SoundKind[] = ["approval", "question", "warning", "answer", "done", "note"];

interface SoundPrefs {
  on: boolean;
  volume: number;
  kinds: Record<SoundKind, boolean>;
}

const KEY = "connsect.sounds";
const DEFAULTS: SoundPrefs = {
  on: true,
  volume: 0.6,
  kinds: { question: true, approval: true, answer: true, warning: true, done: true, note: false },
};

function stored(): SoundPrefs {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "null") as Partial<SoundPrefs> | null;
    if (!saved) return structuredClone(DEFAULTS);
    return {
      on: saved.on ?? DEFAULTS.on,
      volume: typeof saved.volume === "number" ? Math.min(1, Math.max(0, saved.volume)) : DEFAULTS.volume,
      kinds: { ...DEFAULTS.kinds, ...saved.kinds },
    };
  } catch {
    return structuredClone(DEFAULTS);
  }
}

export const soundPrefs = reactive<SoundPrefs>(stored());
watch(soundPrefs, (prefs) => localStorage.setItem(KEY, JSON.stringify(prefs)), { deep: true });

// Browsers start audio suspended until the person interacts with the page, so the context is made,
// or woken, on the first click or key press.
let ctx: AudioContext | null = null;

function audio(): AudioContext | null {
  if (!ctx) {
    try {
      ctx = new AudioContext();
    } catch {
      return null;
    }
  }
  if (ctx.state === "suspended") void ctx.resume().catch(() => {});
  return ctx;
}

for (const type of ["pointerdown", "keydown"] as const) {
  window.addEventListener(type, () => audio(), { capture: true, passive: true });
}

interface Note {
  freq: number;
  at: number;
  dur: number;
  wave?: OscillatorType;
  gain?: number;
  // Glide to this pitch over the note, for the pop.
  to?: number;
}

const CUES: Record<SoundKind, Note[]> = {
  // A drop of water: a quick downward glide.
  answer: [{ freq: 940, to: 420, at: 0, dur: 0.09, gain: 0.9 }],
  // Two notes up, a fourth apart: something for you.
  question: [
    { freq: 659, at: 0, dur: 0.14, wave: "triangle" },
    { freq: 880, at: 0.1, dur: 0.22, wave: "triangle" },
  ],
  // The same rise, twice and brighter: it waits on a decision.
  approval: [
    { freq: 740, at: 0, dur: 0.1, wave: "triangle" },
    { freq: 988, at: 0.08, dur: 0.12, wave: "triangle" },
    { freq: 740, at: 0.24, dur: 0.1, wave: "triangle" },
    { freq: 988, at: 0.32, dur: 0.2, wave: "triangle" },
  ],
  // Two low notes down.
  warning: [
    { freq: 392, at: 0, dur: 0.16, wave: "triangle", gain: 1.1 },
    { freq: 277, at: 0.14, dur: 0.3, wave: "triangle", gain: 1.1 },
  ],
  // A soft major chord, rolled.
  done: [
    { freq: 523, at: 0, dur: 0.5, gain: 0.6 },
    { freq: 659, at: 0.05, dur: 0.48, gain: 0.55 },
    { freq: 784, at: 0.1, dur: 0.46, gain: 0.5 },
  ],
  // A light tick.
  note: [{ freq: 1500, at: 0, dur: 0.03, gain: 0.45 }],
};

// Plays a cue now, waking the audio first if needed: for the Play buttons, which are clicks themselves.
export function playSound(kind: SoundKind) {
  const ac = audio();
  if (!ac) return;
  if (ac.state === "running") synth(ac, kind);
  else void ac.resume().then(() => synth(ac, kind)).catch(() => {});
}

function synth(ac: AudioContext, kind: SoundKind) {
  const master = ac.createGain();
  master.gain.value = 0.22 * soundPrefs.volume;
  master.connect(ac.destination);
  const start = ac.currentTime + 0.01;
  let end = start;
  for (const n of CUES[kind]) {
    const t = start + n.at;
    const osc = ac.createOscillator();
    const env = ac.createGain();
    osc.type = n.wave ?? "sine";
    osc.frequency.setValueAtTime(n.freq, t);
    if (n.to) osc.frequency.exponentialRampToValueAtTime(n.to, t + n.dur);
    env.gain.setValueAtTime(0.0001, t);
    env.gain.exponentialRampToValueAtTime(n.gain ?? 1, t + 0.006);
    env.gain.exponentialRampToValueAtTime(0.0001, t + n.dur);
    osc.connect(env).connect(master);
    osc.start(t);
    osc.stop(t + n.dur + 0.02);
    end = Math.max(end, t + n.dur + 0.02);
  }
  window.setTimeout(() => master.disconnect(), (end - ac.currentTime) * 1000 + 50);
}

function kindOf(e: HubEvent, me: Participant): SoundKind | null {
  if (e.actor === me.id) return null;
  const d = e.data;
  switch (e.type) {
    case "question.asked":
      return d.to === me.id ? "question" : null;
    case "proposal.opened":
      return (d.voters ?? []).includes(me.id) || (d.policy === "human" && me.can_approve) ? "question" : null;
    case "approval.requested":
      return me.can_approve ? "approval" : null;
    case "question.answered":
    case "proposal.voted":
      return "answer";
    case "member.silent":
    case "task.lease_expired":
    case "topic.expired":
    case "topic.reopened":
      return "warning";
    case "task.reviewed":
      return d.accepted ? "done" : "warning";
    case "proposal.closed":
    case "topic.closed":
      return "done";
    case "note":
    case "file.added":
      return "note";
    default:
      return null;
  }
}

// Every open tab hears the same events; only one of them plays each cue. The last cue played is
// recorded in localStorage, and the Web Locks API, where the page has it, makes check-and-record one
// step across tabs.
const PLAYED_KEY = "connsect.sound-seq";
let lastAt = 0;

function claim(seq: number): boolean {
  if (Number(localStorage.getItem(PLAYED_KEY) ?? 0) >= seq) return false;
  localStorage.setItem(PLAYED_KEY, String(seq));
  return true;
}

export function chime(events: HubEvent[], me: Participant | null) {
  if (!me || !soundPrefs.on || !events.length) return;
  const kinds = events.map((e) => kindOf(e, me)).filter((k): k is SoundKind => !!k && soundPrefs.kinds[k]);
  if (!kinds.length) return;
  const kind = PRIORITY.find((k) => kinds.includes(k))!;
  const seq = Math.max(...events.map((e) => e.seq));
  // A tab whose audio was never woken cannot play: it leaves the cue to one that can.
  if (!ctx || ctx.state !== "running") return;
  const play = () => {
    const now = Date.now();
    if (now - lastAt < 400 || !claim(seq)) return;
    lastAt = now;
    if (ctx?.state === "running") synth(ctx, kind);
  };
  if (navigator.locks) void navigator.locks.request("connsect.sound", play);
  else play();
}
