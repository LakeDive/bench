import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { engineLabel, engineOf } from '../loadCompare';
import { enginesOf } from '../releases';
import { Select } from '../ui/controls';

/** Release series of one engine at a time, Trino's when it has any. `choice` is there only with several engines. */
export function useEngineChoice<T extends { engine?: string }>(all: T[]) {
  const [params, setParams] = useSearchParams();
  const engines = useMemo(() => enginesOf(all), [all]);
  const wanted = params.get('engine') || '';
  const engine = engines.includes(wanted) ? wanted : engines[0];
  const series = useMemo(() => all.filter((s) => engineOf(s) === engine), [all, engine]);

  const choose = (value: string) => {
    const next = new URLSearchParams(params);
    ['bench', 'sf', 'layout'].forEach((k) => next.delete(k)); // the other engine may not have them
    next.set('engine', value);
    setParams(next, { replace: true });
  };
  const choice = engines.length > 1 && (
    <Select value={engine} onChange={(e) => choose(e.target.value)} aria-label="Engine" className="sm:ml-auto">
      {engines.map((e) => (
        <option key={e} value={e}>
          {engineLabel(e)}
        </option>
      ))}
    </Select>
  );
  return { series, label: engineLabel(engine), choice };
}
