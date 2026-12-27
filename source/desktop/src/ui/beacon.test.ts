import assert from 'node:assert/strict';
import { test } from 'node:test';
import { boxAround, centreOf, growsUp, homeOf, outline, overhang, readSaved, rounded, STRIP, stripFrom } from '../beacon-place.ts';

const area = { x: 0, y: 33, width: 1512, height: 900 };

test('the badge starts at the top right', () => {
  assert.deepEqual(boxAround(homeOf(area), false, area), { x: 1428, y: 45, width: 72, height: 72 });
});

test('the badge stays where it is when its label appears', () => {
  const at = { x: 700, y: 400 };
  assert.deepEqual(centreOf(boxAround(at, false, area)), at);
  assert.deepEqual(centreOf(boxAround(at, true, area)), at);
});

test('the badge cannot be lost off the screen', () => {
  assert.deepEqual(boxAround({ x: 9000, y: -50 }, false, area), { x: 1440, y: 33, width: 72, height: 72 });
  const low = boxAround({ x: -10, y: 9000 }, true, area);
  assert.equal(low.x, 0);
  assert.equal(low.y + low.height, 933);
});

test('the outline stays inside the window it is for', () => {
  for (const [labelled, width, height] of [
    [false, 72, 72],
    [true, 156, 112],
  ] as const) {
    for (const row of [...outline(labelled, true), ...outline(labelled, false)]) {
      assert.ok(row.x >= 0 && row.x + row.width <= width && row.y >= 0 && row.y + row.height <= height);
      assert.ok(Object.values(row).every(Number.isInteger));
    }
  }
});

test('a rounded box covers its middle and leaves out its corners', () => {
  const rows = rounded({ x: 14, y: 14, width: 692, height: 62 }, 18);
  const covers = (x: number, y: number) => rows.some((r) => x >= r.x && x < r.x + r.width && y >= r.y && y < r.y + r.height);
  assert.ok(covers(360, 14) && covers(360, 45) && covers(360, 75) && covers(14, 45) && covers(705, 45));
  assert.ok(!covers(14, 14) && !covers(705, 75) && !covers(360, 76) && !covers(13, 45));
});

test('the strip starts exactly at the badge, and stays on the screen wherever the badge is', () => {
  for (const wanted of [homeOf(area), { x: 0, y: 0 }, { x: 0, y: 9000 }, { x: 9000, y: 9000 }, { x: 760, y: 480 }]) {
    const shut = centreOf(boxAround(wanted, false, area));
    const at = { ...shut, x: shut.x - overhang(shut.x, area) };
    const up = growsUp(at, area);
    for (const height of [44, STRIP.tallest]) {
      const box = stripFrom(at, up, height);
      const card = {
        left: box.x + 14,
        right: box.x + 14 + STRIP.width,
        top: box.y + STRIP.above,
        bottom: box.y + box.height - STRIP.below,
      };
      assert.equal(card.left, at.x - 22);
      assert.equal(up ? card.bottom : card.top, up ? at.y + 22 : at.y - 22);
      assert.ok(card.left >= area.x && card.right <= area.x + area.width && card.top >= area.y && card.bottom <= area.y + area.height);
    }
  }
});

test('the badge moves over only where the strip would not fit', () => {
  assert.equal(overhang(700, area), 0);
  assert.equal(overhang(homeOf(area).x, area), 242);
});

test('the open strip is too small to be listed as a window', () => {
  assert.ok(stripFrom({ x: 700, y: 400 }, false, 44).height < 60);
});

test('a damaged saved place is ignored', () => {
  assert.deepEqual(readSaved('{"x":3,"y":4}'), { at: { x: 3, y: 4 }, hidden: false });
  assert.deepEqual(readSaved('{"x":"3","hidden":true}'), { at: null, hidden: true });
  assert.deepEqual(readSaved(''), { at: null, hidden: false });
});
