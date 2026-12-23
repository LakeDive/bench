// Matching the operators of two query profiles. Run with `npm test`: Node (22.18 or newer) reads the TypeScript itself.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { matchOperators, withoutBuilds } from '../src/operatorMatch.ts';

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
  const same = () => profile([op('scan', 'S', 10), op('scan', 'S', null)]);
  assert.equal(matchOperators(same(), same()).groups[0].changed, true); // not known, so it is shown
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

const row = (g) => [g.name, g.ta, g.tb];

test('two engines: operators of the kind "other" are never a pair', () => {
  const a = () => [op('other', 'DynamicFilterSourceOperator', 500), op('other', 'AssignUniqueIdOperator', 30)];
  const b = () => [op('other', 'CTE_SCAN', 20)];
  assert.deepEqual(matchOperators(profile(a()), profile(b(), 'acme')).groups.map(row),
    [['DynamicFilterSource', 500, 0], ['AssignUniqueId', 30, 0], ['CTE_SCAN', 0, 20]]);
  assert.deepEqual(matchOperators(profile(a()), profile([op('other', 'AssignUniqueIdOperator', 7)], 'acme')).groups.length, 3);
  assert.equal(matchOperators(profile(a()), profile(a())).groups.length, 2); // one engine: the same name is the same operator
});

test('two engines: building the hash table belongs to the join when one of them does not report it', () => {
  const trino = profile([op('join', 'LookupJoinOperator', 24, join('partitioned')), op('join_build', 'HashBuilderOperator', 155, join('partitioned'))]);
  const acme = profile([op('join', 'HASH_JOIN', 200, join('partitioned'))], 'acme');
  assert.deepEqual(matchOperators(trino, acme).groups.map((g) => [...row(g), g.diff]), [['LookupJoin / HashBuilder / HASH_JOIN', 179, 200, 21]]);
  const [g] = matchOperators(acme, trino).groups;
  assert.deepEqual([g.diff, g.distribution, g.cancels], [-21, null, false]); // one join on both sides, not two against one
  assert.deepEqual(withoutBuilds(g.b).map((o) => o.name), ['LookupJoinOperator']); // whose rows are shown
  assert.equal(withoutBuilds([trino.operators[1]]).length, 1);
  assert.equal(matchOperators(profile([op('scan', 'S', 5)]), profile([op('scan', 'T', 5)], 'acme')).groups[0].changed, false);
  const both = profile([op('join', 'PROBE', 30, join('partitioned')), op('join_build', 'BUILD', 100, join('partitioned'))], 'acme');
  assert.deepEqual(matchOperators(trino, both).groups.map(row), [['HashBuilder / BUILD', 155, 100], ['LookupJoin / PROBE', 24, 30]]);
});

test('one engine: the only scans of a table without a counterpart are a pair, with both names', () => {
  const scan = (name, ms, table = 't') => op('scan', name, ms, { scan: { table } });
  const pairs = (a, b) => matchOperators(profile(a), profile(b)).groups.map(row);
  assert.deepEqual(pairs([scan('ScanFilterAndProject', 9)], [scan('TableScan', 4)]), [['ScanFilterAndProject / TableScan', 9, 4]]);
  // a scan that has its counterpart stays with it
  assert.deepEqual(pairs([scan('X', 1), scan('Y', 9)], [scan('X', 2), scan('Z', 4)]), [['Y / Z', 9, 4], ['X', 1, 2]]);
  // two candidates, another table, another kind: no guess
  assert.equal(pairs([scan('X', 1), scan('Y', 9)], [scan('Z', 4)]).length, 3);
  assert.equal(pairs([scan('Z', 4)], [scan('X', 1), scan('Y', 9)]).length, 3);
  assert.equal(pairs([scan('X', 1)], [scan('Z', 4, 'u')]).length, 2);
  assert.equal(pairs([op('sort', 'X', 1)], [op('sort', 'Z', 4)]).length, 2);
  // the same time with another operator is a change
  assert.equal(matchOperators(profile([scan('X', 5)]), profile([scan('Z', 5)])).groups[0].changed, true);
});

test('changes that cancel inside a group are not hidden', () => {
  const group = (a, b) => {
    const make = (ops) => profile(ops.map(([ms, d]) => op('join', 'J', ms, join(d))));
    const { groups } = matchOperators(make(a), make(b));
    assert.equal(groups.length, 1);
    const { diff, distribution, changed, cancels } = groups[0];
    return { diff, distribution, changed, cancels };
  };
  const [B, P] = ['broadcast', 'partitioned'];
  assert.deepEqual(group([[10, B], [90, B]], [[90, B], [10, B]]), { diff: 0, distribution: null, changed: false, cancels: false });
  assert.deepEqual(group([[10, B], [90, B]], [[50, B], [50, B]]), { diff: 0, distribution: null, changed: true, cancels: true });
  assert.deepEqual(group([[10, B], [90, B]], [[60, B], [70, B]]).cancels, true); // 30 of 70
  assert.deepEqual(group([[10, B], [90, B]], [[20, B], [95, B]]).cancels, false);
  assert.deepEqual(group([[10, B], [90, B]], [[65, B], [75, B]]).cancels, false); // 40 of 70
  assert.deepEqual(group([[10, B], [90, B]], [[95, B], [20, B]]).cancels, false); // the order means nothing
  assert.deepEqual(group([[10, B], [90, B]], [[40, B], [40, B], [30, B]]).cancels, false); // the numbers of them say it
  assert.deepEqual(group([[5, B], [5, null]], [[5, B], [5, B]]).distribution, null); // not known for all
  assert.deepEqual(group([[10, B], [90, P]], [[10, P], [90, B]]), { diff: 0, distribution: null, changed: true, cancels: true });
  assert.deepEqual(group([[5, B], [5, B], [5, P]], [[5, B], [5, P], [5, P]]).distribution, ['2 broadcast + 1 partitioned', '1 broadcast + 2 partitioned']);
  assert.deepEqual(group([[5, B]], [[5, P]]), { diff: 0, distribution: [B, P], changed: true, cancels: false });
  assert.deepEqual(group([[5, B]], [[5, null]]), { diff: 0, distribution: null, changed: false, cancels: false }); // not known: no change
});
