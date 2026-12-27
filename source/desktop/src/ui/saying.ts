import type { EngineEvent } from '../shared/ipc';

// What the user is saying, shown while they say it. A sentence that starts a task goes on as that task; one that
// Skyhop took for other talk stays a moment, so it is clear what was heard, and then leaves.

export type Saying = 'live' | 'left' | '';

const LIVE_MS = 75_000; // longer than one piece of speech can be, LONGEST in engine.py and a pause: for one that never ends, as when the microphone is unplugged
const LEFT_MS = 4000;

/** Calls `show` with the words; empty once they should go. */
export function saying(show: (words: string, state: Saying) => void): (event?: EngineEvent) => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  return (event) => {
    clearTimeout(timer);
    const words = String(event?.text ?? '');
    const over = Boolean(event?.over);
    show(words, !words ? '' : over ? 'left' : 'live');
    if (words) timer = setTimeout(() => show('', ''), over ? LEFT_MS : LIVE_MS);
  };
}
