// A run without plans has unknown plan changes, not zero (src/planChanges.ts).
import assert from 'node:assert/strict';
import test from 'node:test';
import { planChanged, planChanges } from '../src/planChanges.ts';

const ok = (plan_hash) => ({ status: 'ok', plan_hash });

test('a changed plan needs a plan on both sides', () => {
  assert.equal(planChanged(ok('a'), ok('b')), true);
  assert.equal(planChanged(ok('a'), ok('a')), false);
  for (const [a, b] of [[ok('a'), ok(null)], [ok(), ok('b')], [ok(), ok()], [undefined, ok('a')]]) {
    assert.equal(planChanged(a, b), null);
  }
});

test('the count is unknown when no pair has plans', () => {
  assert.equal(planChanges([[ok(), ok()], [ok(null), ok()]]), null);
  assert.equal(planChanges([[ok('a'), ok()]]), null);   // only one of two runs has plans
  assert.equal(planChanges([[ok('a'), ok('b')], [ok(), ok()]]), 1);
  assert.equal(planChanges([[ok('a'), ok('a')], [ok(), ok()]]), 0);
});

test('with plans and nothing to compare it stays 0', () => {
  assert.equal(planChanges([[ok('a'), undefined], [ok('b'), { status: 'failed' }]]), 0);
  assert.equal(planChanges([]), 0);
});
