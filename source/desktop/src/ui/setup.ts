import './base.css';
import './setup.css';
import logo from '../logo.svg';
import type { PermissionState, PlanStatus, Provider, Settings } from '../shared/ipc';
import { downloadWords, insecure, keyLabel, keyWords, nextStep, plain, stepsFor, type Step } from './setup-steps';

const api = window.skyhop;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
$<HTMLImageElement>('.brand img').src = logo;
const mac = navigator.userAgent.includes('Mac OS X');
document.documentElement.classList.toggle('mac', mac);

const CUSTOM = 'custom';
// The first choices, in this order; every other provider is in Settings.
const CHOICES: [id: string, name: string, hint: string][] = [
  ['chatgpt', 'ChatGPT plan', 'No key needed'],
  ['openai', 'OpenAI', 'API key'],
  ['anthropic', 'Claude', 'API key'],
  ['gemini', 'Gemini', 'Free tier'],
  ['deepseek', 'DeepSeek', 'Vision model only'],
  ['openrouter', 'OpenRouter', 'Many models'],
  ['ollama', 'Ollama', 'On this computer'],
  [CUSTOM, 'Something else', 'Your own address'],
];

const STEP_NAMES: Record<Step, string> = {
  unlock: 'Unlock',
  model: 'Choose an AI',
  permissions: 'Allow access',
  tour: 'See how it works',
  voice: 'Add voice',
  try: 'Try it',
};

type Tip = { id: 'open' | 'ask' | 'pause' | 'tray'; title: string; text: string; says: string };
const TIPS = (keys: string): Tip[] => [
  { id: 'open', title: 'Open it from anywhere', text: `Press ${keys}, type a task, then press Enter.`, says: 'Ready for a task' },
  {
    id: 'ask',
    title: 'It asks first',
    text: 'Before it sends, buys or deletes anything, it waits for your OK.',
    says: 'Waiting for your OK',
  },
  {
    id: 'pause',
    title: 'You can always take over',
    text: 'Move your mouse and it pauses. Press Esc twice to stop it.',
    says: 'Paused while you work',
  },
  {
    id: 'tray',
    title: mac ? 'Find it in the menu bar' : 'Find it in the system tray',
    text: `Open Settings or quit from its icon${mac ? ', there or in the Dock' : ''}. Closing this window leaves Skyhop running.`,
    says: mac ? 'Still running, up here' : 'Still running, down here',
  },
];
const ROWS = { mac: ['screen', 'accessibility'], wayland: ['screen', 'shortcut'], windows: ['screen'] } as const;
const TIP_TIME = 5500; // the same as --tip in setup.css

const message = $('.message');
const next = $<HTMLButtonElement>('[data-action="next"]');
const back = $<HTMLButtonElement>('[data-action="back"]');
const planButton = $<HTMLButtonElement>('[data-action="plan"]');
const keyInput = $<HTMLInputElement>('#api_key');
const modelInput = $<HTMLInputElement>('#model');
const baseInput = $<HTMLInputElement>('#base_url');

let settings: Settings;
let grants: PermissionState = { needed: false, screen: true, accessibility: true, restart: false };
let plan: PlanStatus = { installed: false, signed_in: false };
let steps: Step[] = [];
let step: Step = 'model';
let chosen = '';
let busy = false;
let tips: Tip[] = [];
let tip = 0;
let tipTimer: ReturnType<typeof setTimeout> | undefined; // plays the tips in turn until the user picks one
type Voice = 'offer' | 'tools' | 'model' | 'loading' | 'ready' | 'failed';
let voice: Voice = 'offer';
let voiceProblem = '';
let voiceAt = { done: 0, total: 0 };
let heardAt: { at: number; done: number }[] = []; // the last few seconds of the download, for its speed
let waiting: 'screen' | 'shortcut' | '' = ''; // the desktop's question that is open now
let asked = false; // a settings page was opened from here

function say(text: string, tone: 'error' | '' = ''): void {
  message.textContent = text;
  message.dataset.tone = tone;
}

const provider = (): Provider | undefined => settings.providers.find((p) => p.id === chosen);

