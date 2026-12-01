import { useEffect, useState } from 'react';

export function fmtTime(ms?: number | null): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '–';
  if (ms >= 60_000) return `${(ms / 60_000).toFixed(1)} min`;
  if (ms >= 1_000) return `${(ms / 1_000).toFixed(ms >= 10_000 ? 1 : 2)} s`;
  return `${ms.toFixed(ms < 10 ? 1 : 0)} ms`;
}

export function fmtBytes(b?: number | null): string {
  if (b === null || b === undefined || Number.isNaN(b)) return '–';
  for (const [unit, scale] of [['TB', 1e12], ['GB', 1e9], ['MB', 1e6], ['KB', 1e3]] as const) {
    if (b >= scale) return `${(b / scale).toFixed(1)} ${unit}`;
  }
  return `${Math.round(b)} B`;
}

export function fmtDelta(ratio?: number | null): { text: string; tone: 'good' | 'bad' | 'neutral' } {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) {
    return { text: '–', tone: 'neutral' };
  }
  const pct = (ratio - 1) * 100;
  const text = `${pct > 0 ? '+' : ''}${pct.toFixed(1)}%`;
  if (Math.abs(pct) < 2) return { text, tone: 'neutral' };
  return { text, tone: ratio < 1 ? 'good' : 'bad' };
}

export function ratio(a?: number | null, b?: number | null): number | null {
  if (!a || !b || a <= 0) return null;
  return b / a;
}

const jsonCache = new Map<string, unknown>();

export function useJson<T>(url: string | null, fallback: T): { data: T; loading: boolean; error: string | null } {
  const [data, setData] = useState<T>(() => (url && jsonCache.has(url) ? (jsonCache.get(url) as T) : fallback));
  const [loading, setLoading] = useState<boolean>(() => Boolean(url && !jsonCache.has(url)));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!url) {
      setData(fallback);
      setLoading(false);
      setError(null);
      return;
    }
    if (jsonCache.has(url)) {
      setData(jsonCache.get(url) as T);
      setLoading(false);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((parsed) => {
        jsonCache.set(url, parsed);
        if (!cancelled) {
          setData(parsed as T);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [url]);

  return { data, loading, error };
}
