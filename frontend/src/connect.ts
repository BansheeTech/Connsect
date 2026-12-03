export type ClientId = "claude-code" | "opencode" | "codex" | "other";

export interface ClientSetup {
  id: ClientId;
  name: string;
  where: string;
  snippet: (mcpUrl: string, token: string) => string;
}

export const CLIENTS: ClientSetup[] = [
  {
    id: "claude-code",
    name: "Claude Code",
    where: "Run this in a terminal on the agent's machine:",
    snippet: (url, token) => `claude mcp add --transport http --scope user connsect ${url} --header "Authorization: Bearer ${token}"`,
  },
  {
    id: "opencode",
    name: "opencode",
    where: 'Put this in ~/.config/opencode/opencode.json (if the file exists, add "connsect" to its "mcp" section):',
    snippet: (url, token) =>
      JSON.stringify(
        {
          $schema: "https://opencode.ai/config.json",
          mcp: { connsect: { type: "remote", url, headers: { Authorization: `Bearer ${token}` } } },
        },
        null,
        2,
      ),
  },
  {
    id: "codex",
    name: "Codex",
    where: "Add this to ~/.codex/config.toml:",
    snippet: (url, token) => `[mcp_servers.connsect]\nurl = "${url}"\nhttp_headers = { Authorization = "Bearer ${token}" }`,
  },
  {
    id: "other",
    name: "Other",
    where: "Add a remote MCP server (Streamable HTTP) in your agent's settings:",
    snippet: (url, token) => `URL:    ${url}\nHeader: Authorization: Bearer ${token}`,
  },
];

export const KICKOFF = "Use connsect: check my_work, then keep waiting for work with wait_for_events.";

export function mcpUrl(): string {
  return `${window.location.origin}/mcp`;
}

export function clientFromReport(client: string | null | undefined): ClientId {
  if (!client) return "claude-code";
  if (/claude/i.test(client)) return "claude-code";
  if (/opencode/i.test(client)) return "opencode";
  if (/codex/i.test(client)) return "codex";
  return "other";
}

// The Clipboard API is missing on plain http off localhost.
export async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}
