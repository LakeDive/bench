import { engineOf, hasLabel, isTrino } from './loadCompare.ts';

/** The engines that have series, Trino first. */
export const enginesOf = (series: { engine?: string }[]) =>
  [...new Set(series.map(engineOf))].sort((a, b) => Number(b === 'trino') - Number(a === 'trino') || a.localeCompare(b));

/** The series of one engine at a time: of the wanted one, or of the first when that has none. Without any series, also while
 *  they load, the engine is the wanted one if ldbench knows it, else undefined. */
export function ofEngine<T extends { engine?: string }>(all: T[], wanted: string) {
  const engines = enginesOf(all);
  const engine = engines.includes(wanted) ? wanted : engines[0] ?? (hasLabel(wanted) ? wanted : undefined);
  return { engines, engine, series: all.filter((s) => engineOf(s) === engine) };
}

/** The page with the release history of a query, for the engine of the result that links to it. */
export const historyHref = (benchmark: string, query: string, engine?: string) =>
  `/queries/${encodeURIComponent(benchmark)}/${encodeURIComponent(query)}` +
  (isTrino({ engine }) ? '' : `?engine=${encodeURIComponent(engine!)}`);

/** The metrics that a series has numbers for: DuckDB, for example, does not report CPU time. All when there is no series. */
export const reported = <K extends string, M extends { key: K }>(metrics: M[], series: { points: Partial<Record<K, unknown>>[] }[]) =>
  metrics.filter((m) => !series.length || series.some((s) => s.points.some((p) => p[m.key] != null)));

/** The oldest and the newest version: Trino's numbers, or texts such as 2.0.1, where 1.10.0 is newer than 1.9.0. */
export function versionRange<V extends number | string>(versions: V[]): [V, V] | null {
  const sorted = [...versions].sort((a, b) => String(a).localeCompare(String(b), 'en', { numeric: true }));
  return sorted.length ? [sorted[0], sorted[sorted.length - 1]] : null;
}
