// Works every control in the real Settings window against the real engine, and checks what was saved.
// Uses its own profile folder and a stand-in AI on this computer.
//   node settings.mjs <electron program> <empty folder for the profile>
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const [electron, home] = process.argv.slice(2);
const repo = path.resolve(import.meta.dirname, '../..');
const PORT = 9333, AI = 8097;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = 0;
const check = (name, ok, more = '') => { if (!ok) failed++; console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ` ${more}`}`); };
const until = async (name, test, seconds = 12) => { let last; for (let i = 0; i < seconds * 10; i++) { try { last = await test(); if (last) return check(name, true); } catch (e) { last = e.message; } await wait(100); } check(name, false, JSON.stringify(last)); };
const saved = () => JSON.parse(readFileSync(path.join(home, 'config.json'), 'utf8'));

writeFileSync(path.join(home, 'config.json'), JSON.stringify({ provider: 'openai', onboarded: true, theme: 'light' }));
const ai = spawn(path.join(repo, '.venv/bin/python'), [path.join(repo, 'scripts/e2e/fake_ai.py'), String(AI), '1', '1'], { cwd: home, stdio: 'ignore' });
const { OPENAI_API_KEY, ANTHROPIC_API_KEY, SKYHOP_API_KEY, ...env } = process.env;
const app = spawn(electron, [path.join(repo, 'desktop'), `--remote-debugging-port=${PORT}`], { env: { ...env, SKYHOP_HOME: home }, stdio: 'ignore' });

async function page(name) {
  for (let i = 0; i < 150; i++) {
    const list = await fetch(`http://127.0.0.1:${PORT}/json`).then((r) => r.json()).catch(() => []);
    const found = list.find((t) => t.url.endsWith(`/${name}.html`));
    if (found) {
      const ws = new WebSocket(found.webSocketDebuggerUrl);
      await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
      let id = 0; const open = new Map();
      ws.onmessage = ({ data }) => { const m = JSON.parse(data); open.get(m.id)?.(m); };
      const send = (method, params = {}) => new Promise((r) => { open.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
      const run = async (js) => { const { result } = await send('Runtime.evaluate', { expression: js, awaitPromise: true, returnByValue: true, userGesture: true }); if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? 'error'); return result.result.value; };
      return { send, run };
    }
    await wait(100);
  }
  throw new Error(`no ${name} window`);
}

try {
  const bar = await page('bar');
  await until('the engine answers', () => bar.run(`window.skyhop.request('hello').then((h) => h.version)`), 20);
  await bar.run(`window.skyhop.ui('settings:open')`);
  const s = await page('settings');
  await until('settings loads', () => s.run(`document.querySelectorAll('.tile').length > 5`));
  const text = (q) => s.run(`document.querySelector(${JSON.stringify(q)}).textContent`);
  const click = (q) => s.run(`document.querySelector(${JSON.stringify(q)}).click()`);
  const type = (q, v) => s.run(`(() => { const e = document.querySelector(${JSON.stringify(q)}); e.value = ${JSON.stringify(v)}; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); })()`);

  check('no provider is listed twice', await s.run(`(() => { const n = [...document.querySelectorAll('.tile strong')].map((e) => e.textContent); return new Set(n).size === n.length; })()`));
  await click('.tile [value="openai"]');
  check('a normal provider asks for no address', await s.run(`document.querySelector('[data-for="base"]').hidden`));
  await click('[data-action="fetch"]');
  await until('fetching without a key says so', async () => (await text('.message')).includes('Paste your key'));
  await click('[data-action="more"]');
  check('every provider can be shown', await s.run(`document.querySelectorAll('.tile').length >= 15`));

  await click('.tile [value="custom"]');
  await type('#base_url', `http://127.0.0.1:${AI}/v1`);
  await click('[data-action="fetch"]');
  await until('models are fetched', async () => (await text('.message')).includes('1 models found') || (await text('.message')).includes('models found'));
  check('they are offered', await s.run(`[...document.querySelectorAll('#models option')].some((o) => o.value === 'fake-vision')`));
  await type('#model', 'fake-vision');
  await click('#editor [type="submit"]');
  await until('the model is checked and used', async () => (await text('.message')).startsWith('Ready') && saved().provider === 'custom' && saved().model === 'fake-vision');
  check('it shows as in use', (await text('.badge')) === 'In use' && (await text('.current__model')) === 'fake-vision');

  await click('nav [data-page="behavior"]');
  await click('[data-setting="confirm_all_actions"]');
  await until('ask before every step', () => saved().confirm_all_actions === true);
  await click('[data-setting="grab_selection"]');
  await until('include selected text', () => saved().grab_selection === false);
  await click('#speed label:nth-child(3) input');
  await until('pointer speed', () => saved().mouse_speed === 0.45);
  await type('#instructions', 'Answer briefly.');
  await until('your instructions', () => saved().instructions === 'Answer briefly.');
  await click('#hotkey');
  await s.run(`(() => { const e = document.querySelector('#hotkey'); e.focus(); e.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyJ', key: 'j', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true })); })()`);
  await until('shortcut', async () => saved().hotkey === '<ctrl>+<shift>+j' && (await text('#hotkey')) === 'Ctrl + Shift + J');
  check('the AI choice survived all of that', saved().provider === 'custom' && saved().model === 'fake-vision' && saved().base_url.includes(String(AI)));

  await click('nav [data-page="look"]');
  await click('[name="theme"][value="dark"]');
  await until('dark theme, at once', async () => saved().theme === 'dark' && (await s.run(`matchMedia('(prefers-color-scheme: dark)').matches`)));

  await click('nav [data-page="privacy"]');
  await type('#passphrase', 'short');
  await click('#protect button');
  await until('a short passphrase is refused', async () => (await text('.status')).includes('at least 8'));
  await type('#passphrase', 'correct horse');
  await click('#protect button');
  await until('passphrase on', async () => (await text('#protect button')) === 'Turn off' && readFileSync(path.join(home, 'keys.json'), 'utf8').includes('sealed'));
  await click('#protect button');
  await until('passphrase off', async () => (await text('#protect button')) === 'Turn on' && !readFileSync(path.join(home, 'keys.json'), 'utf8').includes('sealed'));
  await click('[data-action="forget"]');
  check('conversation cleared', (await text('.status')) === 'Conversation cleared');
  check('voice stays off until asked', !saved().voice && existsSync(path.join(home, 'config.json')));
} catch (e) {
  check(e.message, false);
} finally {
  app.kill();
  ai.kill();
}
await wait(1500);
console.log(failed ? `${failed} failed` : 'all passed');
process.exit(failed ? 1 : 0);
