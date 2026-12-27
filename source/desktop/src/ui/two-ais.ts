// The top of the AI page: which AI does small tasks, which does the rest, and whether one can work a screen.
import type { EngineEvent, Provider, Settings } from '../shared/ipc';

const api = window.skyhop;
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;

type Change = (patch: Record<string, string>) => Promise<void>;
const KIND: Record<Provider['kind'], string> = { plan: 'Your plan', api: 'API key', local: 'On this computer' };
const TRIALS = [
  ['see', 'Sees what is on the screen'],
  ['click', 'Clicks the right place'],
  ['ask', 'Knows when to ask'],
] as const;

const effort = $<HTMLSelectElement>('#effort');
const quickModel = $<HTMLInputElement>('#quick_model');
let subject = ''; // the provider under test
let results: Record<string, { ok: boolean; note: string }> = {};
let testing = false;
let failure = '';
let settings: Settings;
let nameOf: (p: Provider) => string;

/** The AIs that can be picked without typing anything more. */
function connected(signedIn: boolean): Provider[] {
  const { provider, quick_provider } = settings.config;
  return settings.providers.filter((p) => {
    if (p.id === provider || p.id === quick_provider) return true;
    if (p.kind === 'plan') return p.id === 'chatgpt' ? signedIn : p.installed && p.used;
    return p.kind === 'local' ? p.used : p.has_key;
  });
}

const quickSelect = $<HTMLSelectElement>('#quick');
const defaultSelect = $<HTMLSelectElement>('#careful');

function renderTrial(): void {
  const { provider, quick_provider } = settings.config;
  if (!subject || ![provider, quick_provider].includes(subject)) about(provider);
  const p = settings.providers.find((one) => one.id === subject);
  $('#trial h2').textContent = quick_provider && p ? `Screen test · ${nameOf(p)}` : 'Screen test';
  $('#trials').hidden = !testing && !Object.keys(results).length;
  const button = $<HTMLButtonElement>('#trial .btn');
  button.disabled = testing;
  button.textContent = testing ? 'Testing…' : Object.keys(results).length ? 'Test again' : 'Test';
  const current = testing ? TRIALS.find(([id]) => !results[id])?.[0] : undefined;
  $('#trials').replaceChildren(
    ...TRIALS.map(([id, text]) => {
      const row = document.createElement('div');
      row.className = 'trial';
      row.dataset.state = id === current ? 'now' : results[id] ? (results[id].ok ? 'ok' : 'bad') : 'idle';
      row.append(
        Object.assign(document.createElement('strong'), { textContent: text }),
        Object.assign(document.createElement('span'), { className: 'hint', textContent: results[id]?.note ?? '' }),
      );
      return row;
    }),
  );
  $('#trial_note').textContent = failure || 'Sends three requests using sample images only.';
  $('#trial_note').toggleAttribute('data-bad', Boolean(failure));
}

export function renderTwo(now: Settings, signedIn: boolean, name: (p: Provider) => string): void {
  settings = now;
  nameOf = name;
  const { provider, model, quick_provider, quick_model } = settings.config;
  const list = connected(signedIn);
  $('#two').hidden = !settings.ready;
  const option = (p: Provider, selected: string, modelName = '') => {
    const label = modelName ? `${name(p)} · ${modelName}` : name(p);
    return Object.assign(new Option(label, p.id, false, p.id === selected), { title: KIND[p.kind] });
  };
  quickSelect.replaceChildren(new Option('Use default', '', false, !quick_provider), ...list.map((p) => option(p, quick_provider)));
  defaultSelect.replaceChildren(...list.map((p) => option(p, provider, p.id === provider ? (model ?? '') : '')));
  const quick = settings.providers.find((p) => p.id === quick_provider);
  $('#quick_model_row').hidden = !quick;
  if (quick && document.activeElement !== quickModel) quickModel.value = quick_model ?? '';
  quickModel.placeholder = quick?.last_model || quick?.default_model || 'The plan’s own choice';
  $('#effort_row').hidden = ![provider, quick_provider].includes('anthropic');
  effort.value = settings.config.effort;
  renderTrial();
}

export function onTrial(event: EngineEvent): void {
  if (event.provider !== subject) return;
  const { id, ok, note } = event as unknown as { id: string; ok: boolean; note: string };
  if (id === 'end') {
    testing = false;
    if (!ok) failure = note;
  } else results[id] = { ok, note };
  renderTrial();
}

function about(id: string): void {
  if (testing) return;
  subject = id || settings.config.provider;
  results = {};
  failure = '';
}

export function listenTwo(change: Change): void {
  quickSelect.addEventListener('change', () => {
    const { value } = quickSelect;
    about(value);
    $('#quick_models').replaceChildren();
    void change({ quick_provider: value, quick_model: '' });
  });
  defaultSelect.addEventListener('change', () => {
    const { value } = defaultSelect;
    const p = settings.providers.find((one) => one.id === value);
    about(value);
    void change({ provider: value, model: p?.last_model ?? '', base_url: p?.last_base_url ?? '' });
  });
  effort.addEventListener('change', () => void change({ effort: effort.value }));
  quickModel.addEventListener('change', () => {
    about(settings.config.quick_provider);
    void change({ quick_model: quickModel.value.trim() });
  });
  quickModel.addEventListener('focus', () => {
    if ($('#quick_models').childElementCount) return;
    void api.request('models.list', { provider: settings.config.quick_provider }).then(
      (names) =>
        $('#quick_models').replaceChildren(
          ...(names as string[]).map((id) => Object.assign(document.createElement('option'), { value: id })),
        ),
      () => undefined, // the name can still be typed
    );
  });
  $('#trial .btn').addEventListener('click', () => {
    about(subject);
    testing = true;
    const { quick_provider, quick_model, provider } = settings.config;
    api.command('ai.try', { provider: subject, model: subject === quick_provider && subject !== provider ? quick_model : '' });
    renderTrial();
  });
}
