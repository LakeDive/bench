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
      parts.push(<span key={i++} className="text-slate-500 italic">{tok}</span>);
    } else if (tok.startsWith("'")) {
      parts.push(<span key={i++} className="text-amber-300">{tok}</span>);
    } else if (/^\d/.test(tok)) {
      parts.push(<span key={i++} className="text-teal-300">{tok}</span>);
    } else if (SQL_KEYWORDS.has(tok.toUpperCase())) {
      parts.push(<span key={i++} className="text-sky-400 font-semibold">{tok}</span>);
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
    <div className="relative">
      <button
        type="button"
        onClick={async (e) => {
          e.stopPropagation();
          if (await copyText(sql)) {
            setCopied(true);
            setTimeout(() => setCopied(false), 1800);
          }
        }}
        className="absolute top-2 right-2 inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium bg-slate-900/90 border border-slate-700 text-slate-300 hover:text-white hover:border-sky-500/50"
        title="Copy SQL"
      >
        {copied ? <Check className="w-3 h-3 text-teal-300" /> : <Copy className="w-3 h-3" />}
        {copied ? 'Copied' : 'Copy'}
      </button>
      <pre className={`p-3 pr-20 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 overflow-auto ${maxHeight} whitespace-pre text-xs font-mono`}>
        {highlightSql(sql)}
      </pre>
    </div>
  );
}
