// Comparing load tests of different engines and levels in which the engine restarted. Run with `npm test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { betweenNote, change, engineLabel, highlights, isTrino, notComparable, sortedByCpu } from '../src/loadCompare.ts';

const level = (name, summary) => ({ name, start: 0, end: 1, summary: { level: name, wall_ms: { p95: 100 / summary.qps }, ...summary } });
const trino = { label: 'trino/default', levels: [level('u1', { qps: 1, between_ms: 40, cpu_ms_total: 9 }), level('u2', { qps: 2, between_ms: 41 })] };
const acme = {
  label: 'acme/default', engine: 'acme',
  levels: [level('u1', { qps: 2, between_ms: 0.1 }), level('u2', { qps: 6, between_ms: 0.1, disturbed: 'the engine restarted' })],
};

test('an engine is named, a run without one is Trino', () => {
  assert.deepEqual([undefined, 'trino', 'duckdb', 'datafusion', 'acme'].map(engineLabel), ['Trino', 'Trino', 'DuckDB', 'DataFusion', 'acme']);
  assert.deepEqual([trino, acme].map(isTrino), [true, false]);
});

test('different engines: what a user waits between two queries is said', () => {
  assert.match(betweenNote([trino, acme], 'u1'), /trino\/default 40 ms, acme\/default 0.1 ms/);
  assert.equal(betweenNote([trino, { ...trino, engine: 'trino' }], 'u1'), null);
  assert.equal(betweenNote([trino, acme], 'u9'), null);
});

test('a level with a restart is not compared', () => {
  const at = (e, i) => e.levels[i];
  assert.equal(notComparable(at(trino, 0), at(acme, 0)), null);
  assert.equal(notComparable(at(trino, 1), at(acme, 1)), 'the engine restarted');
  assert.equal(notComparable(at(acme, 1), at(acme, 1)), 'the engine restarted');
  assert.deepEqual(highlights([trino, acme], 'u1').map((h) => h.metric).sort(), ['qps', 'wall_p95_ms']);
  assert.deepEqual(highlights([trino, acme], 'u2'), []);
});

test('SQL groups are ranked by CPU only when every group that worked has it', () => {
  const g = (cpu_ms, errors = 0) => ({ group: 'g', count: 2, errors, cpu_ms });
  assert.deepEqual(
    [[g(1), g(2)], [g(1), g()], [g(1), g(undefined, 2)], [g(), g()], [g(undefined, 2)], [g(0)]].map(sortedByCpu),
    [true, false, true, false, false, true],
  );
});

test('a value that one side does not report has no change', () => {
  assert.deepEqual(change(9, null, 'lower'), { baseline: 9, value: null });
});
