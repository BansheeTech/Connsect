import { shallowRef } from "vue";
import type { HubEvent } from "./api";

// What the mark in the dock reacts to. Anything in the app asks for a move here; the mark plays it.
// "sleep" sends it to sleep at once, as five minutes without input do.
export type MarkMove = "look" | "blink" | "hop" | "alert" | "notice" | "happy" | "poke" | "wake" | "sleep";

// `n` changes on every cue, so the same move asked twice plays twice.
export const markCue = shallowRef<{ move: MarkMove; n: number } | null>(null);
let n = 0;

export function cueMark(move: MarkMove) {
  markCue.value = { move, n: ++n };
}

// Work that ends well, a topic closed or a task accepted, makes it happy.
export function cueFromEvents(events: HubEvent[]) {
  if (events.some((e) => e.type === "topic.closed" || (e.type === "task.reviewed" && e.data?.accepted))) {
    cueMark("happy");
  }
}
