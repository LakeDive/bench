import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { engineLabel } from '../loadCompare';
import { ofEngine } from '../releases';
import { Select } from '../ui/controls';

/** Release series of one engine at a time, Trino's when it has any. `choice` is there only with several engines. */
export function useEngineChoice<T extends { engine?: string }>(all: T[]) {
  const [params, setParams] = useSearchParams();
  const wanted = params.get('engine') || '';
  const { engines, engine, series } = useMemo(() => ofEngine(all, wanted), [all, wanted]);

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
  return { series, engine, label: engineLabel(engine), choice };
}
