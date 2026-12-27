const state = process.argv.find((a) => a.startsWith('--state=')).slice(8);
const p = (id, label, kind, extra = {}) => ({ id, label, kind, default_model: '', base_url: 'https://', installed: true, sign_in: 'codex login', help: '', hint: '', custom: false, has_key: false, ...extra });
const providers = [
  p('chatgpt', 'ChatGPT plan (Codex CLI)', 'plan', { installed: false }), p('anthropic', 'Anthropic (Claude)', 'api', { help: 'console.anthropic.com/settings/keys', default_model: 'claude-sonnet-5-6', has_key: state !== 'first' }),
  p('deepseek', 'DeepSeek', 'api'), p('gemini', 'Google Gemini', 'api'), p('openai', 'OpenAI', 'api'), p('openrouter', 'OpenRouter', 'api'), p('ollama', 'Ollama (on this computer)', 'local'),
];
const listeners = [];
window.emit = (event) => listeners.forEach((f) => f(event));
const ready = state !== 'first';
const answers = {
  hello: { listening: false }, 'microphones.list': [], 'history.list': { tasks: [], titles: [], on: true }, 'models.list': [], 'plan.status': { installed: false, signed_in: false },
  'settings.get': { config: { provider: 'anthropic', model: null, base_url: null, mouse_speed: 0, confirm_all_actions: false, grab_selection: true, hide_secrets: true, wake_word: true, wake_phrase: 'Hey Sky', instructions: '', microphone: '', speak_captions: true, speaker_voice: 'alba', voice: true, theme: 'system', effort: 'low', onboarded: state === 'done' || state === 'locked' },
    hotkey: '<ctrl>+<alt>+<space>', can_speak: false, voice_ready: false, voices: ['alba'], providers, ready, protected: state === 'locked', locked: state === 'locked' },
};
const grants = { needed: ['permissions', 'try'].includes(state), screen: true, accessibility: state !== 'permissions', restart: false };
window.skyhop = { request: async (type) => structuredClone(answers[type] ?? {}), command() {}, layout() {}, ui() {}, host: async () => ({ ...grants }), onEvent: (f) => (listeners.push(f), () => {}) };
