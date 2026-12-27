// What History and the strip say about past tasks, apart from the pages so it can be tested.
import type { HistoryStep } from '../shared/ipc';

/** What happened at a step, when it was more than just done. */
export function stepNote(step: HistoryStep): string {
  if (step.state === 'declined') return 'You didn’t allow it';
  if (step.state === 'failed') return 'It didn’t work';
  if (step.state === 'stopped') return 'Stopped here';
  return step.asked ? 'You allowed it' : '';
}

/** Today, Yesterday, a weekday within the last week, or a date. */
export function dayOf(seconds: number, now = new Date()): string {
  const at = new Date(seconds * 1000);
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(at)) / 86_400_000);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return at.toLocaleDateString(undefined, { weekday: 'long' });
  return at.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'long',
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  });
}

export interface Idea {
  text: string;
  from: 'Again' | 'Selected text';
}
const WITH_SELECTION = ['Explain the selected text', 'Make the selected text shorter', 'Translate the selected text to English'];
const wordsOf = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];

/** Up to three tasks that go on from what is typed: every typed word starts a word of the task. */
export function ideas(typed: string, past: readonly string[], selection: boolean): Idea[] {
  const words = wordsOf(typed);
  if (!words.length && !selection) return [];
  const fits = (text: string) => {
    const own = wordsOf(text);
    return own.join(' ') !== words.join(' ') && words.every((w) => own.some((o) => o.startsWith(w)));
  };
  const again = words.length ? past.filter((text) => text.length <= 90 && fits(text)) : [];
  const chosen = selection ? WITH_SELECTION.filter(fits) : [];
  return [
    ...chosen.map((text): Idea => ({ text, from: 'Selected text' })),
    ...again.map((text): Idea => ({ text, from: 'Again' })),
  ].slice(0, 3);
}