function show(target: Step): void {
  step = target;
  for (const section of document.querySelectorAll<HTMLElement>('.step')) section.hidden = section.dataset.step !== step;
  const at = steps.indexOf(step);
  $('.steps').replaceChildren(
    ...(step === 'unlock' ? [] : steps.filter((s) => s !== 'unlock')).map((name) => {
      const item = document.createElement('li');
      item.textContent = STEP_NAMES[name];
      if (steps.indexOf(name) < at) item.dataset.done = '';
      if (name === step) item.setAttribute('aria-current', 'step');
      return item;
    }),
  );
  say('');
  clearTimeout(tipTimer);
  if (step === 'tour') showTip(0, true);
  render();
  document.querySelector<HTMLElement>(`[data-step="${step}"] input:not([type="radio"])`)?.focus();
}

function render(): void {
  back.hidden = steps.indexOf(step) <= 0 || steps[steps.indexOf(step) - 1] === 'unlock';
  next.textContent =
    step === 'try'
      ? 'Finish'
      : step === 'unlock'
        ? 'Unlock'
        : step === 'permissions' && grants.restart
          ? 'Restart Skyhop'
          : step === 'voice' && (voice === 'offer' || voice === 'failed')
            ? 'Not now'
            : 'Continue';
  next.classList.toggle('btn--primary', next.textContent !== 'Not now'); // the download is the thing to press there
  next.disabled = busy || (step === 'permissions' && !(grants.screen && grants.accessibility)) || (step === 'model' && !chosen);
  back.disabled = busy;
  next.hidden = false;
  $<HTMLButtonElement>('[data-action="fetch"]').disabled = busy;
  if (step === 'model') renderModel();
  if (step === 'voice') renderVoice();
  renderScene();
  if (step === 'permissions') {
    const system = grants.system ?? 'mac';
    for (const part of document.querySelectorAll<HTMLElement>('[data-system]')) part.hidden = part.dataset.system !== system;
    if (!busy && !waiting && message.dataset.tone !== 'error')
      say(
        grants.screen && grants.accessibility ? '' : system === 'mac' ? 'Allow both to continue.' : 'Allow screen and control to continue.',
      );
    for (const name of ROWS[system]) {
      const on = Boolean(grants[name]);
      const row = $(`[data-system="${system}"] [data-grant="${name}"]`);
      row.toggleAttribute('data-on', on);
      const button = row.querySelector('button')!;
      button.textContent = on ? 'On' : waiting === name ? 'Waiting…' : 'Allow';
      button.disabled = on || Boolean(waiting);
      // One thing to do next: only the first button still to press stands out.
      button.classList.toggle('btn--primary', !on && (name === 'screen' || grants.screen));
    }
    $('#restart').hidden = !grants.restart;
    $('#stuck').hidden = system !== 'mac' || !asked || (grants.screen && grants.accessibility);
  }
}

function renderVoice(): void {
  const { done, total } = voiceAt;
  heardAt = heardAt.filter(({ at }) => Date.now() - at < 8000); // none left means it has stalled
  const first = heardAt[0];
  const last = heardAt.at(-1);
  const speed = first && last && last.at > first.at ? ((last.done - first.done) / (Date.now() - first.at)) * 1000 : 0;
  const size = settings.voice_ready
    ? 'Already downloaded. Skyhop starts listening once it is on.'
    : "About 750 MB, once. Skyhop starts listening when it's ready.";
  const [title, detail] = {
    offer: ['Voice for Skyhop', size],
    tools: ['Getting the listening tools', 'The first part is small.'],
    model: [
      `Downloading ${total ? Math.floor((done / total) * 100) : 0}%`,
      heardAt.length > 3 || (done && !heardAt.length)
        ? downloadWords(done, total, speed)
        : `${Math.round(done / 1e6)} of ${Math.round(total / 1e6)} MB`,
    ],
    loading: ['Almost ready', 'Loading voice for the first time.'],
    ready: ['Voice is on', 'Skyhop is listening. The badge has a button to mute it.'],
    failed: ["Voice didn't finish", `${voiceProblem} What came so far is kept.`],
  }[voice];
  $('#voice_title').textContent = title;
  $('#voice_detail').textContent = detail;
  $('.voice').dataset.state = voice;
  const button = $<HTMLButtonElement>('[data-action="voice"]');
  button.hidden = voice !== 'offer' && voice !== 'failed';
  button.textContent = voice === 'failed' ? 'Try again' : settings.voice_ready ? 'Turn on' : 'Download';
  const bar = $<HTMLProgressElement>('#voice_bar');
  bar.hidden = voice !== 'tools' && voice !== 'model' && voice !== 'loading';
  if (voice === 'model' && total) bar.value = done / total;
  else bar.removeAttribute('value');
}

