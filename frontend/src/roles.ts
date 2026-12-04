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

/** The presets, then any other role already given to someone, so nothing set before is lost. */
export function knownRoles(extra: string[] = []): string[] {
  const others = new Set([...state.participants.flatMap((p) => p.roles), ...extra]);
  const presets = Object.keys(ROLE_PRESETS);
  return [...presets, ...[...others].filter((r) => !presets.includes(r)).sort()];
}
