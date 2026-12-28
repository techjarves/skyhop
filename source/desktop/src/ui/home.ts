// The Home and History pages: start a task, and see what Skyhop did, step by step.
import type { HistoryTask, PermissionState, Settings } from '../shared/ipc';
import { named, type Microphone } from './mic';
import { saying } from './saying';
import { dayOf, stepNote } from './tasks';

const api = window.skyhop;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;

type Tag = keyof HTMLElementTagNameMap;
/** An element with its text set as text, never as markup: titles and answers come from outside. */
function el<K extends Tag>(tag: K, className = '', text = ''): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (className) made.className = className;
  if (text) made.textContent = text;
  return made;
}

const ASK = $<HTMLFormElement>('#ask');
const words = $<HTMLTextAreaElement>('#task');
const mic = $<HTMLButtonElement>('#ask .round--quiet');
let tasks: HistoryTask[] = [];
let keeping = true;
let listening = false;
let through: Microphone | null = null; // the microphone in use

export let openPage: (page: string) => void = () => undefined;
export function setOpener(open: (page: string) => void): void {
  openPage = open;
}

/** The main process puts this window away, so Skyhop sees the user's apps and not itself. */
function run(text: string): void {
  if (text.trim()) api.command('task.run', { text: text.trim() });
}

// -- Home ------------------------------------------------------------------------

function check(name: string, value: string, good: boolean, act: () => void): HTMLElement {
  const button = el('button', 'check');
  button.type = 'button';
  button.toggleAttribute('data-good', good);
  button.append(el('span', '', name), el('strong', '', value));
  button.addEventListener('click', act);
  return button;
}

export function renderChecks(settings: Settings, ai: string, grants: PermissionState): void {
  const { config, ready, locked } = settings;
  const parts = [check('AI', locked ? 'Locked' : ready ? ai : 'Not set up', ready, () => (locked ? api.ui('setup:open') : openPage('ai')))];
  if (grants.needed) {
    const word = (on: boolean) => (on ? 'Allowed' : 'Not allowed');
    const fix = () => (grants.screen && grants.accessibility && !grants.restart ? openPage('privacy') : api.ui('setup:open'));
    if (grants.restart && grants.screen && grants.accessibility) parts.push(check('Restart', 'Open setup', false, fix));
    parts.push(check('Screen', word(grants.screen), grants.screen, fix));
    if (!grants.system) parts.push(check('Control', word(grants.accessibility), grants.accessibility, fix));
    if (grants.shortcut !== undefined) parts.push(check('Shortcut', word(grants.shortcut), grants.shortcut, () => api.ui('setup:open')));
  }
  parts.push(
    check('Microphone', !config.voice ? 'Off' : listening ? (through?.name ?? 'Listening') : 'Muted', config.voice && listening, () =>
      openPage('voice'),
    ),
  );
  const issue = locked
    ? 'Unlock Skyhop'
    : !ready
      ? 'Set up AI'
      : grants.needed && (!grants.screen || !grants.accessibility)
        ? 'Access needed'
        : grants.restart
          ? 'Restart needed'
          : '';
  const health = $('#health');
  health.textContent = issue || 'Skyhop is ready';
  health.toggleAttribute('data-issue', Boolean(issue));
  $('#checks').replaceChildren(...parts);
  $('#voice-state').textContent = config.voice && listening ? 'Listening · Stop' : 'Use voice';
  mic.hidden = !config.voice;
  mic.setAttribute('aria-pressed', String(listening));
  mic.setAttribute('aria-label', listening ? 'Listening · Stop' : 'Use voice');
  mic.title = mic.getAttribute('aria-label')!;
  invitation = config.voice && listening ? 'Speak or type a task…' : 'What would you like Skyhop to do on your computer?';
  if (!words.dataset.said) words.placeholder = invitation;
}

let invitation = '';
/** What is being said shows in the empty field, as a placeholder: it leaves as soon as something is typed. */
export const hear = saying((said, state) => {
  words.placeholder = said || invitation;
  words.dataset.said = state;
});

export function setListening(on: boolean, microphone?: Microphone | null): void {
  listening = on;
  if (!on) hear();
  through = microphone ?? through;
  $('#microphone_help').textContent = on && through ? `In use now: ${named(through)}` : "If it's unplugged, the system's own is used.";
}

function again(task: HistoryTask): HTMLButtonElement {
  const button = el('button', 'btn', 'Do it again');
  button.type = 'button';
  button.addEventListener('click', () => run(task.title));
  return button;
}

for (const example of document.querySelectorAll<HTMLButtonElement>('.examples button')) {
  example.addEventListener('click', () => {
    words.value = example.textContent.trim().replace(/\s+/g, ' ');
    typed();
    words.focus();
  });
}

