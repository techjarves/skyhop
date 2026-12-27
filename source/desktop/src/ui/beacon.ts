// The badge that floats over everything. It glows with the voice it hears, and its ball hops while
// Skyhop works. A tap unrolls the strip it is the end of (bar.ts) and shows the button that puts both away; dragging moves both, and the main process remembers where to.
import './beacon.css';
import type { EngineEvent } from '../shared/ipc';
import { named, picture, type Microphone } from './mic';

const api = window.skyhop;
const label = document.querySelector<HTMLElement>('.label')!;
const beacon = document.querySelector<HTMLButtonElement>('.badge')!;
const close = document.querySelector<HTMLButtonElement>('.close')!;
const ball = document.querySelector<SVGElement>('.ball')!;
const still = matchMedia('(prefers-reduced-motion: reduce)');
let listening = false;
let working = false;
let through: Microphone | null = null; // the microphone in use

/** Move the ball along its arc, ending where it rests. */
function hop(path: string[], duration: number): void {
  if (still.matches) return;
  ball.animate(
    path.map((offsetDistance) => ({ offsetDistance })),
    { duration, easing: 'cubic-bezier(0.45, 0, 0.35, 1)' },
  );
}

function show(): void {
  if (!working && beacon.dataset.state === 'working') hop([getComputedStyle(ball).offsetDistance, '100%'], 320); // land from wherever it is
  beacon.dataset.state = working ? 'working' : listening ? 'listening' : 'muted';
  beacon.title = working ? 'Skyhop is working' : listening ? 'Skyhop is listening' : 'Skyhop: the microphone is off';
  picture(label.querySelector<HTMLElement>('.through')!, through);
  label.title = through ? `Listening through ${named(through)}` : '';
  if (!listening) beacon.style.setProperty('--level', '0');
}

/** Pop up with a hop, or hop back and shrink away. */
function move(way: 'in' | 'out'): void {
  delete document.body.dataset.motion;
  void beacon.offsetWidth; // starts the animation afresh
  document.body.dataset.motion = way;
}

const handlers: Record<string, (event: EngineEvent) => void> = {
  recording: (event) => {
    listening = Boolean(event.on);
    show();
  },
  microphone: (event) => {
    through = event as unknown as Microphone;
    show();
  },
  label: (event) => (label.hidden = !event.on),
  arrive: (event) => {
    if (event.fresh || document.body.dataset.motion === 'out') move('in');
    else if (document.body.dataset.motion === 'pose') delete document.body.dataset.motion;
  },
  pose: () => (document.body.dataset.motion = 'pose'), // for its picture, without the close button
  leave: (event) => {
    document.body.style.setProperty('--wait', `${Number(event.wait) || 0}ms`);
    move('out');
  },
  bar: (event) => {
    const was = beacon.dataset.bar ?? 'closed';
    const now = event.open ? 'open' : event.busy ? 'busy' : 'closed';
    beacon.dataset.bar = now;
    close.hidden = !event.open;
    if (was === 'closed' && now === 'open' && !event.flown) hop(['0%', '100%'], 420); // out of the Dock it has hopped enough
    if (was === 'open' && now === 'closed') hop(['100%', '0%', '100%'], 420);
  },
  working: (event) => {
    working = Boolean(event.on);
    show();
  },
  level: (event) => {
    if (listening) beacon.style.setProperty('--level', String(Math.min(Number(event.value) || 0, 0.2)));
  },
};

api.onEvent((event) => handlers[event.type]?.(event));

const SLOP = 4; // a click may wobble this far before it counts as a drag
let from: { x: number; y: number } | null = null;
let held = false;

function letGo(): void {
  if (held) api.ui('beacon:drop');
  held = false;
  from = null;
  beacon.removeAttribute('data-held');
}

beacon.addEventListener('pointerdown', (event) => {
  if (event.button !== 0) return;
  from = { x: event.screenX, y: event.screenY };
  beacon.setPointerCapture(event.pointerId);
  api.ui('beacon:press');
});
beacon.addEventListener('pointermove', (event) => {
  if (!from || held || Math.hypot(event.screenX - from.x, event.screenY - from.y) < SLOP) return;
  held = true;
  beacon.setAttribute('data-held', '');
  api.ui('beacon:grab');
});
beacon.addEventListener('pointerup', () => {
  if (from && !held) api.ui('bar:toggle');
  letGo();
});
beacon.addEventListener('lostpointercapture', letGo);
beacon.addEventListener('click', (event) => {
  if (event.detail === 0) api.ui('bar:toggle'); // pressed without a pointer, such as by a screen reader
});
close.addEventListener('click', () => api.ui('beacon:hide'));
document.querySelector('.stop')!.addEventListener('click', () => api.command('voice.stop', { cancel: true }));
void api.request('hello').then((reply) => {
  const hello = reply as { listening?: boolean; microphone?: Microphone };
  through = hello.microphone ?? through;
  handlers.recording({ type: 'recording', on: hello.listening });
});
