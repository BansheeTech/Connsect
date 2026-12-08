import { ref, watch, type Ref } from "vue";

// Dialogs belong to the whole app and sit in the middle of the screen, wherever the window that
// opened them is, and whether it is maximized or not. Prism measures a dialog's height at its width,
// so the width must fit the screen.
const MARGIN = 16;

export function useDialogPlacement(visible: Ref<boolean>, maxWidth: number) {
  const width = ref(maxWidth);
  watch(
    visible,
    (on) => {
      if (on) width.value = Math.min(maxWidth, window.innerWidth - 2 * MARGIN);
    },
    { immediate: true },
  );
  return { width };
}