/** Voice downloads in the engine, so it goes on when this page moves on or closes. */
async function getVoice(): Promise<void> {
  voice = settings.voice_ready ? 'loading' : 'tools';
  render();
  try {
    await api.request('preference.set', { wake_word: $<HTMLInputElement>('#wake').checked });
    await api.request('voice.enable', { on: true });
    voice = 'ready';
  } catch (error) {
    voice = 'failed';
    voiceProblem = plain(error).replace(/([^.!?…])$/, '$1.');
  }
  render();
}

api.onEvent((event) => {
  if (event.type === 'summon' && step === 'try' && !busy) void forward(); // they tried the keys the page shows them
  if (event.type !== 'voice') return;
  voice = event.state as Voice;
  if (voice === 'failed') voiceProblem = String(event.text ?? '').replace(/([^.!?…])$/, '$1.');
  if (voice === 'model') {
    voiceAt = { done: Number(event.done), total: Number(event.total) };
    heardAt.push({ at: Date.now(), done: voiceAt.done });
  }
  if (settings) render();
});
setInterval(() => {
  if (step === 'voice' && voice === 'model') renderVoice(); // so a stalled download shows, though no events come
}, 1000);

function showTip(index: number, playing: boolean): void {
  tip = index;
  clearTimeout(tipTimer);
  const more = playing && index + 1 < tips.length && !matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (more) tipTimer = setTimeout(() => showTip(index + 1, true), TIP_TIME);
  $('.tips').toggleAttribute('data-playing', more);
  $<HTMLInputElement>(`.tips input[value="${tips[index].id}"]`).checked = true;
  renderScene();
}

function drawTips(keys: string): void {
  tips = TIPS(keys);
  $('.tips').replaceChildren(
    ...tips.map(({ id, title, text }) => {
      const label = document.createElement('label');
      label.className = 'tip';
      const words = document.createElement('span');
      words.append(
        Object.assign(document.createElement('strong'), { textContent: title }),
        Object.assign(document.createElement('span'), { textContent: text }),
      );
      label.append(Object.assign(document.createElement('input'), { type: 'radio', name: 'tip', value: id }), words);
      return label;
    }),
  );
  $('.combo').replaceChildren(...keys.split(' + ').map((key) => Object.assign(document.createElement('kbd'), { textContent: key })));
}

/** The small desktop beside the page: it can see and click only once Skyhop really can. */
function renderScene(): void {
  const scene = $('.scene');
  const asking = step === 'permissions';
  const sees = step !== 'unlock' && (!asking || grants.screen);
  const acts =
    step === 'voice'
      ? 'voice'
      : step === 'tour'
        ? tips[tip].id
        : step === 'try'
          ? 'clock'
          : sees && (!asking || grants.accessibility)
            ? 'work'
            : 'none';
  scene.toggleAttribute('data-sees', sees);
  if (scene.dataset.acts !== acts) scene.dataset.acts = acts;
  $('.says__text').textContent =
    step === 'unlock'
      ? 'Waiting for your passphrase'
      : step === 'model'
        ? 'Send the invoice to Maya'
        : step === 'tour'
          ? tips[tip].says
          : step === 'voice'
            ? 'Open my calendar'
            : step === 'try'
              ? 'Point at the clock'
              : !grants.screen
                ? "Can't see the screen yet"
                : !grants.accessibility
                  ? "Can see it, can't click yet"
                  : 'Ready to see and click';
}

