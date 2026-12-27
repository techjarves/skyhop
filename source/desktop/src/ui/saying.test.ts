import assert from 'node:assert/strict';
import { test } from 'node:test';
import { saying } from './saying.ts';

test('words show as they are said, and leave by themselves', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const seen: string[] = [];
  const hear = saying((words, state) => seen.push(`${state}:${words}`));
  hear({ type: 'hearing', text: 'open', over: false });
  t.mock.timers.tick(20_000); // a slow computer takes its time
  hear({ type: 'hearing', text: 'open YouTube', over: false }); // counts from the newest words
  t.mock.timers.tick(20_000);
  assert.deepEqual(seen, ['live:open', 'live:open YouTube']);
  hear({ type: 'hearing', text: 'open YouTube', over: true });
  t.mock.timers.tick(4000);
  assert.deepEqual(seen.slice(2), ['left:open YouTube', ':']);
  hear({ type: 'hearing', text: 'next', over: false });
  hear();
  t.mock.timers.tick(60_000);
  assert.deepEqual(seen.slice(4), ['live:next', ':']);
});
