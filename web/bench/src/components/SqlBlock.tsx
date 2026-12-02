import { ReactNode, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { copyText } from '../export';

const SQL_KEYWORDS = new Set([
  'SELECT', 'FROM', 'WHERE', 'JOIN', 'INNER', 'LEFT', 'RIGHT', 'FULL', 'OUTER', 'CROSS', 'ON', 'USING',
  'GROUP', 'BY', 'ORDER', 'HAVING', 'LIMIT', 'OFFSET', 'FETCH', 'FIRST', 'NEXT', 'ROWS', 'ONLY',
  'AS', 'AND', 'OR', 'NOT', 'IN', 'IS', 'NULL', 'TRUE', 'FALSE', 'BETWEEN', 'LIKE', 'ILIKE', 'ESCAPE',
  'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'CAST', 'TRY_CAST', 'EXTRACT', 'INTERVAL',
  'WITH', 'RECURSIVE', 'UNION', 'ALL', 'INTERSECT', 'EXCEPT', 'DISTINCT', 'EXISTS', 'ANY', 'SOME',
  'OVER', 'PARTITION', 'RANGE', 'UNBOUNDED', 'PRECEDING', 'FOLLOWING', 'CURRENT', 'ROW',
  'ASC', 'DESC', 'NULLS', 'LAST', 'ROLLUP', 'CUBE', 'GROUPING', 'SETS', 'UNNEST', 'LATERAL', 'VALUES',
  'CREATE', 'REPLACE', 'VIEW', 'TABLE', 'DROP', 'SHOW', 'DESCRIBE',
]);

const SQL_TOKEN_RE = /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:''|[^'])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

function highlightSql(sql: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of sql.matchAll(SQL_TOKEN_RE)) {
    const idx = m.index ?? 0;
    if (idx > last) parts.push(sql.slice(last, idx));
    const tok = m[0];
    if (tok.startsWith('--') || tok.startsWith('/*')) {
      parts.push(<span key={i++} className="text-faint italic">{tok}</span>);
    } else if (tok.startsWith("'")) {
      parts.push(<span key={i++} className="text-warn">{tok}</span>);
    } else if (/^\d/.test(tok)) {
      parts.push(<span key={i++} className="text-good">{tok}</span>);
    } else if (SQL_KEYWORDS.has(tok.toUpperCase())) {
      parts.push(<span key={i++} className="text-accent-text font-medium">{tok}</span>);
    } else {
      parts.push(tok);
    }
    last = idx + tok.length;
  }
  if (last < sql.length) parts.push(sql.slice(last));
  return parts;
}

export function SqlBlock({ sql, maxHeight = 'max-h-80' }: { sql: string; maxHeight?: string }) {
  const [copied, setCopied] = useState(false);

  return (
    <div className="group relative min-w-0">
      <button
        type="button"
        onClick={async (e) => {
          e.stopPropagation();
          if (await copyText(sql)) {
            setCopied(true);
            setTimeout(() => setCopied(false), 1800);
          }
        }}
        aria-label={copied ? 'SQL copied' : 'Copy SQL'}
        title={copied ? 'Copied' : 'Copy SQL'}
        className={`absolute top-2 right-2 z-10 inline-flex items-center justify-center gap-1 h-7 rounded-md border border-line bg-surface text-muted hover:text-fg hover:border-line-strong hover:bg-raised transition-colors duration-150 ${
          copied ? 'px-2 text-[11px] font-medium text-good hover:text-good' : 'w-7'
        }`}
      >
        {copied ? <Check className="w-3.5 h-3.5" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
        {copied && <span>Copied</span>}
      </button>
      <span className="sr-only" aria-live="polite">
        {copied ? 'SQL copied to clipboard' : ''}
      </span>
      <pre
        className={`p-3.5 pr-12 rounded-lg bg-surface-2 border border-line text-fg-2 overflow-auto ${maxHeight} whitespace-pre font-mono text-[12.5px] leading-relaxed`}
      >
        <code>{highlightSql(sql)}</code>
      </pre>
    </div>
  );
}
