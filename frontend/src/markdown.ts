import DOMPurify from "dompurify";
import MarkdownIt from "markdown-it";

// What people and agents write in a topic, rendered as Markdown. The text comes from any participant,
// so raw HTML is never passed through: `<script>` shows as text. markdown-it also refuses
// `javascript:`, `vbscript:` and most `data:` links on its own.
const md = new MarkdownIt({ html: false, linkify: true, breaks: true });

// Links leave the hub in a new tab and tell the other side nothing about where they came from.
md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  tokens[idx].attrSet("target", "_blank");
  tokens[idx].attrSet("rel", "noopener noreferrer");
  return self.renderToken(tokens, idx, options);
};

// An image would load from wherever its author points, as soon as the topic opens. It becomes a link.
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const src = token.attrGet("src") ?? "";
  const alt = self.renderInlineAsText(token.children ?? [], options, env) || src;
  const esc = md.utils.escapeHtml;
  return `<a href="${esc(src)}" target="_blank" rel="noopener noreferrer">${esc(alt)}</a>`;
};

// `@id` of a topic member stands out, as the hub reads it as a mention. An `@` inside a word, as in
// an email address, is left alone.
const HANDLE = /^@([a-z0-9][a-z0-9-]*)/;
md.inline.ruler.before("emphasis", "mention", (state, silent) => {
  if (state.src.charCodeAt(state.pos) !== 0x40 /* @ */) return false;
  if (state.pos > 0 && /[\w.@-]/.test(state.src[state.pos - 1])) return false;
  const match = HANDLE.exec(state.src.slice(state.pos));
  const members: string[] | undefined = state.env?.members;
  if (!match || (members && !members.includes(match[1]))) return false;
  if (!silent) state.push("mention", "", 0).content = match[1];
  state.pos += match[0].length;
  return true;
});
md.renderer.rules.mention = (tokens, idx) => `<span class="mention">@${md.utils.escapeHtml(tokens[idx].content)}</span>`;

// A second wall behind markdown-it: whatever it renders passes through DOMPurify, kept to the tags and
// attributes Markdown produces. If a rule above, or markdown-it itself, ever lets markup through, it
// still cannot run code, load anything, or dress up as the app's own controls.
const purify = DOMPurify(window);
const SAFE_CLASS = /^(mention|language-[\w-]+)$/;
purify.addHook("uponSanitizeAttribute", (_node, data) => {
  if (data.attrName === "class" && !SAFE_CLASS.test(data.attrValue)) data.keepAttr = false;
});
purify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});
const PURIFY = {
  ALLOWED_TAGS: [
    "p", "br", "strong", "em", "s", "code", "pre", "blockquote", "ul", "ol", "li", "hr", "a", "span",
    "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tr", "th", "td",
  ],
  ALLOWED_ATTR: ["href", "target", "rel", "class", "start"],
};

export function sanitize(html: string): string {
  return purify.sanitize(html, PURIFY);
}

// The timeline renders again on every event; the same note keeps its HTML.
const cache = new Map<string, string>();
const CACHE_SIZE = 600;

export function renderMarkdown(text: string, members?: string[]): string {
  const key = `${members?.join(" ") ?? ""}\u0000${text}`;
  let html = cache.get(key);
  if (html === undefined) {
    html = sanitize(md.render(text, { members }));
    if (cache.size >= CACHE_SIZE) cache.delete(cache.keys().next().value!);
    cache.set(key, html);
  }
  return html;
}

// The same text without its marks, on one line, for a preview cut short: list items and code lines
// are kept apart by a dot.
export function plainText(text: string): string {
  const doc = new DOMParser().parseFromString(renderMarkdown(text), "text/html");
  return [...doc.body.children]
    .map((block) => (block.textContent ?? "").trim().split(/\s*\n\s*/).filter(Boolean).join(" · "))
    .filter(Boolean)
    .join(" ");
}
