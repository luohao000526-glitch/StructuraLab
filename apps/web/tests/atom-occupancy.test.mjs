import test from 'node:test';
import assert from 'node:assert/strict';
import { atomOccupancy } from '../app/atom-occupancy.ts';

test('source occupancy distinguishes zeros, missing values and raw outliers', () => {
  assert.equal(atomOccupancy(0.57), '占有率 0.57');
  assert.equal(atomOccupancy(0.43), '占有率 0.43');
  assert.equal(atomOccupancy(0), '占有率 0');
  assert.equal(atomOccupancy(1), '占有率 1');
  for (const missing of [undefined, null, NaN, Infinity]) {
    assert.equal(atomOccupancy(missing), '占有率未记录');
  }
  assert.equal(atomOccupancy(1.25), '占有率 1.25（超出 0–1）');
  assert.equal(atomOccupancy(-0.1), '占有率 -0.1（超出 0–1）');
});
