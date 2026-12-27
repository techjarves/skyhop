import './base.css';
import './bar.css';
import type { BarMode, EngineEvent, Settings } from '../shared/ipc';
import { named, picture, type Microphone } from './mic';
import { saying } from './saying';
import { ideas, type Idea } from './tasks';

// The strip that unrolls from the badge. Type a task and press Enter, or say it once voice is turned on. The same strip
// then shows what Skyhop is doing; its questions and answers open under it. The badge itself is another window (beacon.ts),
// lying over the empty end of this one.

const api = window.skyhop;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;

const root = $('.bar');
const card = $('.card');
const sheet = $('.sheet'); // everything on the card, at its full height whatever the card is doing
const heard = $<HTMLInputElement>('.heard');
const context = $('.context');
const status = $('.status');
const problem = $('.answer__problem');
const send = $('.send');
const gear = $('.icon-btn');
const mic = $('.mic');
const confirmBox = $('.confirm');
const confirmText = $('.confirm__text');
const answer = $('.answer');
const answerText = $('.answer__text');

const ideaList = $('.ideas');
const stepList = $('.steps');
const LATEST = 3; // steps shown while working; the strip stays small over the user's screen

let phrase = 'Hey Sky'; // what calls Skyhop

const HINTS = {
  listening: 'Say a task, or type here',
  follow: 'Say what’s next, or type here',
  muted: 'What should Skyhop do?',
};

let mode: BarMode = 'idle';
let listening = false;
let through: Microphone | null = null; // the microphone in use
let wake = false; // only what starts with those words is a task
let following: number | undefined; // for a moment after an answer it can be left out
let past: string[] = []; // earlier tasks, newest first
let offered: Idea[] = [];
let picked = -1; // the idea the arrow keys are on
let kept = false; // the task just done is in History
let roomy = true; // not where the AI would see the strip on its pictures of the screen
let still = false; // the user, or the desktop, wants no motion

function hint(): void {
  const says = !listening ? 'muted' : following !== undefined ? 'follow' : wake ? 'wake' : 'listening';
  heard.placeholder = says === 'wake' ? `Say “${phrase}, …” or type here` : HINTS[says];
}

function follow(seconds: number): void {
  window.clearTimeout(following);
  following = seconds ? window.setTimeout(() => follow(0), seconds * 1000) : undefined;
  hint();
}

function setListening(on: boolean, needsWake = wake): void {
  listening = on;
  wake = needsWake;
  root.dataset.listening = String(on);
  mic.setAttribute('aria-pressed', String(on));
  if (!on) hear();
  mic.title = !on ? 'Turn the microphone on' : through ? `Listening through ${named(through)}. Click to turn it off.` : 'Turn the microphone off';
  mic.setAttribute('aria-label', mic.title);
  picture($('.through'), on ? through : null);
  if (!on) mic.style.setProperty('--level', '0');
  hint();
}

function startWorking(): void {
  clearRun();
  context.hidden = true;
  say('Looking at the screen');
  setMode('working');
}

const SAID_LINE = 40; // one line of them, as tall as the field

/** The words being said lie over the empty field. Whatever is typed goes first. */
const hear = saying((words, state) => {
  const said = $('.said');
  const shown = words && !heard.value && (mode === 'idle' || mode === 'done') ? words : '';
  said.hidden = !shown;
  said.textContent = shown;
  said.dataset.state = state;
  heard.toggleAttribute('data-said', Boolean(shown));
  root.toggleAttribute('data-long', said.scrollHeight > SAID_LINE); // the strip grows with the words, up to a point
  said.scrollTop = said.scrollHeight; // after that the newest stay in view
  said.toggleAttribute('data-cut', said.scrollTop > 0);
});

let entered: number | undefined;

/** Unroll from the badge, or roll back into it. */
function move(way: 'in' | 'out'): void {
  settle();
  void root.offsetWidth; // starts the animation afresh
  root.dataset.motion = way;
  if (way === 'in') entered = window.setTimeout(settle, 400); // or whatever appears later would come in from the badge too
}

function settle(): void {
  clearTimeout(entered);
  delete root.dataset.motion;
}

/** Gear while there is nothing to send, arrow once there is. */
function typed(): void {
  if (heard.value) hear(); // also when a suggestion is taken
  const ready = Boolean(heard.value.trim());
  send.hidden = !ready || mode === 'working' || mode === 'confirm';
  gear.hidden = ready || mode === 'working' || mode === 'confirm';
  offer();
}

// -- suggestions ---------------------------------------------------------------

