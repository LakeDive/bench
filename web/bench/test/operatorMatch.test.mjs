// Matching the operators of two query profiles. Run with `npm test`: Node (22.18 or newer) reads the TypeScript itself.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { matchOperators } from '../src/operatorMatch.ts';

// TPC-H q21 on two versions of Trino: what the comparison reads of the two profiles
const Q21 = JSON.parse(readFileSync(new URL('./q21_operators.json', import.meta.url), 'utf8'));

let id = 0;
const op = (kind, name, ms, more = {}) => ({
  id: String(id++), kind, name, rows_out: 1, time: { scheduled_ms: ms, cpu_ms: null }, join: null, keys: null, scan: null, ...more,
});
const cpu = (o) => ({ ...o, time: { scheduled_ms: null, cpu_ms: o.time.scheduled_ms } });
const join = (distribution, keys = ['a', 'b'], type = 'inner') => ({ join: { type, distribution }, keys });
const profile = (operators, engine = 'trino') => ({ engine: { name: engine, version: '1' }, operators });
const find = (match, name, about = '') => match.groups.filter((g) => g.name.startsWith(name) && g.about.includes(about));

test('q21 on Trino 470 and 484: the numbers of the columns differ, every operator has its counterpart', () => {
  const match = matchOperators(Q21['470'], Q21['484']);
  assert.equal(match.time, 'scheduled_ms');
  assert.deepEqual(match.groups.filter((g) => !g.a.length || !g.b.length).map((g) => `${g.name} ${g.about}`), []);
  const [agg] = find(match, 'HashAggregation', 'l_suppkey_8');
  assert.equal(agg.about, 'l_orderkey_6, l_suppkey_8 / l_orderkey_9, l_suppkey_11'); // the full names of both
  assert.deepEqual([agg.a.length, agg.b.length, agg.a[0].rows_out === agg.b[0].rows_out], [1, 1, true]);
  // nothing is lost or counted twice
  for (const [side, version] of [['a', '470'], ['b', '484']]) {
    const ids = match.groups.flatMap((g) => g[side].map((o) => o.id));
    assert.deepEqual(ids.sort(), Q21[version].operators.map((o) => o.id).sort());
  }
});

test('q21: a join that went from broadcast to partitioned is one join that changed', () => {
  const changed = matchOperators(Q21['470'], Q21['484']).groups.filter((g) => g.distribution);
  assert.deepEqual(changed.map((g) => g.name).sort(), ['HashBuilder', 'LookupJoin']);
  for (const g of changed) assert.deepEqual([g.distribution, g.a.length, g.b.length], [['broadcast', 'partitioned'], 1, 1]);
});

test('the largest difference comes first, and an operator of one side only counts as 0 on the other', () => {
  const { groups } = matchOperators(
    profile([op('scan', 'Scan', 10, { scan: { table: 't' } }), op('sort', 'SortOperator', 500)]),
    profile([op('scan', 'Scan', 40, { scan: { table: 't' } }), op('scan', 'Scan', 7, { scan: { table: 'u' } })]),
  );
  assert.deepEqual(groups.map((g) => [g.name, g.about, g.ta, g.tb, g.diff]), [
    ['Sort', '', 500, 0, -500], ['Scan', 't', 10, 40, 30], ['Scan', 'u', 0, 7, 7],
  ]);
});

test('other columns, tables and join types stay apart', () => {
  const { groups } = matchOperators(
    profile([op('join', 'Join', 1, join('broadcast')), op('aggregation', 'Agg', 1, { keys: ['x_1'] })]),
    profile([op('join', 'Join', 2, join('broadcast', ['a', 'b'], 'left')), op('join', 'Join', 3, join('broadcast', ['a', 'c'])),
      op('aggregation', 'Agg', 4, { keys: ['x_y'] })]),
  );
  assert.equal(groups.length, 5);
  assert.ok(groups.every((g) => !g.a.length || !g.b.length));
});

test('one engine: its own names count, and columns that only one plan has', () => {
  const { groups } = matchOperators(
    profile([op('scan', 'TableScan', 1), op('aggregation', 'Agg', 2)]),
    profile([op('scan', 'ScanFilter', 3), op('aggregation', 'Agg', 4, { keys: ['x'] })]),
  );
  assert.deepEqual(groups.map((g) => [g.name, g.ta, g.tb]), [['Agg', 0, 4], ['ScanFilter', 0, 3], ['Agg', 2, 0], ['TableScan', 1, 0]]);
});

test('an engine that does not report operators: no statement about its plan', () => {
  const some = profile([op('scan', 'Scan', 10)]);
  assert.equal(matchOperators(some, profile(null)), null);
  assert.equal(matchOperators(profile(null), some), null);
  assert.equal(matchOperators(some, profile([op('scan', 'Scan', null)])).time, null); // nothing to compare
});

test('a time that one operator does not report is not known, not 0', () => {
  const [g] = matchOperators(profile([op('scan', 'S', 10), op('scan', 'S', null)]), profile([op('scan', 'S', 5)])).groups;
  assert.deepEqual([g.ta, g.tb, g.diff], [null, 5, null]);
});

test('CPU time is compared when one of them has no scheduled time', () => {
  const both = { scheduled_ms: 100, cpu_ms: 30 };
  const match = matchOperators(profile([{ ...op('scan', 'S', 0), time: both }]), profile([cpu(op('scan', 'S', 20))]));
  assert.deepEqual([match.time, match.groups[0].diff], ['cpu_ms', -10]);
});

test('two engines: matched by what an operator does, with what both report', () => {
  const trino = profile([
    op('scan', 'ScanFilterAndProjectOperator', 9, { scan: { table: 'lineitem' } }),
    op('scan', 'TableScanOperator', 5, { scan: { table: 'orders' } }),
    op('join', 'LookupJoinOperator', 8, join('partitioned')),
    op('aggregation', 'HashAggregationOperator', 7, { keys: ['l_orderkey_6'] }),
    op('aggregation', 'HashAggregationOperator', 1, { keys: ['l_suppkey'] }),
  ]);
  const acme = profile([
    op('scan', 'SEQ_SCAN', 3, { scan: { table: 'LINEITEM' } }),
    op('scan', 'SEQ_SCAN', 2, { scan: { table: 'orders' } }),
    op('join', 'HASH_JOIN', 4, { join: { type: 'inner', distribution: null } }), // says nothing about the columns
    op('aggregation', 'HASH_GROUP_BY', 6, { keys: ['l_orderkey'] }),
  ], 'acme');
  const match = matchOperators(trino, acme);
  assert.deepEqual(match.groups.map((g) => [g.name, g.ta, g.tb]), [
    ['ScanFilterAndProject / SEQ_SCAN', 9, 3], ['LookupJoin / HASH_JOIN', 8, 4], ['TableScan / SEQ_SCAN', 5, 2],
    ['HashAggregation / HASH_GROUP_BY', 7, 6], ['HashAggregation', 1, 0],
  ]);
  assert.ok(match.groups.every((g) => g.distribution === null)); // acme does not report it: no change to show
});
