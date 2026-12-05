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

// The Clipboard API needs a secure context; a hub served over plain http on a LAN has none, so the
// copy falls back to the older command. That fallback must not focus an editable field: on phones a
// focused field reserves room for the keyboard, and removing it while focused leaves the page squeezed.
export async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return copyThroughEvent(text) || copyThroughSelection(text);
  }
}

// Writes the text into the copy event itself, with nothing selected or focused.
function copyThroughEvent(text: string): boolean {
  let written = false;
  const onCopy = (e: ClipboardEvent) => {
    if (!e.clipboardData) return;
    e.clipboardData.setData("text/plain", text);
    e.preventDefault();
    written = true;
  };
  document.addEventListener("copy", onCopy);
  try {
    document.execCommand("copy");
  } catch {
    /* not supported: the next way is tried */
  } finally {
    document.removeEventListener("copy", onCopy);
  }
  return written;
}

// Selects the text in a read-only field, which takes the selection without opening a keyboard, and
// gives focus back to where it was.
function copyThroughSelection(text: string): boolean {
  const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.setAttribute("aria-hidden", "true");
  // 16px keeps iOS from zooming in on the field.
  Object.assign(area.style, { position: "fixed", top: "0", left: "-9999px", fontSize: "16px", opacity: "0" });
  document.body.appendChild(area);
  area.focus({ preventScroll: true });
  area.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.blur();
  area.remove();
  window.getSelection()?.removeAllRanges();
  before?.focus({ preventScroll: true });
  return ok;
}
