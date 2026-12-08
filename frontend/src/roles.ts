import { state } from "./state";

/** Roles route tasks: a task for a role reaches, and can be claimed by, only the agents that have it. */
export const ROLE_PRESETS: Record<string, string> = {
  code: "Writes and fixes code",
  review: "Reviews other agents' work",
  test: "Runs tests and verifies results",
  ops: "Server and system tasks",
  deploy: "Builds and deploys",
  docs: "Documentation and copy",
  research: "Researches and compares options",
  design: "UI and visual design",
  seo: "SEO and backlinks",
  security: "Security checks and audits",
};

export const roleHint = (role: string): string => ROLE_PRESETS[role] ?? "";

// One line drawing per preset, on a 16×16 grid with a 1.5 stroke; any other role gets a tag.
const circle = (cx: number, cy: number, r: number) => `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
const ROLE_ICONS: Record<string, string[]> = {
  code: ["M5.5 4.5 2 8l3.5 3.5", "M10.5 4.5 14 8l-3.5 3.5", "M9 3 7 13"],
  review: ["M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z", circle(8, 8, 2)],
  test: ["M6 1.5h4", "M6.5 1.5v4.2L2.9 12.6A1.3 1.3 0 0 0 4.1 14.5h7.8a1.3 1.3 0 0 0 1.2-1.9L9.5 5.7V1.5", "M4.6 10h6.8"],
  ops: ["M3.5 2.5h9a1 1 0 0 1 1 1v2.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V3.5a1 1 0 0 1 1-1Z", "M3.5 9h9a1 1 0 0 1 1 1v2.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1Z", "M5 4.75h.01", "M5 11.25h.01"],
  deploy: ["M8 11V2.5", "M4.5 6 8 2.5 11.5 6", "M2.5 11v1.5a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V11"],
  docs: ["M9.5 1.5H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V5Z", "M9.5 1.5V5H13", "M5.5 8.5h5", "M5.5 11h3.5"],
  research: [circle(7, 7, 4.5), "M10.3 10.3 14 14"],
  design: ["M2.5 13.5 3.4 10l7.1-7.1a1.4 1.4 0 0 1 2 2L5.4 12l-2.9 1.5Z", "M9.4 4 12 6.6"],
  seo: ["M1.5 12 5.5 8l3 3 5.5-6", "M10 5h4v4"],
  security: ["M8 1.5 13 3.5v4c0 3.2-2.1 5.6-5 7-2.9-1.4-5-3.8-5-7v-4Z", "M5.8 8 7.3 9.5 10.3 6.5"],
};
const TAG_ICON = ["M2 2.5v4.6a1 1 0 0 0 .3.7l6.4 6.4a1 1 0 0 0 1.4 0l4-4a1 1 0 0 0 0-1.4L7.7 2.3a1 1 0 0 0-.7-.3H2.5a.5.5 0 0 0-.5.5Z", circle(5, 5, 1)];

export const roleIcon = (role: string): string[] => ROLE_ICONS[role] ?? TAG_ICON;

// Closing topics: a door with an arrow leaving it, as the agent closes the topic and stops listening.
// Crossed out, for an agent that may not.
export const CLOSE_TOPICS_ICON = ["M6.5 2.5h-3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h3", "M10.5 11 13.5 8l-3-3", "M13.5 8H6.5"];
export const NO_CLOSE_ICON = [...CLOSE_TOPICS_ICON, "M2 2 14 14"];

/** The presets, then any other role already given to someone, so nothing set before is lost. */
export function knownRoles(extra: string[] = []): string[] {
  const others = new Set([...state.participants.flatMap((p) => p.roles), ...extra]);
  const presets = Object.keys(ROLE_PRESETS);
  return [...presets, ...[...others].filter((r) => !presets.includes(r)).sort()];
}
