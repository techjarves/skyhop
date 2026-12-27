import assert from 'node:assert/strict';
import { test } from 'node:test';
import { beside, readSighting } from '../guide-place.ts';

const size = { width: 480, height: 128 };
const area = { x: 0, y: 33, width: 1512, height: 900 };

test('the guide sits centred under System Settings', () => {
  assert.deepEqual(beside({ x: 344, y: 89, width: 740, height: 615 }, size, area), { ...size, x: 474, y: 714 });
});

test('the guide stays on the screen when Settings is low or half off it', () => {
  assert.equal(beside({ x: 344, y: 300, width: 740, height: 615 }, size, area).y, 805);
  assert.equal(beside({ x: -600, y: 89, width: 740, height: 615 }, size, area).x, 0);
});

test("the helper's lines are read, and broken ones skipped", () => {
  assert.deepEqual(readSighting('{"x":1.4,"y":2,"width":3,"height":4,"titled":true}'), {
    bounds: { x: 1, y: 2, width: 3, height: 4 },
    titled: true,
  });
  assert.deepEqual(readSighting('{}'), { bounds: null, titled: false });
  assert.equal(readSighting('{"x":1,'), undefined);
});
