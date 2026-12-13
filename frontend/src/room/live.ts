import { computed, onUnmounted, ref, watch, type ComputedRef, type Ref } from "vue";
import { useWindowManager } from "@prism-wm/vue";
import { wm } from "../wm";

// A browser keeps only so many 3D contexts, and each costs GPU memory, so only the room views that
// came forward most recently draw; the rest show static until they come forward again. Two, so a
// topic's window and its room's window can both draw side by side.
export const MAX_LIVE_VIEWS = 2;

// Views by when they last came forward, the most recent first.
const order = ref<symbol[]>([]);

/** Whether a view draws: it takes a place each time `front` turns true, and gives it up when it goes. */
export function useLiveView(front: Ref<boolean>): ComputedRef<boolean> {
  const id = Symbol("room-view");
  const bump = () => (order.value = [id, ...order.value.filter((v) => v !== id)]);
  watch(front, (f) => f && bump(), { immediate: true });
  onUnmounted(() => (order.value = order.value.filter((v) => v !== id)));
  return computed(() => {
    const at = order.value.indexOf(id);
    return at >= 0 && at < MAX_LIVE_VIEWS;
  });
}

/** Whether a window is in front. A dialog over it does not count: the window it came from stays in front.
 * Without a window id (a view outside the window manager) it always is. */
export function useInFront(windowId: () => string | undefined): ComputedRef<boolean> {
  const state = useWindowManager(wm);
  const front = ref<string | null>(null);
  watch(
    () => state.value.activeWindowId,
    (id) => {
      const win = state.value.windows.find((w) => w.id === id);
      if (win?.kind !== "dialog") front.value = id;
    },
    { immediate: true },
  );
  return computed(() => !windowId() || front.value === windowId());
}
