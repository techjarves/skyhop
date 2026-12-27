// Draws the built windows with sample data and saves pictures of them. No engine, no real settings.
// electron scripts/preview <folder for the pictures>
const { app, BrowserWindow, nativeTheme } = require('electron');
const { writeFileSync } = require('node:fs');
const path = require('node:path');
const out = process.argv.at(-1);
const ui = path.resolve(__dirname, '../../desktop/build/ui');
const shots = [
  ['setup-model', 'setup', 640, 720, 'first', `document.querySelector('[value=anthropic]').click()`],
  ['setup-plan', 'setup', 640, 720, 'first', `document.querySelector('[value=chatgpt]').click()`],
  ['setup-permissions', 'setup', 640, 720, 'permissions', ''],
  ['setup-try', 'setup', 640, 720, 'try', `document.querySelector('[data-action=next]').click()`],
  ['setup-unlock', 'setup', 640, 720, 'locked', ''],
  ['settings-ai', 'settings', 860, 660, 'done', `document.querySelector('nav [data-page=ai]').click()`],
  ['settings-edit', 'settings', 860, 660, 'done', `document.querySelector('[value=openai]').click()`],
  ['settings-behavior', 'settings', 860, 660, 'done', `document.querySelector('nav [data-page=behavior]').click()`],
  ['settings-voice', 'settings', 860, 660, 'done', `document.querySelector('nav [data-page=voice]').click()`],
  ['settings-look', 'settings', 860, 660, 'done', `document.querySelector('nav [data-page=look]').click()`],
  ['settings-privacy', 'settings', 860, 660, 'done', `document.querySelector('nav [data-page=privacy]').click()`],
  ['bar-idle', 'bar', 720, 100, 'done', ''],
  ['bar-confirm', 'bar', 720, 230, 'done', `window.emit({type:'working',on:true});window.emit({type:'confirm',text:'press button "Send" in Mail'})`],
  ['bar-done', 'bar', 720, 230, 'done', `window.emit({type:'finished',answer:'Your note is saved as Groceries.'})`],
  ['bar-working', 'bar', 520, 72, 'done', `window.emit({type:'working',on:true});window.emit({type:'status',text:'Typing the list'})`],
];
app.whenReady().then(async () => {
  for (const theme of ['light', 'dark']) {
    nativeTheme.themeSource = theme;
    for (const [name, page, width, height, state, script] of shots) {
      const win = new BrowserWindow({ width, height, useContentSize: true, show: false, frame: false, transparent: page === 'bar',
        webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: false, sandbox: false, additionalArguments: [`--state=${state}`], offscreen: true } });
      win.webContents.on('console-message', (e) => console.log(name, e.message));
      await win.loadFile(path.join(ui, `${page}.html`));
      await new Promise((r) => setTimeout(r, 400));
      if (script) await win.webContents.executeJavaScript(script + ';0');
      await new Promise((r) => setTimeout(r, 500));
      writeFileSync(path.join(out, `${name}-${theme}.png`), (await win.webContents.capturePage()).toPNG());
      win.destroy();
    }
  }
  app.quit();
});
app.on('window-all-closed', () => undefined);