function renderModel(): void {
  const current = provider();
  const isPlan = current?.kind === 'plan';
  const custom = chosen === CUSTOM;
  $('.plan').hidden = !isPlan;
  for (const part of document.querySelectorAll<HTMLElement>('[data-for]')) {
    const kind = part.dataset.for;
    part.hidden = !chosen || isPlan || (kind === 'base' && !custom) || (kind === 'key' && current?.kind === 'local');
  }
  $('#insecure').hidden = !custom || !insecure(baseInput.value);
  if (isPlan) {
    $('.plan__text').textContent = !plan.installed
      ? "Skyhop connects through OpenAI's own Codex program (about 100 to 200 MB, once)."
      : plan.signed_in
        ? 'You are signed in with ChatGPT.'
        : 'Your browser opens so you can sign in with OpenAI. Skyhop never sees your password.';
    planButton.textContent = plan.installed ? 'Sign in' : 'Download';
    planButton.hidden = plan.signed_in;
    planButton.disabled = busy;
    next.disabled = busy || !plan.signed_in;
  }
}

function choose(id: string): void {
  chosen = id;
  const current = provider();
  keyInput.value = '';
  keyInput.placeholder = keyLabel(Boolean(current?.has_key), id === CUSTOM);
  modelInput.value = '';
  modelInput.placeholder = current?.default_model || 'Model name';
  $('#models').replaceChildren();
  $('#model_hint').textContent = current?.default_model ? `Leave it empty to use ${current.default_model}.` : '';
  const link = $<HTMLAnchorElement>('.get-key');
  const site = current?.help.split(/\s+/)[0] ?? '';
  link.hidden = !site.includes('.');
  if (site.includes('.')) link.href = `https://${site}`;
  say('');
  render();
}

function draw(): void {
  $('.choices').replaceChildren(
    ...CHOICES.map(([id, name, hint]) => {
      const label = document.createElement('label');
      label.className = 'choice';
      const input = Object.assign(document.createElement('input'), { type: 'radio', name: 'provider', value: id, checked: id === chosen });
      const title = Object.assign(document.createElement('strong'), { textContent: name });
      const note = Object.assign(document.createElement('span'), { textContent: hint });
      label.append(input, title, note);
      return label;
    }),
  );
}

async function work(text: string, job: () => Promise<void>): Promise<void> {
  if (busy) return;
  busy = true;
  say(text);
  render();
  try {
    await job();
  } catch (error) {
    say(plain(error), 'error');
  } finally {
    busy = false;
    render();
  }
}

const details = () => ({
  provider: chosen,
  model: modelInput.value.trim(),
  base_url: chosen === CUSTOM ? baseInput.value.trim() : '',
  api_key: keyInput.value.trim(),
});

async function saveModel(): Promise<void> {
  const checked = (await api.request('provider.check', details())) as { ok: boolean; problem: string };
  if (!checked.ok) {
    say(checked.problem, 'error');
    return;
  }
  await api.request('settings.save', details());
  keyInput.value = '';
  settings = (await api.request('settings.get')) as Settings;
  show(nextStep(steps, step)!);
}

async function finish(): Promise<void> {
  await api.request('preference.set', { onboarded: true });
  api.ui('bar:show');
  api.ui('setup:close');
}

async function forward(): Promise<void> {
  if (step === 'unlock') {
    await work('Unlocking…', async () => {
      await api.request('keys.unlock', { passphrase: $<HTMLInputElement>('#unlock').value });
      $<HTMLInputElement>('#unlock').value = '';
      const after = nextStep(steps, 'unlock');
      if (after) show(after);
      else await finish();
    });
  } else if (step === 'model') await work('Checking that this model can see and click…', saveModel);
  else if (step === 'permissions') {
    if (grants.restart) await api.host('app.restart');
    else show(nextStep(steps, step)!);
  } else if (step === 'tour' || step === 'voice') show(nextStep(steps, step)!);
  else await work('', finish);
}

