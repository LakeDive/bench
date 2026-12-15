import { Database, SlidersHorizontal } from 'lucide-react';
import { ConfigDiffRow, DatasetInfo, RawResult } from '../types';
import { CORE_METRIC_KEYS, MetricDef, MetricGroup, MetricKey } from '../metrics';
import { fmtBytes } from '../utils';
import { Badge, MonoId, SegmentedControl, Select, tableHeadClass } from '../ui/controls';

const EXTRA_GROUPS: MetricGroup[] = ['Timing', 'Iceberg & Scan', 'Memory & I/O', 'Access Control'];

export function MetricPicker({
  metrics,
  value,
  onChange,
  extraOnly = false,
}: {
  metrics: MetricDef[];
  value: MetricKey;
  onChange: (key: MetricKey) => void;
  extraOnly?: boolean;
}) {
  const core = metrics.filter((m) => CORE_METRIC_KEYS.includes(m.key as (typeof CORE_METRIC_KEYS)[number]));
  const extra = metrics.filter((m) => !CORE_METRIC_KEYS.includes(m.key as (typeof CORE_METRIC_KEYS)[number]));
  const isExtraSelected = extra.some((m) => m.key === value);

  const selectedExtra = extra.find((m) => m.key === value);
  const segments = [
    ...core.map((m) => ({ value: m.key, label: m.label })),
    ...(selectedExtra ? [{ value: selectedExtra.key, label: selectedExtra.label }] : []),
  ];

  if (extraOnly && !extra.length) return null;

  return (
    <div className="flex flex-wrap items-center gap-2 min-w-0">
      <span className="text-xs font-medium text-muted">{extraOnly ? 'Additional metric' : 'Metric'}</span>
      {!extraOnly && segments.length > 0 && (
        <div className="ld-scroll-x max-w-full">
          <SegmentedControl ariaLabel="Metric" value={value} onChange={onChange} options={segments} />
        </div>
      )}
      {extraOnly && selectedExtra && (
        <Badge tone="accent">{selectedExtra.label}</Badge>
      )}
      {extra.length > 0 && (
        <Select
          value={isExtraSelected ? value : ''}
          onChange={(e) => {
            if (e.target.value) onChange(e.target.value);
          }}
          aria-label="More metrics"
          className="min-w-0 max-w-full"
        >
          <option value="">More metrics ({extra.length})</option>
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
        </Select>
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
    <details className="ld-card p-4">
      <summary className="cursor-pointer select-none flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold text-fg">
        <SlidersHorizontal className="w-4 h-4 text-accent-text shrink-0" aria-hidden />
        Settings that differ
        <span className="text-xs font-medium text-muted tabular-nums">{rows.length}</span>
        <span className="text-xs font-normal text-muted">catalog, config.properties, session and JVM</span>
      </summary>
      <div className="mt-3 overflow-x-auto rounded-lg border border-line">
        <table className="w-full text-left text-xs">
          <thead className={tableHeadClass}>
            <tr>
              <th scope="col" className="px-3 h-8 font-medium text-muted text-left">Setting</th>
              {columns.map((col) => (
                <th key={col} scope="col" className="px-3 h-8 font-medium text-muted text-left whitespace-nowrap">
                  <MonoId value={col} className="text-[11px]" />
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((row) => (
              <tr key={row.key} className="hover:bg-raised/40 transition-colors">
                <td className="px-3 py-1.5 font-mono text-[11px] text-fg-2 whitespace-nowrap">{row.key}</td>
                {columns.map((col) => (
                  <td key={col} className="px-3 py-1.5 font-mono text-[11px] text-fg break-all min-w-[8rem]">
                    {row.values[col] ?? <span className="text-faint">–</span>}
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
    <details className="ld-card p-4">
      <summary className="cursor-pointer select-none flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold text-fg">
        <Database className="w-4 h-4 text-accent-text shrink-0" aria-hidden />
        Datasets and Iceberg layout
        <span className="text-xs font-medium text-muted tabular-nums">{entries.length}</span>
        <span className="text-xs font-normal text-muted">Shared snapshot read by every configuration</span>
      </summary>
      <div className="mt-3 space-y-3">
        {entries.map(([lname, ds]) => {
          const tables = Object.entries(ds.tables || {});
          return (
            <div key={lname} className="min-w-0 rounded-lg border border-line bg-surface-2 p-3.5 space-y-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <MonoId value={ds.id || lname} className="font-semibold text-fg break-all" />
                {ds.layout?.name && <Badge>Layout: {ds.layout.name}</Badge>}
                {ds.layout?.validated ? (
                  <Badge tone="good">Published setup</Badge>
                ) : (
                  <Badge tone="warn">ldbench layout</Badge>
                )}
              </div>
              {ds.layout?.description && <div className="text-fg-2 leading-relaxed">{ds.layout.description}</div>}
              {ds.layout?.basis && <div className="text-muted">{ds.layout.basis}</div>}
              {ds.generator?.tool && (
                <div className="text-[11px] text-faint">
                  Generated by {ds.generator.tool} {ds.generator.version || ''}
                  {ds.loader?.version ? ` · loaded with Trino ${ds.loader.version}` : ''}
                  {ds.built_at ? ` · ${ds.built_at.slice(0, 10)}` : ''}
                </div>
              )}
              {tables.length > 0 && (
                <div className="overflow-x-auto rounded-lg border border-line bg-surface">
                  <table className="w-full text-left text-xs">
                    <thead className={tableHeadClass}>
                      <tr>
                        <th scope="col" className="px-3 h-8 font-medium text-muted text-left">Table</th>
                        <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Rows</th>
                        <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Files</th>
                        <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Size</th>
                        <th scope="col" className="px-3 h-8 font-medium text-muted text-left">Layout</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {tables.map(([tname, t]) => {
                        const tl = ds.layout?.tables?.[tname];
                        const layoutText = tl
                          ? Object.entries(tl)
                              .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
                              .join(' · ')
                          : '–';
                        return (
                          <tr key={tname} className="hover:bg-raised/40 transition-colors">
                            <td className="px-3 py-1.5 font-mono text-[11px] text-fg whitespace-nowrap">{tname}</td>
                            <td className="px-3 py-1.5 text-right text-fg-2 whitespace-nowrap">
                              {t.rows != null ? t.rows.toLocaleString() : '–'}
                            </td>
                            <td className="px-3 py-1.5 text-right text-fg-2 whitespace-nowrap">
                              {t.data_files != null ? t.data_files.toLocaleString() : '–'}
                            </td>
                            <td className="px-3 py-1.5 text-right text-fg-2 whitespace-nowrap">{fmtBytes(t.data_bytes)}</td>
                            <td className="px-3 py-1.5 text-muted min-w-[10rem]">{layoutText}</td>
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
