import { Database, SlidersHorizontal } from 'lucide-react';
import { ConfigDiffRow, DatasetInfo, RawResult } from '../types';
import { CORE_METRIC_KEYS, MetricDef, MetricGroup, MetricKey } from '../metrics';
import { fmtBytes } from '../utils';

const EXTRA_GROUPS: MetricGroup[] = ['Timing', 'Iceberg & Scan', 'Memory & I/O', 'Access Control'];

export function MetricPicker({
  metrics,
  value,
  onChange,
}: {
  metrics: MetricDef[];
  value: MetricKey;
  onChange: (key: MetricKey) => void;
}) {
  const core = metrics.filter((m) => CORE_METRIC_KEYS.includes(m.key as (typeof CORE_METRIC_KEYS)[number]));
  const extra = metrics.filter((m) => !CORE_METRIC_KEYS.includes(m.key as (typeof CORE_METRIC_KEYS)[number]));
  const isExtraSelected = extra.some((m) => m.key === value);

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-slate-400">Metric</span>
      {core.map((m) => (
        <button
          key={m.key}
          type="button"
          onClick={() => onChange(m.key)}
          className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition ${
            value === m.key ? 'bg-sky-500 text-slate-950' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
          }`}
        >
          {m.label}
        </button>
      ))}
      {extra.length > 0 && (
        <select
          value={isExtraSelected ? value : ''}
          onChange={(e) => {
            if (e.target.value) onChange(e.target.value);
          }}
          aria-label="More metrics"
          className={`px-2.5 py-1 rounded-lg text-xs font-semibold border transition ${
            isExtraSelected
              ? 'bg-sky-500/20 text-sky-200 border-sky-400/50'
              : 'bg-slate-900 text-slate-300 border-slate-800 hover:border-slate-600'
          }`}
        >
          <option value="">More metrics ({extra.length})…</option>
          {EXTRA_GROUPS.map((g) => {
            const items = extra.filter((m) => m.group === g);
            if (!items.length) return null;
            return (
              <optgroup key={g} label={g}>
                {items.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.label}
                  </option>
                ))}
              </optgroup>
            );
          })}
        </select>
      )}
    </div>
  );
}

function flattenObj(obj: unknown, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {};
  if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
    for (const [k, v] of Object.entries(obj as Record<string, unknown>)) {
      const next = prefix ? `${prefix} / ${k}` : k;
      Object.assign(out, flattenObj(v, next));
    }
  } else if (Array.isArray(obj)) {
    out[prefix] = obj.map(String).join(', ');
  } else if (obj !== undefined && obj !== null) {
    out[prefix] = String(obj);
  }
  return out;
}

function jvmOptions(lines: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (!Array.isArray(lines)) return out;
  for (const raw of lines) {
    const ln = String(raw || '').trim();
    if (!ln || ln.startsWith('#')) continue;
    const eq = ln.indexOf('=');
    if (eq >= 0) out[ln.slice(0, eq)] = ln.slice(eq + 1);
    else out[ln] = 'set';
  }
  return out;
}

/** Compute effective config diff client-side between arbitrary configurations (e.g. cross-run ComparePage). */
export function computeConfigDiff(
  configs: Array<{ label: string; cfg?: RawResult['configurations'][number] }>,
): ConfigDiffRow[] {
  const flat: Record<string, Record<string, string>> = {};
  for (const { label, cfg } of configs) {
    const ec = (cfg?.effective_config || {}) as Record<string, unknown>;
    flat[label] = flattenObj({
      catalog: ec.catalogs || {},
      'config.properties': ec['config.properties'] || {},
      session: cfg?.session || {},
      'jvm.config': jvmOptions(ec['jvm.config']),
    });
  }
  const keys = [...new Set(Object.values(flat).flatMap((f) => Object.keys(f)))].sort();
  const rows: ConfigDiffRow[] = [];
  for (const key of keys) {
    const values: Record<string, string | null> = {};
    const distinct = new Set<string | null>();
    for (const { label } of configs) {
      const v = flat[label]?.[key] ?? null;
      values[label] = v;
      distinct.add(v);
    }
    if (distinct.size > 1) rows.push({ key, values });
  }
  return rows;
}

export function ConfigDiffPanel({
  rows,
  columns,
}: {
  rows: ConfigDiffRow[];
  columns: string[];
}) {
  if (!rows.length || columns.length < 2) return null;

  return (
    <details className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
      <summary className="cursor-pointer select-none flex items-center gap-2 text-sm font-bold text-white">
        <SlidersHorizontal className="w-4 h-4 text-sky-400" />
        Settings that differ ({rows.length})
        <span className="text-xs font-normal text-slate-400 ml-1">catalog, config.properties, session &amp; JVM</span>
      </summary>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="text-slate-400 border-b border-slate-800">
            <tr>
              <th className="py-2 pr-4">Setting</th>
              {columns.map((col) => (
                <th key={col} className="py-2 pr-4 font-mono">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {rows.map((row) => (
              <tr key={row.key}>
                <td className="py-1.5 pr-4 font-mono text-sky-300 whitespace-nowrap">{row.key}</td>
                {columns.map((col) => (
                  <td key={col} className="py-1.5 pr-4 font-mono text-slate-200 break-all">
                    {row.values[col] ?? <span className="text-slate-600">–</span>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function DatasetPanel({ result }: { result: RawResult }) {
  const dsMap: Record<string, DatasetInfo> =
    result.datasets && Object.keys(result.datasets).length > 0
      ? result.datasets
      : result.dataset
        ? { [result.dataset.layout?.name || result.benchmark?.layout || 'default']: result.dataset }
        : {};
  const entries = Object.entries(dsMap);
  if (!entries.length) return null;

  return (
    <details className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
      <summary className="cursor-pointer select-none flex items-center gap-2 text-sm font-bold text-white">
        <Database className="w-4 h-4 text-sky-400" />
        Datasets &amp; Iceberg Layout ({entries.length})
        <span className="text-xs font-normal text-slate-400 ml-1">shared snapshot read by every configuration</span>
      </summary>
      <div className="mt-3 space-y-4">
        {entries.map(([lname, ds]) => {
          const tables = Object.entries(ds.tables || {});
          return (
            <div key={lname} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5 space-y-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono font-bold text-white">{ds.id || lname}</span>
                {ds.layout?.name && (
                  <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">layout: {ds.layout.name}</span>
                )}
                {ds.layout?.validated ? (
                  <span className="px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 font-semibold">
                    published setup
                  </span>
                ) : (
                  <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">
                    ldbench layout
                  </span>
                )}
              </div>
              {ds.layout?.description && <div className="text-slate-300">{ds.layout.description}</div>}
              {ds.layout?.basis && <div className="text-slate-400">{ds.layout.basis}</div>}
              {ds.generator?.tool && (
                <div className="text-[11px] text-slate-500">
                  Generated by {ds.generator.tool} {ds.generator.version || ''}
                  {ds.loader?.version ? ` · loaded with Trino ${ds.loader.version}` : ''}
                  {ds.built_at ? ` · ${ds.built_at.slice(0, 10)}` : ''}
                </div>
              )}
              {tables.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="text-slate-500 border-b border-slate-800">
                      <tr>
                        <th className="py-1.5 pr-4">Table</th>
                        <th className="py-1.5 pr-4 text-right">Rows</th>
                        <th className="py-1.5 pr-4 text-right">Files</th>
                        <th className="py-1.5 pr-4 text-right">Size</th>
                        <th className="py-1.5">Layout</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {tables.map(([tname, t]) => {
                        const tl = ds.layout?.tables?.[tname];
                        const layoutText = tl
                          ? Object.entries(tl)
                              .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
                              .join(' · ')
                          : '–';
                        return (
                          <tr key={tname}>
                            <td className="py-1.5 pr-4 font-mono text-slate-200">{tname}</td>
                            <td className="py-1.5 pr-4 text-right font-mono text-slate-300">
                              {t.rows != null ? t.rows.toLocaleString() : '–'}
                            </td>
                            <td className="py-1.5 pr-4 text-right font-mono text-slate-300">
                              {t.data_files != null ? t.data_files.toLocaleString() : '–'}
                            </td>
                            <td className="py-1.5 pr-4 text-right font-mono text-slate-300">{fmtBytes(t.data_bytes)}</td>
                            <td className="py-1.5 text-slate-400">{layoutText}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </details>
  );
}