/** Earlier tasks that go on from what is typed, and what can be done with the selected text. */
function offer(): void {
  const next = mode === 'idle' ? ideas(heard.value, past, !context.hidden) : [];
  if (next.map((i) => i.text).join('\n') !== offered.map((i) => i.text).join('\n')) {
    offered = next;
    ideaList.replaceChildren(
      ...next.map((idea, i) => {
        const row = document.createElement('div');
        row.className = 'idea';
        row.id = `idea-${i}`;
        row.setAttribute('role', 'option');
        row.append(
          Object.assign(document.createElement('span'), { textContent: idea.text, title: idea.text }),
          Object.assign(document.createElement('small'), { textContent: idea.from === 'Again' ? idea.from : '' }),
        );
        row.addEventListener('mousedown', (event) => event.preventDefault()); // the field keeps the keyboard
        row.addEventListener('click', () => run(idea.text));
        return row;
      }),
    );
  }
  ideaList.hidden = !offered.length;
  heard.setAttribute('aria-expanded', String(offered.length > 0));
  pick(-1);
}

function pick(index: number): void {
  picked = index;
  for (const [i, row] of [...ideaList.children].entries()) row.setAttribute('aria-selected', String(i === index));
  if (index < 0) heard.removeAttribute('aria-activedescendant');
  else heard.setAttribute('aria-activedescendant', `idea-${index}`);
}

async function recall(): Promise<void> {
  const got = (await api.request('history.list', { titles: true })) as { titles: string[] };
  past = got.titles;
}

// -- steps ---------------------------------------------------------------------

/** The newest finished steps. The one under way is on the strip's own line. */
function stepped(event: EngineEvent): void {
  const { text, state } = event as unknown as { text: string; state: string };
  if (state === 'now' || state === 'asking') return;
  const line = document.createElement('li');
  line.dataset.state = state;
  line.append(Object.assign(document.createElement('span'), { textContent: text, title: text }));
  stepList.append(line);
  while (stepList.childElementCount > LATEST) stepList.firstElementChild!.remove();
  stepList.hidden = mode !== 'working' || !roomy;
}

function setMode(next: BarMode): void {
  mode = next;
  if (next !== 'working') root.removeAttribute('data-sent');
  root.dataset.mode = next;
  confirmBox.hidden = next !== 'confirm';
  stepList.hidden = next !== 'working' || !roomy || !stepList.childElementCount;
  answer.hidden = next !== 'done' || !(answerText.textContent || problem.textContent);
  const asking = next === 'idle' || next === 'done';
  if (!asking) hear();
  $('.ask').hidden = !asking;
  $('.doing').hidden = asking; // every task sends the AI pictures of the screen, from its start to its end
  $('.stop').hidden = next !== 'working';
  if (next === 'confirm') say(root.hasAttribute('data-up') ? 'Waiting for you' : 'Allow this?'); // there the question is above this line
  typed();
  fit();
  if (next === 'idle' || next === 'done') heard.focus();
  if (next === 'confirm') $<HTMLButtonElement>('[data-action="allow"]').focus();
}

const BORDERS = 2;
let height = 0; // the card's own, once it stops moving
let gliding: { animation: Animation; room: number } | undefined;

/** Glide to the height of what is on the card now. */
function fit(): void {
  const to = sheet.offsetHeight + BORDERS;
  if (to !== height) {
    const from = card.offsetHeight;
    gliding?.animation.cancel();
    gliding = undefined;
    height = to;
    if (!still && !document.hidden && root.dataset.motion !== 'out') {
      const animation = card.animate([{ height: `${from}px` }, { height: `${to}px` }], {
        duration: 260,
        easing: 'cubic-bezier(0.3, 0.8, 0.3, 1)',
      });
      gliding = { animation, room: Math.max(from, to) };
      animation.onfinish = () => {
        gliding = undefined;
        if (root.dataset.motion !== 'out') sendLayout();
      };
    }
  }
  sendLayout();
}

/** The window is as tall as the card: before the card grows, and only once it has shrunk. */
function sendLayout(): void {
  api.layout(mode, gliding?.room ?? height);
}

/** One line at a time; each new one slides in over the last. */
function say(text: string, typed = false): void {
  if (!text || status.textContent === text) return;
  const line = document.createElement('span');
  line.textContent = line.title = text;
  line.toggleAttribute('data-typed', typed); // the user's own words, which stay where they were typed
  status.replaceChildren(line);
}

function clearRun(): void {
  answerText.textContent = problem.textContent = '';
  problem.hidden = true;
  stepList.replaceChildren();
  kept = false;
}

function decide(ok: boolean): void {
  api.command('task.confirm', { ok });
  setMode('working');
}

function enter(event: EngineEvent): void {
  if (event.fresh) move('in');
  else if (root.dataset.motion === 'out') settle();
}

