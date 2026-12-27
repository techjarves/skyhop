import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { HistoryStep } from '../shared/ipc.ts';
import { dayOf, ideas, stepNote } from './tasks.ts';

const step = (over: Partial<HistoryStep> = {}): HistoryStep => ({ text: 'Click', state: 'done', ...over });

test('a step says when it was more than just done', () => {
  assert.equal(stepNote(step({ asked: true })), 'You allowed it');
  assert.equal(stepNote(step({ asked: true, state: 'declined' })), 'You didn’t allow it');
});

test('days are named the way people say them', () => {
  const now = new Date(2026, 11, 26, 9);
  const at = (d: number, h = 23) => new Date(2026, 11, d, h).getTime() / 1000;
  assert.equal(dayOf(at(26, 1), now), 'Today');
  assert.equal(dayOf(at(25), now), 'Yesterday');
  assert.equal(dayOf(at(22), now), new Date(2026, 11, 22).toLocaleDateString(undefined, { weekday: 'long' }));
  assert.match(dayOf(at(2), now), /2/);
});

test('ideas come from past tasks and the selected text', () => {
  const past = ['Move Friday’s call to Monday', 'Open Calendar', 'Mute the call'];
  assert.deepEqual(ideas('', past, false), []);
  assert.deepEqual(ideas('ca mo', past, false).map((i) => i.text), ['Move Friday’s call to Monday']); // prettier-ignore
  assert.deepEqual(ideas('open calendar', past, false), []); // already typed in full
  assert.equal(ideas('', past, true).length, 3);
  assert.deepEqual(ideas('exp', past, true), [{ text: 'Explain the selected text', from: 'Selected text' }]);
});