// -- History -----------------------------------------------------------------------

const search = $<HTMLInputElement>('#history-search');
const list = $('#list');

const wanted = (): string => search.value.trim().toLocaleLowerCase();
const inSteps = (task: HistoryTask, query: string): boolean => task.steps.some((step) => step.text.toLocaleLowerCase().includes(query));

function detail(task: HistoryTask): HTMLElement {
  const body = el('div', 'task-body');
  if (task.answer) body.append(el('p', 'said', task.answer));
  if (task.steps.length) {
    const steps = el('details', 'steps');
    const query = wanted();
    steps.open = !task.answer || (query !== '' && inSteps(task, query)); // a search can match a step alone
    const count = task.steps.length;
    steps.append(el('summary', '', count === 1 ? '1 step' : count + ' steps'));
    const lines = el('ol');
    for (const step of task.steps) {
      const line = el('li', '', step.text);
      const note = stepNote(step);
      if (note) line.append(el('span', 'hint', ' · ' + note));
      lines.append(line);
    }
    steps.append(lines);
    body.append(steps);
  }
  const remove = el('button', 'link-btn', 'Remove from history');
  remove.type = 'button';
  remove.addEventListener('click', () => {
    void api.request('history.remove', { task: task.id }).then(load);
  });
  const foot = el('div', 'inline detail__foot');
  foot.append(again(task), remove);
  body.append(foot);
  return body;
}

function renderHistory(): void {
  const query = wanted();
  const previous = list.querySelector<HTMLDetailsElement>('.past[open]');
  const rows = tasks.filter(
    (task) =>
      !query || task.title.toLocaleLowerCase().includes(query) || task.answer?.toLocaleLowerCase().includes(query) || inSteps(task, query),
  );
  search.hidden = !tasks.length;
  if (!tasks.length) search.value = '';
  $('#none').hidden = Boolean(rows.length);
  $('#none').textContent = tasks.length
    ? 'No matching tasks.'
    : keeping
      ? 'Your tasks will appear here.'
      : 'History is off. You can turn it on under Privacy.';
  let day = '';
  const fragment = document.createDocumentFragment();
  for (const task of rows) {
    const today = dayOf(task.at);
    if (today !== day) fragment.append(el('h2', '', today));
    day = today;
    const row = el('details', 'past');
    row.name = 'history-task';
    row.dataset.id = task.id;
    const head = el('summary');
    const time = new Date(task.at * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
    head.append(el('span', 'task-title', task.title));
    if (task.outcome !== 'done')
      head.append(el('span', 'hint', { failed: 'Failed', stopped: 'Stopped', unfinished: 'Unfinished' }[task.outcome]));
    head.append(el('span', 'hint', time));
    row.append(head);
    const populate = () => {
      if (row.open && !row.querySelector('.task-body')) row.append(detail(task));
    };
    row.addEventListener('toggle', populate);
    if (previous?.dataset.id === task.id) {
      row.open = true;
      populate();
      const steps = row.querySelector<HTMLDetailsElement>('.steps');
      if (steps) steps.open = Boolean(previous.querySelector('.steps[open]'));
    }
    fragment.append(row);
  }
  list.replaceChildren(fragment);
}

search.addEventListener('input', renderHistory);
list.addEventListener('keydown', (event) => {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
  const heads = Array.from(list.querySelectorAll<HTMLElement>('.past > summary'));
  const index = heads.indexOf(event.target as HTMLElement);
  if (index < 0) return;
  event.preventDefault();
  heads[index + (event.key === 'ArrowDown' ? 1 : -1)]?.focus();
});

export async function load(): Promise<void> {
  const got = (await api.request('history.list')) as { tasks: HistoryTask[]; on: boolean };
  ({ tasks, on: keeping } = got);
  renderHistory();
}

export function showNewest(): void {
  search.value = '';
  renderHistory();
  const first = list.querySelector<HTMLDetailsElement>('.past');
  if (!first || !tasks[0]) return;
  first.open = true;
  if (!first.querySelector('.task-body')) first.append(detail(tasks[0]));
  const steps = first.querySelector<HTMLDetailsElement>('.steps');
  if (steps) steps.open = true;
}

export const focusTask = (): void => words.focus();

ASK.addEventListener('submit', (event) => {
  event.preventDefault();
  run(words.value);
  words.value = '';
  typed();
});
function typed(): void {
  ASK.querySelector<HTMLButtonElement>('[type="submit"]')!.disabled = !words.value.trim();
}
words.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (words.value.trim()) ASK.requestSubmit();
  }
});
words.addEventListener('input', typed);
typed();
mic.addEventListener('click', () => (listening ? api.command('voice.stop', { cancel: true }) : api.command('voice.start')));