const handlers: Record<string, (event: EngineEvent) => void> = {
  summon: (event) => {
    if (mode === 'working' || mode === 'confirm') return;
    void recall();
    const label = String(event.label ?? '');
    heard.title = label; // the window the task is about
    context.textContent = label.match(/Selection: .*/)?.[0].replace('Selection:', 'With the selected text,') ?? '';
    context.hidden = !context.textContent;
    if (mode === 'done') clearRun();
    setMode('idle');
    enter(event);
  },
  enter,
  leave: () => move('out'),
  way: (event) => {
    root.toggleAttribute('data-up', Boolean(event.up));
    root.toggleAttribute('data-still', (still = Boolean(event.still)));
    roomy = Boolean(event.roomy);
  },
  aside: (event) => root.toggleAttribute('data-aside', Boolean(event.on)),
  status: (event) => say(String(event.text ?? '')),
  tool: (event) => say(String(event.text ?? '')),
  say: (event) => say(String(event.text ?? '')),
  error: (event) => {
    const text = String(event.text ?? '');
    say(text);
    problem.textContent = text;
    problem.hidden = !text;
    if (root.hasAttribute('data-sent'))
      setMode('done'); // the task never started
    else if (mode === 'idle' || mode === 'done') answer.hidden = !text; // said while no task runs
  },
  step: stepped,
  history: () => {
    kept = true;
    void recall();
  },
  confirm: (event) => {
    confirmText.textContent = String(event.text ?? '');
    const [before, after] = [String(event.before ?? ''), String(event.after ?? '')];
    const change = $('.change');
    change.hidden = !after;
    change.querySelector('s')!.textContent = before;
    change.querySelector('strong')!.textContent = after;
    change.toggleAttribute('data-new', !before);
    setMode('confirm');
  },
  recording: (event) => {
    phrase = String(event.phrase || phrase);
    setListening(Boolean(event.on), event.on ? Boolean(event.wake) : wake);
  },
  microphone: (event) => {
    through = event as unknown as Microphone;
    setListening(listening);
  },
  hearing: hear,
  follow: (event) => follow(Number(event.seconds) || 0),
  level: (event) => {
    mic.style.setProperty('--level', String(Math.min(Number(event.value) || 0, 0.2)));
  },
  transcript: (event) => {
    const text = String(event.text ?? '');
    if (mode === 'working' || mode === 'confirm') say(text && `“${text}”`, true); // a change, said mid-task
    else if (text) sent(text);
  },
  working: (event) => {
    if (event.on) follow(0);
    if (event.on && mode !== 'working') startWorking();
    if (event.on) root.removeAttribute('data-sent');
    if (!event.on && (mode === 'working' || mode === 'confirm')) setMode('done'); // also covers an engine restart
  },
  finished: (event) => {
    const text = String(event.answer ?? '');
    answerText.textContent = text;
    answerText.toggleAttribute('hidden', !text);
    $('[data-action="replay"]').hidden = !kept;
    setMode('done');
  },
};

api.onEvent((event) => handlers[event.type]?.(event));

document.addEventListener('click', (event) => {
  const action = (event.target as HTMLElement).closest<HTMLElement>('[data-action]')?.dataset.action;
  if (action === 'home') api.ui('home:open');
  if (action === 'replay') api.ui('history:open');
  if (action === 'mic') {
    if (listening)
      api.command('voice.stop', { cancel: true }); // mute
    else api.command('voice.start');
  }
  if (action === 'send') run();
  if (action === 'stop') api.command('task.stop');
  if (action === 'allow') decide(true);
  if (action === 'deny') decide(false);
  if (action === 'new-chat') {
    api.command('chat.new');
    clearRun();
    heard.value = '';
    setMode('idle');
  }
});

function run(task = heard.value): void {
  const text = task.trim();
  if (!text) return;
  sent(text);
  api.command('task.run', { text });
}

/** A typed or spoken task is on its way: its words stay on the strip, and the field is empty for the next one. */
function sent(text: string): void {
  heard.value = '';
  clearRun();
  context.hidden = true;
  say(text, true);
  root.setAttribute('data-sent', ''); // until the engine starts on it, or answers at once
  setMode('working');
}
$('.ask').addEventListener('submit', (event) => {
  event.preventDefault();
  run(offered[picked]?.text);
});
heard.addEventListener('input', typed);

heard.addEventListener('keydown', (event) => {
  if (!offered.length) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const count = offered.length + 1; // one more place: back in the field, on none of them
    pick(((picked + 1 + (event.key === 'ArrowDown' ? 1 : -1) + count) % count) - 1);
  }
  if (event.key === 'Tab' && !event.shiftKey) {
    event.preventDefault();
    heard.value = offered[Math.max(picked, 0)].text; // to change it before sending
    typed();
  }
});

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (picked >= 0) pick(-1);
  else if (mode === 'confirm') decide(false);
  else if (mode === 'idle' || mode === 'done') api.ui('bar:hide');
});

new ResizeObserver(() => root.dataset.motion !== 'out' && fit()).observe(sheet);
setListening(false);
setMode('idle');
// The engine may have opened the microphone before this page loaded.
void api.request('hello').then((reply) => {
  const hello = reply as { listening?: boolean; wake?: boolean; phrase?: string; microphone?: Microphone };
  phrase = hello.phrase || phrase;
  through = hello.microphone ?? through;
  setListening(Boolean(hello.listening), Boolean(hello.wake));
});

/** The microphone buttons are there only while voice is turned on in Settings. */
async function showVoice(): Promise<void> {
  const { config } = (await api.request('settings.get')) as Settings;
  mic.hidden = !config.voice;
}
void showVoice();
void recall();
window.addEventListener('focus', () => void showVoice());