/** Has a Linux desktop ask now. The answer comes when the user has given it, which can take minutes. */
async function ask(name: 'screen' | 'shortcut'): Promise<void> {
  if (waiting) return;
  waiting = name;
  if (grants.system === 'wayland') say('Answer the question from your desktop. It may be behind this window.');
  render();
  let problem = '';
  try {
    grants = (await api.host(`permissions.ask.${name}`)) as PermissionState;
    problem = grants.problem ?? '';
  } catch (error) {
    problem = plain(error);
  }
  waiting = '';
  if (step === 'permissions') say(problem, problem ? 'error' : '');
  render();
}

document.addEventListener('click', (event) => {
  const action = (event.target as HTMLElement).closest<HTMLElement>('[data-action]')?.dataset.action;
  if (action === 'next') void forward();
  if (action === 'back') show(steps[steps.indexOf(step) - 1]);
  if (action === 'ask-screen' || action === 'ask-accessibility') {
    asked = true;
    render();
  }
  if (action === 'ask-screen' && grants.system) void ask('screen');
  else if (action === 'ask-screen') void api.host('permissions.ask.screen');
  if (action === 'ask-shortcut') void ask('shortcut');
  if (action === 'ask-accessibility') void api.host('permissions.ask.accessibility');
  if (action === 'voice') void getVoice();
  if (action === 'fetch') void fetchModels();
  if (action === 'plan') {
    void work(plan.installed ? 'Waiting for you to sign in in the browser…' : 'Downloading…', async () => {
      plan = (await api.request(plan.installed ? 'plan.login' : 'plan.install')) as PlanStatus;
      say('');
    });
  }
  if (action === 'try') {
    void work('', async () => {
      await finish();
      api.command('task.run', { text: 'Point at the clock on my screen. Do not click anything.' });
    });
  }
});
document.addEventListener('submit', (event) => {
  event.preventDefault();
  if (!next.disabled) void forward();
});
$('#wake').addEventListener(
  'change',
  (event) => void api.request('preference.set', { wake_word: (event.target as HTMLInputElement).checked }),
);
$('.choices').addEventListener('change', (event) => choose((event.target as HTMLInputElement).value));
$('.tips').addEventListener('change', (event) =>
  showTip(
    tips.findIndex(({ id }) => id === (event.target as HTMLInputElement).value),
    false,
  ),
);
baseInput.addEventListener('input', render);

async function fetchModels(): Promise<void> {
  if (!keyInput.value.trim() && !provider()?.has_key && provider()?.kind === 'api') {
    say('Paste your key first.', 'error');
    keyInput.focus();
    return;
  }
  if (chosen === CUSTOM && !baseInput.value.trim()) {
    say('Enter the address first.', 'error');
    baseInput.focus();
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
$('#theme').addEventListener('change', (event) => void api.request('preference.set', { theme: (event.target as HTMLSelectElement).value }));

async function start(): Promise<void> {
  settings = (await api.request('settings.get')) as Settings;
  grants = (await api.host('permissions.get')) as PermissionState;
  $<HTMLSelectElement>('#theme').value = settings.config.theme;
  $<HTMLInputElement>('#wake').checked = settings.config.wake_word;
  $('#hotkey').replaceChildren(
    ...keyWords(settings.hotkey, mac)
      .split(' + ')
      .map((key) => Object.assign(document.createElement('kbd'), { textContent: key })),
  );
  if (settings.ready || settings.locked) chosen = CHOICES.some(([id]) => id === settings.config.provider) ? settings.config.provider : '';
  drawTips(keyWords(settings.hotkey, mac));
  $('#grant_keys').textContent = keyWords(settings.hotkey, mac);
  steps = stepsFor(settings, grants);
  draw();
  if (chosen) choose(chosen);
  // Coming back from the restart that macOS asks for, or from Home because something is not allowed: go straight there.
  show(
    settings.locked
      ? 'unlock'
      : settings.ready && (!settings.config.onboarded || !grants.screen || grants.shortcut === false) && steps.includes('permissions')
        ? 'permissions'
        : steps[0],
  );
  if (grants.needed) {
    setInterval(() => {
      if (step !== 'permissions') return;
      void api.host('permissions.get').then((now) => {
        grants = now as PermissionState;
        render();
      });
    }, 1000);
  }
  plan = (await api.request('plan.status')) as PlanStatus;
  render();
}

void start().catch((error) => say(plain(error), 'error'));
