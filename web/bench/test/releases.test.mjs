// The release history of several engines. Run with `npm test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { enginesOf, historyHref, ofEngine, reported, versionRange } from '../src/releases.ts';

test('Trino comes first, and series without an engine are Trino\'s', () => {
  assert.deepEqual(enginesOf([{ engine: 'duckdb' }, { engine: 'acme' }, {}, { engine: 'trino' }, { engine: 'duckdb' }]), ['trino', 'acme', 'duckdb']);
  assert.deepEqual(enginesOf([{ engine: 'duckdb' }]), ['duckdb']);
  assert.deepEqual(enginesOf([]), []);
});

test('the page has the series of one engine', () => {
  const [old, duck, duck2, acme] = [{}, { engine: 'duckdb', n: 1 }, { engine: 'duckdb', n: 2 }, { engine: 'acme' }];
  const all = [duck, old, acme, duck2];
  assert.deepEqual(ofEngine(all, 'duckdb'), { engines: ['trino', 'acme', 'duckdb'], engine: 'duckdb', series: [duck, duck2] });
  for (const wanted of ['', 'datafusion', 'nonsense', 'toString']) assert.deepEqual([ofEngine(all, wanted).engine, ofEngine(all, wanted).series], ['trino', [old]]);
  assert.equal(ofEngine([acme], 'trino').engine, 'acme');
});

test('without series the engine is the wanted one only when ldbench knows it', () => {
  assert.deepEqual(['duckdb', 'nonsense', 'toString', ''].map((w) => ofEngine([], w).engine), ['duckdb', undefined, undefined, undefined]);
});

test('a link to the history names an engine other than Trino', () => {
  assert.equal(historyHref('tpch', 'q01', 'duckdb'), '/queries/tpch/q01?engine=duckdb');
  assert.deepEqual([undefined, 'trino'].map((e) => historyHref('tpch', 'q 1', e)), ['/queries/tpch/q%201', '/queries/tpch/q%201']);
});

test('versions are sorted as versions', () => {
  assert.deepEqual(versionRange([1000, 484, 99]), [99, 1000]);
  assert.deepEqual(versionRange(['1.10.0', '2.0.1', '1.9.2']), ['1.9.2', '2.0.1']);
  assert.deepEqual(versionRange(['1.9.2', '1.10.0']), ['1.9.2', '1.10.0']);
  assert.equal(versionRange([]), null);
});

test('a metric that no release has is not offered, a measured 0 is', () => {
  const metrics = [{ key: 'wall_ms' }, { key: 'cpu_ms' }, { key: 'input_bytes' }];
  const keys = (points) => reported(metrics, [{ points }]).map((m) => m.key);
  assert.deepEqual(keys([{ wall_ms: 1, cpu_ms: null }, { wall_ms: 2, input_bytes: 0 }]), ['wall_ms', 'input_bytes']);
  assert.equal(reported(metrics, []).length, 3);
});
