import './base.css';
import './settings.css';
import './home.css';
import type { HistoryTask, PermissionState, PlanStatus, Provider, Settings } from '../shared/ipc';
import * as home from './home';
import type { Microphone } from './mic';
import { insecure, keyLabel, keyWords, plain } from './setup-steps';
import { listenTwo, onTrial, renderTwo } from './two-ais';

const api = window.skyhop;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
const all = <T extends HTMLElement>(selector: string) => [...document.querySelectorAll<T>(selector)];
const mac = navigator.userAgent.includes('Mac OS X');
document.documentElement.classList.toggle('mac', mac);

const CUSTOM = 'custom';
const NAMES: Record<string, string> = {
  chatgpt: 'ChatGPT plan',
  anthropic: 'Claude',
  gemini: 'Gemini',
  ollama: 'Ollama',
  lmstudio: 'LM Studio',
  opencode: 'OpenCode',
  'gemini-cli': 'Google account',
  custom: 'Something else',
};
const FIRST = ['chatgpt', 'openai', 'anthropic', 'gemini', 'deepseek', 'openrouter', 'ollama', 'lmstudio', CUSTOM];
const ABOUT: Record<Provider['kind'], string> = {
  plan: 'Uses a plan you already pay for, through its official program. No key needed.',
  api: 'You pay the provider for what you use.',
  local: 'Runs on this computer. Your screen stays here.',
};
const GROUPS: [kind: Provider['kind'], title: string][] = [
  ['plan', 'With a plan you already pay for'],
  ['api', 'With an API key'],
  ['local', 'On this computer'],
];
const SPEEDS: [value: number, name: string][] = [
  [0, 'Instant'],
  [0.2, 'Quick'],
  [0.45, 'Calm'],
  [0.8, 'Slow'],
];

const editor = $<HTMLFormElement>('#editor');
const keyInput = $<HTMLInputElement>('#api_key');
const modelInput = $<HTMLInputElement>('#model');
const baseInput = $<HTMLInputElement>('#base_url');
const hotkey = $<HTMLButtonElement>('#hotkey');
const microphone = $<HTMLSelectElement>('#microphone');
const instructions = $<HTMLTextAreaElement>('#instructions');
const message = $('.message');

let settings: Settings;
let plan: PlanStatus = { installed: false, signed_in: false };
let chosen = '';
let showAll = false;
let connecting = false; // the list of every AI is open under the two pickers
let grants: PermissionState = { needed: false, screen: true, accessibility: true, restart: false };
let busy = false;
let fading: ReturnType<typeof setTimeout> | undefined;

/** A short word at the bottom of the sidebar: every change is saved as it is made. */
function note(text: string, tone: 'error' | '' = ''): void {
  const status = $('.status');
  status.textContent = text;
  status.dataset.tone = tone;
  status.toggleAttribute('data-on', Boolean(text));
  clearTimeout(fading);
  if (text && !tone) fading = setTimeout(() => status.removeAttribute('data-on'), 2200);
}

function say(text: string, tone: 'error' | '' = ''): void {
  message.textContent = text;
  message.dataset.tone = tone;
}

