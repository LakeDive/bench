// Comparing load tests of different engines and levels in which the engine restarted. Run with `npm test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  betweenNote, cacheKnown, catalogCacheLabel, change, datasetStateNote, distinctUsersRow, engineLabel,
  failureIncomparable, failureStats, formatPartial, formatRefusals, highlights, isTrino, notComparable, sortedByCpu,
} from '../src/loadCompare.ts';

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

test('high refusal or failure share marks a level not comparable and formats count + share', () => {
  const highRefusal = { executions: 50, ok: 8, status: { ok: 8, rejected: 42 }, qps: 1.0, wall_ms: { p95: 10 } };
  const f = failureStats(highRefusal);
  assert.equal(f.refused, 42);
  assert.equal(f.failed, 0);
  assert.equal(formatRefusals(highRefusal), '42 refused (84.0%)');
  assert.match(failureIncomparable(highRefusal) || '', /42 of 50 refused \(84\.0%\).*exceeds 5% limit/);
  assert.equal(failureIncomparable(highRefusal, 0.9), null);

  const mixed = { executions: 20, ok: 15, status: { ok: 15, rejected: 3, error: 2 }, qps: 1.0, wall_ms: { p95: 10 } };
  assert.equal(formatRefusals(mixed), '3 refused (15.0%), 2 failed (10.0%)');

  const okLevel = level('u1', { executions: 50, ok: 50, status: { ok: 50 }, qps: 1 });
  const badLevel = level('u1', highRefusal);
  assert.match(notComparable(okLevel, badLevel) || '', /42 of 50 refused/);
  assert.equal(notComparable(okLevel, badLevel, 0.9), null);
  assert.deepEqual(highlights([{ label: 'a', levels: [okLevel] }, { label: 'b', levels: [badLevel] }], 'u1'), []);
});

test('cache label says "not reported" when engine caches cannot be read and "no cache" only when inspected', () => {
  const trinoWithCache = { cluster_profile: { discovered: { caches_detected: { alluxio: ['bean'] } } }, cluster_profile_flat: {} };
  const trinoNoCache = { cluster_profile: { discovered: { caches_detected: {} } }, cluster_profile_flat: {} };
  const duckdbNoProfile = { cluster_profile: null, cluster_profile_flat: {} };

  assert.equal(cacheKnown(trinoWithCache), true);
  assert.equal(cacheKnown(trinoNoCache), true);
  assert.equal(cacheKnown(duckdbNoProfile), false);

  assert.equal(catalogCacheLabel(trinoWithCache, 'file system cache (Alluxio)'), 'file system cache (Alluxio)');
  assert.equal(catalogCacheLabel(trinoNoCache, undefined), 'no cache');
  assert.equal(catalogCacheLabel(duckdbNoProfile, undefined), 'not reported');
});

test('partial totals format coverage and return null when complete', () => {
  assert.equal(formatPartial({ partial_totals: { cpu_ms_total: { covered: 7, total: 10 } } }, 'cpu_ms_total'), '7/10');
  assert.equal(formatPartial({ partial_totals: {} }, 'cpu_ms_total'), null);
  assert.equal(formatPartial(null, 'cpu_ms_total'), null);
});

test('datasetStateNote flags differing Iceberg snapshots and missing old results', () => {
  const ds1 = { default: { id: 'tpch_sf1', tables: { lineitem: { snapshot_id: 101 }, orders: { snapshot_id: 201 } } } };
  const ds2 = { default: { id: 'tpch_sf1', tables: { lineitem: { snapshot_id: 102 }, orders: { snapshot_id: 201 } } } };
  assert.equal(datasetStateNote([{ label: 'a', datasets: ds1 }, { label: 'b', datasets: ds1 }]), null);
  assert.equal(datasetStateNote([{ label: 'a' }, { label: 'b' }]), null);
  assert.match(datasetStateNote([{ label: 'a', datasets: ds1 }, { label: 'b', datasets: ds2 }]) || '', /different table states: lineitem \(a=101, b=102\)/);
  assert.match(datasetStateNote([{ label: 'a', datasets: ds1 }, { label: 'old' }]) || '', /not reported for old/);
});

test('distinctUsersRow maps each run independently and shows "not reported" when absent on one side', () => {
  assert.equal(distinctUsersRow([{ distinct_users: undefined }, { distinct_users: undefined }]), null);
  assert.deepEqual(distinctUsersRow([{ distinct_users: 'one' }, { distinct_users: 'per-user' }]), {
    same: false,
    values: ['single user name', 'one user name per virtual user'],
  });
  assert.deepEqual(distinctUsersRow([{ distinct_users: undefined }, { distinct_users: 'per-user' }]), {
    same: false,
    values: ['not reported', 'one user name per virtual user'],
  });
  assert.deepEqual(distinctUsersRow([{ distinct_users: 'per-user' }, { distinct_users: 'per-user' }]), {
    same: true,
    values: ['one user name per virtual user', 'one user name per virtual user'],
  });
});

test('failureIncomparable and notComparable are disabled when maxFailureShare is null (replays)', () => {
  const highFail = { executions: 20, ok: 5, status: { ok: 5, rejected: 15 }, qps: 1, wall_ms: { p95: 10 } };
  assert.equal(failureIncomparable(highFail, null), null);
  assert.equal(notComparable(level('u1', highFail), level('u1', highFail), null), null);
});
