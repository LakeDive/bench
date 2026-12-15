import { Marked, Renderer, type Tokens } from 'marked';

/** A heading of the page, for the "On this page" list. */
export interface TocEntry {
  id: string;
  text: string;
  depth: number;
}

export interface RenderedDoc {
  title: string;
  html: string;
  toc: TocEntry[];
}

const REPO_BLOB = 'https://github.com/LakeDive/bench/blob/main/';

const escapeHtml = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/** Plain text of an inline markdown string (for heading ids and the table of contents). */
const plain = (s: string) =>
  s
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[*_]{1,2}([^*_]+)[*_]{1,2}/g, '$1')
    .replace(/<[^>]+>/g, '')
    .trim();

/** The anchor GitHub gives a heading, so links like `install.md#1-get-the-image` work on both. */
export function slugify(text: string): string {
  return plain(text)
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s_-]/gu, '')
    .replace(/\s/g, '-');
}

const LANG_LABEL: Record<string, string> = {
  bash: 'Shell',
  sh: 'Shell',
  shell: 'Shell',
  yaml: 'YAML',
  yml: 'YAML',
  json: 'JSON',
  toml: 'TOML',
  sql: 'SQL',
  python: 'Python',
  ts: 'TypeScript',
  text: 'Text',
};

const COPY_ICON =
  '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';

/**
 * Where a link in a doc goes on the site: another doc page (`/docs/<slug>`), an anchor on this page, or the file on
 * GitHub (relative links to the repository's other files). `pageOf` maps a docs file name to its page slug.
 */
export function resolveHref(href: string, pageOf: (file: string) => string | undefined): { href: string; external: boolean } {
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return { href, external: !href.startsWith('mailto:') };
  if (href.startsWith('#')) return { href, external: false };
  const [path, anchor] = href.split('#', 2);
  const slug = /^[\w.-]+\.md$/.test(path) ? pageOf(path) : undefined;
  if (slug) return { href: `/docs/${slug}${anchor ? `#${anchor}` : ''}`, external: false };
  // relative to docs/ in the repository
  const parts = ['docs'];
  for (const p of path.split('/')) {
    if (p === '..') parts.pop();
    else if (p && p !== '.') parts.push(p);
  }
  return { href: `${REPO_BLOB}${parts.join('/')}${anchor ? `#${anchor}` : ''}`, external: true };
}

/** Render a docs markdown file to HTML with heading anchors, copyable code blocks and site links. */
export function renderDoc(source: string, pageOf: (file: string) => string | undefined): RenderedDoc {
  const toc: TocEntry[] = [];
  const seen = new Map<string, number>();
  let title = '';

  const renderer = new Renderer();
  renderer.heading = function (this: Renderer, { tokens, depth, text }: Tokens.Heading) {
    const inner = this.parser.parseInline(tokens);
    if (depth === 1 && !title) {
      title = plain(text);
      return '';
    }
    let id = slugify(text);
    const n = seen.get(id) ?? 0;
    seen.set(id, n + 1);
    if (n) id = `${id}-${n}`;
    if (depth <= 3) toc.push({ id, text: plain(text), depth });
    return `<h${depth} id="${id}"><a class="ld-doc-anchor" href="#${id}" aria-hidden="true" tabindex="-1">#</a>${inner}</h${depth}>\n`;
  };
  renderer.code = ({ text, lang }: Tokens.Code) => {
    const language = (lang || '').split(/\s/)[0].toLowerCase();
    if (language === 'mermaid') return '';
    const label = LANG_LABEL[language] ?? (language ? language.toUpperCase() : 'Code');
    return (
      `<div class="ld-doc-code"><div class="ld-doc-code-bar"><span>${escapeHtml(label)}</span>` +
      `<button type="button" data-copy aria-label="Copy" title="Copy">${COPY_ICON}<span>Copy</span></button></div>` +
      `<pre><code>${escapeHtml(text)}</code></pre></div>\n`
    );
  };
  renderer.link = function (this: Renderer, { href, tokens }: Tokens.Link) {
    const inner = this.parser.parseInline(tokens);
    const to = resolveHref(href, pageOf);
    const ext = to.external ? ' target="_blank" rel="noopener noreferrer"' : ' data-internal';
    return `<a href="${escapeHtml(to.href)}"${ext}>${inner}</a>`;
  };
  renderer.table = function (this: Renderer, token: Tokens.Table) {
    const cell = (c: Tokens.TableCell, tag: 'th' | 'td') =>
      `<${tag}${c.align ? ` style="text-align:${c.align}"` : ''}>${this.parser.parseInline(c.tokens)}</${tag}>`;
    const head = `<tr>${token.header.map((c) => cell(c, 'th')).join('')}</tr>`;
    const body = token.rows.map((r) => `<tr>${r.map((c) => cell(c, 'td')).join('')}</tr>`).join('');
    return `<div class="ld-doc-table"><table><thead>${head}</thead><tbody>${body}</tbody></table></div>\n`;
  };

  const marked = new Marked({ gfm: true, renderer });
  const html = marked.parse(source, { async: false }) as string;
  return { title, html, toc };
}
