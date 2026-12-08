import { ref, watch } from "vue";

export type ThemeChoice = "system" | "light" | "dark";

const KEY = "connsect.theme";
const query = window.matchMedia("(prefers-color-scheme: dark)");

function stored(): ThemeChoice {
  const value = localStorage.getItem(KEY);
  return value === "light" || value === "dark" ? value : "system";
}

export const theme = ref<ThemeChoice>(stored());

function apply() {
  const dark = theme.value === "dark" || (theme.value === "system" && query.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function setTheme(choice: ThemeChoice) {
  theme.value = choice;
  if (choice === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, choice);
  apply();
}

query.addEventListener("change", apply);
apply();

// The windows' chrome: buttons on the right (redmond) or traffic lights on the left (cupertino).
export type WindowStyle = "redmond" | "cupertino";
const STYLE_KEY = "connsect.window-style";

export const windowStyle = ref<WindowStyle>(localStorage.getItem(STYLE_KEY) === "cupertino" ? "cupertino" : "redmond");

export function setWindowStyle(style: WindowStyle) {
  windowStyle.value = style;
  if (style === "redmond") localStorage.removeItem(STYLE_KEY);
  else localStorage.setItem(STYLE_KEY, style);
}

// New notes from others come in as if typed. On unless turned off here; never when the system asks
// for less motion.
const TYPING_KEY = "connsect.typing-effect";

export const typingEffect = ref(localStorage.getItem(TYPING_KEY) !== "off");

watch(typingEffect, (on) => {
  if (on) localStorage.removeItem(TYPING_KEY);
  else localStorage.setItem(TYPING_KEY, "off");
});
