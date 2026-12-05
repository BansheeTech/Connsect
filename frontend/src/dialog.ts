import { ref, watch, type Ref } from "vue";

// Prism measures a dialog's height at its width, so the width must fit the screen. It centres the
// dialog over its owner window, using the window's desktop bounds; on phones the window fills the
// screen instead, so there the dialog belongs to the whole app and is centred on the screen.
const MARGIN = 16;

export function useDialogPlacement(visible: Ref<boolean>, maxWidth: number) {
  const width = ref(maxWidth);
  const onPhone = ref(false);
  watch(
    visible,
    (on) => {
      if (!on) return;
      width.value = Math.min(maxWidth, window.innerWidth - 2 * MARGIN);
      onPhone.value = window.matchMedia("(max-width: 768px)").matches;
    },
    { immediate: true },
  );
  return { width, onPhone };
}
