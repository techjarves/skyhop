// The one contract between the main process, the preload and the windows.

export const CHANNELS = {
  request: 'engine:request', // renderer -> main, answered by the engine
  command: 'engine:command', // renderer -> main, fire and forget
  event: 'engine:event', // main -> renderer
  layout: 'bar:layout', // bar -> main: its mode and how tall its card is
  ui: 'ui:action', // renderer -> main: window actions
  host: 'host:request', // renderer -> main, answered by the main process itself
} as const;

export const ENGINE_REQUESTS = [
  'hello',
  'settings.get',
  'settings.save',
  'models.list',
  'microphones.list',
  'preference.set',
  'keys.unlock',
  'keys.protect',
  'provider.check',
  'plan.status',
  'plan.install',
  'plan.login',
  'voice.enable',
  'history.list',
  'history.remove',
  'history.clear',
] as const;
export const ENGINE_COMMANDS = [
  'task.run',
  'task.stop',
  'task.confirm',
  'chat.new',
  'voice.start',
  'voice.stop',
  'voice.preview',
  'ai.try', // answered with trial events, because a slow model can take minutes
] as const;
export const UI_ACTIONS = [
  'bar:show',
  'bar:hide',
  'bar:toggle',
  'home:open',
  'home:shown',
  'home:left',
  'history:open',
  'settings:open',
  'settings:close',
  'setup:open',
  'setup:close',
  'guide:drag',
  'guide:reveal',
  'guide:close',
  'beacon:press',
  'beacon:grab',
  'beacon:drop',
  'beacon:hide',
  'overlay:landing',
] as const;
export const HOST_REQUESTS = [
  'permissions.get',
  'permissions.ask.screen',
  'permissions.ask.accessibility',
  'permissions.ask.shortcut',
  'app.restart',
] as const;
export const BAR_MODES = ['idle', 'working', 'confirm', 'done'] as const;

export type EngineRequest = (typeof ENGINE_REQUESTS)[number];
export type EngineCommand = (typeof ENGINE_COMMANDS)[number];
export type UiAction = (typeof UI_ACTIONS)[number];
export type HostRequest = (typeof HOST_REQUESTS)[number];
export type PermissionName = 'screen' | 'accessibility';
export type Theme = 'system' | 'light' | 'dark';
export type BarMode = (typeof BAR_MODES)[number];

export type Payload = Record<string, string | number | boolean | null>;
export type EngineEvent = { type: string; [field: string]: unknown };

export interface Provider {
  id: string;
  label: string;
  kind: 'plan' | 'api' | 'local';
  default_model: string;
  base_url?: string;
  installed: boolean;
  sign_in: string;
  help: string;
  has_key: boolean;
  custom: boolean; // entered by the user, with its own address
  used: boolean; // it was the AI for every task, now or before
  last_model: string; // the model and address it was used with, or empty
  last_base_url: string;
}

export interface Settings {
  config: {
    provider: string;
    model: string | null;
    base_url: string | null;
    mouse_speed: number;
    confirm_all_actions: boolean;
    always_pictures: boolean;
    grab_selection: boolean;
    hide_secrets: boolean;
    wake_word: boolean;
    wake_phrase: string; // "Hey Sky", unless the user chose other words
    instructions: string;
    microphone: string;
    speak_captions: boolean;
    speaker_voice: string;
    voice: boolean;
    theme: Theme;
    onboarded: boolean;
    history: boolean;
    quick_provider: string; // the AI for small tasks; empty when one does everything
    quick_model: string | null;
    effort: 'low' | 'medium' | 'high'; // how long Claude thinks before each step
  };
  hotkey: string;
  can_speak: boolean;
  voice_ready: boolean;
  voices: string[];
  providers: Provider[];
  ready: boolean;
  protected: boolean; // the saved keys need a passphrase
  locked: boolean; // and it has not been given yet
}

export interface HistoryStep {
  text: string;
  state: 'now' | 'asking' | 'done' | 'declined' | 'failed' | 'stopped';
  asked?: boolean;
  x?: number; // where it landed, as a share of the screen
  y?: number;
}

export interface HistoryTask {
  id: string;
  title: string;
  at: number; // seconds since 1970
  ai: string;
  steps: HistoryStep[];
  outcome: 'done' | 'stopped' | 'failed' | 'unfinished';
  answer: string;
  seconds: number;
  shape: number; // the screen's width for a height of 1
}

export interface PermissionState {
  needed: boolean;
  screen: boolean;
  accessibility: boolean;
  restart: boolean;
  system?: 'wayland' | 'windows'; // whose question it is; macOS when missing
  shortcut?: boolean; // only on Wayland, which asks about it too
  problem?: string; // why the last question did not end in a yes
}

export interface PlanStatus {
  installed: boolean;
  signed_in: boolean;
}

export interface SkyhopApi {
  request(type: EngineRequest, payload?: Payload): Promise<unknown>;
  command(type: EngineCommand, payload?: Payload): void;
  layout(mode: BarMode, height: number): void;
  ui(action: UiAction): void;
  host(type: HostRequest): Promise<unknown>;
  onEvent(callback: (event: EngineEvent) => void): () => void;
}

export const includes = <T extends string>(list: readonly T[], value: unknown): value is T =>
  typeof value === 'string' && (list as readonly string[]).includes(value);