function open(page: string): void {
  for (const section of all('.page')) section.hidden = section.dataset.page !== page;
  for (const button of all('nav button[data-page]')) {
    if (button.dataset.page === page) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  $<HTMLDetailsElement>('#preferences').open = page !== 'home' && page !== 'history';
  $('#checks').hidePopover();
  $('main').scrollTop = 0;
  api.ui(page === 'home' ? 'home:shown' : 'home:left');
  if (page === 'home') home.focusTask();
}

const nameOf = (p: Provider) => NAMES[p.id] ?? p.label;
const find = (id: string) => settings.providers.find((p) => p.id === id);
const choices = (): string[] => [
  ...FIRST.filter((id) => id === CUSTOM || find(id)),
  ...settings.providers.map((p) => p.id).filter((id) => !FIRST.includes(id)),
];

// -- saving --------------------------------------------------------------------

/** Save one change and keep everything else, the AI included, as it is. */
async function change(patch: Record<string, string | number | boolean>): Promise<void> {
  const { provider, model, base_url } = settings.config;
  try {
    await api.request('settings.save', { provider, model, base_url, ...patch });
    settings = (await api.request('settings.get')) as Settings;
    note('Saved');
  } catch (error) {
    note(plain(error), 'error');
  }
  render();
}

// -- the AI page ---------------------------------------------------------------

function option(id: string): HTMLElement {
  const p = find(id);
  const label = document.createElement('label');
  label.className = 'option';
  const input = Object.assign(document.createElement('input'), { type: 'radio', name: 'provider', value: id, checked: id === chosen });
  const title = Object.assign(document.createElement('strong'), { textContent: p ? nameOf(p) : 'Something else' });
  const model = Object.assign(document.createElement('span'), { className: 'option__model' });
  const state = Object.assign(document.createElement('span'), { className: 'option__state' });
  if (id === settings.config.provider) {
    model.textContent = settings.config.model || p?.default_model || '';
    state.textContent = settings.locked ? 'Locked' : settings.ready ? 'In use' : 'Not set up';
    state.toggleAttribute('data-ready', settings.ready);
  } else if (p?.has_key) state.textContent = 'Key saved';
  label.append(input, title, model, state);
  return label;
}

function renderAi(): void {
  const { provider } = settings.config;
  const ids = choices();
  const shown = showAll ? ids : ids.filter((id) => FIRST.includes(id) || id === chosen || id === provider);
  const parts = GROUPS.flatMap(([kind, title]) => {
    const rows = shown.filter((id) => (find(id)?.kind ?? 'api') === kind).map(option);
    if (!rows.length) return [];
    const group = Object.assign(document.createElement('div'), { className: 'group' });
    group.append(...rows);
    return [Object.assign(document.createElement('h2'), { textContent: title }), group];
  });
  $('#providers').replaceChildren(...parts);
  const opened = $('#providers').querySelector('.option:has(:checked)');
  if (opened) opened.after(editor);
  else $('#providers').append(editor); // hidden, but its fields stay in the page
  const listed = connecting || !settings.ready;
  $('#providers').hidden = !listed;
  $('[data-action="connect"]').setAttribute('aria-expanded', String(listed));
  $('[data-action="more"]').hidden = !listed || (!showAll && shown.length === ids.length);
  $('[data-action="more"]').textContent = showAll ? 'Show fewer' : `Show all ${ids.length}`;
  renderEditor();
}

function renderEditor(): void {
  const p = find(chosen);
  editor.hidden = !chosen;
  if (!chosen) return;
  const custom = chosen === CUSTOM || Boolean(p?.custom || baseInput.value);
  const isPlan = p?.kind === 'plan';
  $('.editor__lead').textContent = p ? ABOUT[p.kind] : 'Any service that speaks the OpenAI-compatible API.';
  for (const part of all('[data-for]')) {
    const kind = part.dataset.for;
    part.hidden =
      kind === 'plan' ? !isPlan : kind === 'base' ? !custom && p?.kind !== 'local' : kind === 'key' ? isPlan || p?.kind === 'local' : false;
  }
  $('#insecure').hidden = !insecure(baseInput.value);
  $('[data-action="fetch"]').hidden = isPlan;
  $<HTMLButtonElement>('[data-action="fetch"]').disabled = busy;
  let ready = true;
  if (isPlan) {
    const button = $<HTMLButtonElement>('[data-action="plan"]');
    const chatgpt = chosen === 'chatgpt';
    ready = chatgpt ? plan.signed_in : p.installed;
    $('.sign-in').hidden = chatgpt;
    $('.sign-in').textContent = p.sign_in;
    button.hidden = chatgpt && plan.signed_in;
    button.disabled = busy;
    button.textContent = !chatgpt ? 'Copy' : plan.installed ? 'Sign in' : 'Download';
    $('.plan__text').textContent = !chatgpt
      ? `${p.installed ? 'Installed.' : 'Not installed on this computer yet.'} Sign in once by running this in a terminal:`
      : plan.signed_in
        ? 'You are signed in with ChatGPT.'
        : plan.installed
          ? 'Your browser opens so you can sign in with OpenAI. Skyhop never sees your password.'
          : "Skyhop connects through OpenAI's own Codex program (about 100 to 200 MB, once).";
  }
  editor.querySelector<HTMLButtonElement>('[type="submit"]')!.disabled = busy || !ready;
}

function choose(id: string): void {
  chosen = id;
  const p = find(id);
  const current = id === settings.config.provider;
  keyInput.value = '';
  keyInput.placeholder = keyLabel(Boolean(p?.has_key), id === CUSTOM);
  modelInput.value = current ? (settings.config.model ?? '') : '';
  modelInput.placeholder = p?.default_model || 'Model name';
  baseInput.value = current ? (settings.config.base_url ?? '') : '';
  baseInput.placeholder = p?.base_url || 'https://api.example.com/v1';
  $('#models').replaceChildren();
  $('#model_hint').textContent = p?.default_model ? `Leave it empty to use ${p.default_model}.` : '';
  const site = p?.help.split(/\s+/)[0] ?? '';
  const link = $<HTMLAnchorElement>('.get-key');
  link.hidden = !site.includes('.');
  if (site.includes('.')) link.href = `https://${site}`;
  say('');
  renderAi();
}

const details = () => ({
  provider: chosen,
  model: modelInput.value.trim(),
  base_url: baseInput.value.trim(),
  api_key: keyInput.value.trim(),
});

async function work(text: string, job: () => Promise<void>): Promise<void> {
  if (busy) return;
  busy = true;
  say(text);
  renderEditor();
  try {
    await job();
  } catch (error) {
    say(plain(error), 'error');
  } finally {
    busy = false;
    renderEditor();
  }
}

async function fetchModels(): Promise<void> {
  if (!keyInput.value.trim() && find(chosen)?.kind === 'api' && !find(chosen)?.has_key) {
    say('Paste your key first.', 'error');
    keyInput.focus();
    return;
  }
  let found = 0;
  await work('Asking for the list of models…', async () => {
    const names = (await api.request('models.list', details())) as string[];
    $('#models').replaceChildren(...names.map((id) => Object.assign(document.createElement('option'), { value: id })));
    found = names.length;
    say(found ? `${found} models found. Pick one, or type to search.` : 'The provider listed no models. Type the name instead.');
  });
  if (!found) return;
  modelInput.value = ''; // a name already there would hide all the others
  modelInput.focus();
  try {
    modelInput.showPicker();
  } catch {
    // the list still opens with a click on the field
  }
}

async function useModel(): Promise<void> {
  await work('Checking that this model can see and click…', async () => {
    const checked = (await api.request('provider.check', details())) as { ok: boolean; problem: string };
    if (!checked.ok) {
      say(checked.problem, 'error');
      return;
    }
    const used = details();
    await api.request('settings.save', used);
    keyInput.value = '';
    settings = (await api.request('settings.get')) as Settings;
    choose(used.provider);
    render();
    say('Ready. Skyhop uses this from now on.');
  });
}

async function planStep(): Promise<void> {
  if (chosen !== 'chatgpt') {
    await navigator.clipboard.writeText(find(chosen)!.sign_in);
    say('Copied. Paste it in a terminal.');
    return;
  }
  await work(plan.installed ? 'Waiting for you to sign in in the browser…' : 'Downloading…', async () => {
    plan = (await api.request(plan.installed ? 'plan.login' : 'plan.install')) as PlanStatus;
    say('');
  });
}

// -- the other pages -----------------------------------------------------------

function options(select: HTMLSelectElement, entries: [value: string, text: string][], value: string): void {
  select.replaceChildren(...entries.map(([v, text]) => Object.assign(document.createElement('option'), { value: v, textContent: text })));
  select.value = value;
}

/** One AI for everything is named alone; with two, both are. */
function aiName(): string {
  const { provider, quick_provider } = settings.config;
  const names = [find(provider), find(quick_provider)].filter((p) => p !== undefined).map(nameOf);
  return [...new Set(names)].join(' and ') || provider;
}

function render(): void {
  const { config } = settings;
  renderAi();
  renderTwo(settings, plan.signed_in, nameOf);
  home.renderChecks(settings, aiName(), grants);
  for (const input of all<HTMLInputElement>('[data-setting]')) input.checked = Boolean(config[input.dataset.setting as 'wake_word']);
  const nearest = SPEEDS.reduce((a, b) => (Math.abs(b[0] - config.mouse_speed) < Math.abs(a[0] - config.mouse_speed) ? b : a))[0];
  $('#speed').replaceChildren(
    ...SPEEDS.map(([value, name]) => {
      const label = document.createElement('label');
      label.append(
        Object.assign(document.createElement('input'), { type: 'radio', name: 'speed', value: String(value), checked: value === nearest }),
        name,
      );
      return label;
    }),
  );
  if (!hotkey.hasAttribute('data-listening')) hotkey.textContent = keyWords(settings.hotkey, mac);
  if (document.activeElement !== instructions) instructions.value = config.instructions;
  const words = $<HTMLInputElement>('#wake_phrase');
  if (document.activeElement !== words) words.value = config.wake_phrase;
  $('#phrase_help').textContent = `Say “${config.wake_phrase}, open my calendar”. Two words are heard best.`;

  $<HTMLInputElement>('#voice').checked = config.voice;
  $('#voice_help').textContent = settings.voice_ready
    ? 'Speech is turned into text on this computer. The microphone is off while this is off.'
    : 'Downloads about 750 MB once. Speech is then turned into text on this computer.';
  for (const row of all('.needs-voice')) row.inert = !config.voice;
  $('#speaking').hidden = !settings.can_speak;
  options(
    $('#speaker_voice'),
    settings.voices.map((v) => [
      v,
      v
        .split('_')
        .map((w) => w[0].toUpperCase() + w.slice(1))
        .join(' '),
    ]),
    config.speaker_voice,
  );

  for (const input of all<HTMLInputElement>('[name="theme"]')) input.checked = input.value === config.theme;

  const current = find(config.provider);
  $('#screen_help').textContent =
    current?.kind === 'local' && (!config.quick_provider || find(config.quick_provider)?.kind === 'local')
      ? `Stays on this computer: ${nameOf(current)} runs here.`
      : `Sent to ${current ? aiName() : 'the address you entered'} while a task runs, and at no other time.`;
  $('#passphrase').hidden = settings.protected;
  $('#protect button').textContent = settings.protected ? 'Turn off' : 'Turn on';
  $('#protect_help').textContent = settings.protected
    ? 'On. Your keys are encrypted, and Skyhop asks for it when it starts.'
    : 'Off. Anyone holding the drive can read your keys. A forgotten passphrase can’t be recovered.';
}

async function loadMicrophones(): Promise<void> {
  const names = ((await api.request('microphones.list').catch(() => [])) as string[]) ?? [];
  const saved = settings.config.microphone;
  const entries: [string, string][] = [['', 'System default'], ...names.map((n): [string, string] => [n, n])];
  if (saved && !names.includes(saved)) entries.push([saved, `${saved} (not connected)`]); // unplugged, not forgotten
  options(microphone, entries, saved);
}

async function setVoice(on: boolean): Promise<void> {
  note(on && !settings.voice_ready ? 'Downloading voice. This takes a few minutes…' : '');
  if (on) clearTimeout(fading);
  try {
    await api.request('voice.enable', { on });
    note(on ? 'Voice is on' : 'Voice is off');
  } catch (error) {
    note(plain(error), 'error');
  }
  settings = (await api.request('settings.get')) as Settings;
  render();
  await loadMicrophones();
}

let sure: ReturnType<typeof setTimeout> | undefined; // the user has pressed Clear once

async function renderPast(): Promise<void> {
  const { tasks } = (await api.request('history.list')) as { tasks: HistoryTask[] };
  const button = $<HTMLButtonElement>('[data-action="clear-history"]');
  $('#history_help').textContent = tasks.length ? `${tasks.length} kept` : 'None kept';
  button.disabled = !tasks.length;
  button.textContent = sure ? 'Delete them all' : 'Clear';
}

/** It can't be undone, so it takes a second press. */
async function clearHistory(): Promise<void> {
  clearTimeout(sure);
  if (sure) {
    sure = undefined;
    await api.request('history.clear');
    note('Past tasks deleted');
  } else
    sure = setTimeout(() => {
      sure = undefined;
      void renderPast();
    }, 5000);
  await renderPast();
}

const loadPast = () => Promise.all([home.load(), renderPast()]);

api.onEvent((event) => {
  if (event.type === 'page') {
    open(String(event.page));
    if (event.page === 'history') void home.load().then(home.showNewest);
  }
  if (event.type === 'trial') onTrial(event);
  if (event.type === 'history') void loadPast();
  if (event.type === 'hearing') home.hear(event);
  if (event.type === 'transcript') home.hear();
  if (event.type === 'recording') {
    home.setListening(Boolean(event.on));
    if (settings) home.renderChecks(settings, aiName(), grants);
  }
  if (event.type === 'microphone') {
    home.setListening(true, event as unknown as Microphone);
    if (settings) home.renderChecks(settings, aiName(), grants);
  }
  if (event.type !== 'voice') return;
  const { state, done, total } = event as { state?: string; done?: number; total?: number };
  if (state === 'model' && done && total) note(`Downloading voice: ${Math.floor((done / total) * 100)}% of ${Math.round(total / 1e6)} MB`);
  if (state === 'loading') note('Almost ready…');
  if (state === 'model' || state === 'loading') clearTimeout(fading); // it stays while the download goes on
});

// -- the shortcut ----------------------------------------------------------------

const MODIFIER_KEYS = new Set(['Control', 'Alt', 'Shift', 'Meta']);

function keyName({ code }: KeyboardEvent): string | null {
  if (/^Key[A-Z]$/.test(code)) return code.slice(3).toLowerCase();
  if (/^Digit\d$/.test(code)) return code.slice(5);
  if (/^F\d{1,2}$/.test(code)) return `<${code.toLowerCase()}>`;
  const named: Record<string, string> = { Space: '<space>', Enter: '<enter>', Backquote: '`', Slash: '/', Period: '.', Comma: ',' };
  return named[code] ?? null;
}

hotkey.addEventListener('click', () => {
  hotkey.toggleAttribute('data-listening', true);
  hotkey.textContent = 'Press the keys';
});
function stopListening(): void {
  hotkey.removeAttribute('data-listening');
  hotkey.textContent = keyWords(settings.hotkey, mac);
}

hotkey.addEventListener('blur', stopListening);
hotkey.addEventListener('keydown', (event) => {
  if (!hotkey.hasAttribute('data-listening') || event.key === 'Tab') return;
  event.preventDefault();
  if (MODIFIER_KEYS.has(event.key)) return;
  if (event.key === 'Escape') {
    stopListening();
    return;
  }
  const key = keyName(event);
  const mods = [event.ctrlKey && '<ctrl>', event.altKey && '<alt>', event.shiftKey && '<shift>', event.metaKey && '<cmd>'].filter(Boolean);
  if (!key || !mods.length) {
    note(`Hold ${mac ? 'Ctrl, Option, Shift or Cmd' : 'Ctrl, Alt, Shift or Win'} and press a letter, number or Space.`, 'error');
    return;
  }
  void change({ hotkey: [...mods, key].join('+') }).then(stopListening);
});
hotkey.addEventListener('keyup', (event) => event.preventDefault()); // Space would press the button again

// -- events ----------------------------------------------------------------------

document.addEventListener('click', (event) => {
  const target = event.target as HTMLElement;
  const page = target.closest<HTMLElement>('nav button[data-page]')?.dataset.page;
  if (page) open(page);
  const action = target.closest<HTMLElement>('[data-action]')?.dataset.action;
  if (action === 'more') {
    showAll = !showAll;
    renderAi();
  }
  if (action === 'connect') {
    connecting = !connecting;
    if (!connecting) choose('');
    renderAi();
    if (connecting) $('#providers').scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  if (action === 'clear-history') void clearHistory();
  if (action === 'fetch') void fetchModels();
  if (action === 'plan') void planStep();
  if (action === 'forget') {
    api.command('chat.new');
    note('Conversation cleared');
  }
});
const providers = $('#providers');
providers.addEventListener('click', (event) => {
  const { name, value } = event.target as HTMLInputElement;
  if (name === 'provider' && value === chosen) choose(''); // a second click closes it
});
providers.addEventListener('change', (event) => {
  const { name, value } = event.target as HTMLInputElement;
  if (name !== 'provider') return; // a field of the open one
  choose(value);
  document.querySelector<HTMLElement>('.option input:checked')?.focus(); // the list was drawn again
  editor.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
});
editor.addEventListener('submit', (event) => {
  event.preventDefault();
  void useModel();
});
baseInput.addEventListener('input', renderEditor);
listenTwo(change);
home.setOpener(open);
/** Cmd or Ctrl with a number goes to that page, and with a comma to the settings. */
document.addEventListener('keydown', (event) => {
  if (!(mac ? event.metaKey : event.ctrlKey) || event.altKey || event.shiftKey) return;
  const page = event.key === ',' ? 'ai' : all('nav button[data-page]')[Number(event.key) - 1]?.dataset.page;
  if (!page) return;
  event.preventDefault();
  open(page);
});
/** Permissions are given in System Settings, so look again on the way back. */
async function lookAgain(): Promise<void> {
  grants = (await api.host('permissions.get')) as PermissionState;
  if (settings) home.renderChecks(settings, aiName(), grants);
}
window.addEventListener('focus', () => void lookAgain());
for (const input of all<HTMLInputElement>('[data-setting]'))
  input.addEventListener('change', () => void change({ [input.dataset.setting!]: input.checked }));
$('#speed').addEventListener('change', (event) => void change({ mouse_speed: Number((event.target as HTMLInputElement).value) }));
$('#wake_phrase').addEventListener('change', (event) => void change({ wake_phrase: (event.target as HTMLInputElement).value }).then(render));
instructions.addEventListener('change', () => void change({ instructions: instructions.value }));
microphone.addEventListener('change', () => void change({ microphone: microphone.value }));
$('#speaker_voice').addEventListener('change', (event) => {
  const voice = (event.target as HTMLSelectElement).value;
  api.command('voice.preview', { voice });
  void change({ speaker_voice: voice });
});
$('#voice').addEventListener('change', (event) => void setVoice((event.target as HTMLInputElement).checked));
$('.themes').addEventListener('change', (event) => {
  const theme = (event.target as HTMLInputElement).value as Settings['config']['theme'];
  settings.config.theme = theme;
  void api.request('preference.set', { theme }).then(
    () => note('Saved'),
    (error) => note(plain(error), 'error'),
  );
});
$('#protect').addEventListener('submit', (event) => {
  event.preventDefault();
  const field = $<HTMLInputElement>('#passphrase');
  const passphrase = settings.protected ? '' : field.value;
  if (!settings.protected && passphrase.length < 8) {
    note('Use at least 8 characters.', 'error');
    return;
  }
  field.value = '';
  void api
    .request('keys.protect', { passphrase })
    .then(
      () => note(passphrase ? 'Your keys are encrypted' : 'Passphrase is off'),
      (error) => note(plain(error), 'error'),
    )
    .then(async () => {
      settings = (await api.request('settings.get')) as Settings;
      render();
    });
});

async function start(): Promise<void> {
  open('home');
  const hello = (await api.request('hello')) as { listening?: boolean; microphone?: Microphone };
  home.setListening(Boolean(hello.listening), hello.microphone);
  grants = (await api.host('permissions.get')) as PermissionState;
  settings = (await api.request('settings.get')) as Settings;
  if (!settings.ready) choose(settings.config.provider);
  render();
  await loadPast();
  await loadMicrophones();
  plan = (await api.request('plan.status')) as PlanStatus;
  render();
}

void start().catch((error) => note(`Skyhop's engine isn't answering: ${plain(error)}`, 'error'));
