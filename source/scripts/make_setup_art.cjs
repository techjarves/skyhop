// Takes the setup window's artwork from the welcome window, so that the two look the same.
// Run after changing the scene in desktop/setup.html or setup.css:
//
//     cd desktop && npm run build && npx electron ../scripts/make_setup_art.cjs
//
// setup/window.py draws what moves on top: the pointer, its trail and the progress.
const { app, BrowserWindow } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

const REPO = path.resolve(__dirname, '..');
const ART = path.join(REPO, '../setup/art');
const SCALES = { mac: [2], other: [1, 1.5, 2] };
const STEPS = ['Get the parts', 'Put it together', 'Open Skyhop'];
// The scene in three strips, top to bottom. The pointer stays inside the middle one: see hop() in window.py.
const STRIPS = [0, 196, 456, 720];
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

async function make() {
  const win = new BrowserWindow({ width: 940, height: 720, useContentSize: true, show: false });
  await win.loadFile(path.join(REPO, 'desktop/build/ui/setup.html'));
  const page = win.webContents.debugger;
  page.attach();
  const js = (code) => win.webContents.executeJavaScript(code);
  await page.sendCommand('Emulation.setDefaultBackgroundColorOverride', { color: { r: 0, g: 0, b: 0, a: 0 } });
  const shoot = async (name, scale, area) => {
    await page.sendCommand('Emulation.setDeviceMetricsOverride', { width: 940, height: 720, deviceScaleFactor: scale, mobile: false });
    await wait(250);
    const { data } = await page.sendCommand('Page.captureScreenshot', { format: 'png', clip: { x: area[0], y: area[1], width: area[2], height: area[3], scale: 1 } });
    fs.writeFileSync(path.join(ART, `${name}@${scale}x.png`), Buffer.from(data, 'base64'));
  };
  await js(`(() => {
    const style = document.createElement('style');
    style.textContent = '*{animation:none!important;transition:none!important} .pointer,.trail,.ring{visibility:hidden}';
    document.head.append(style);
    const scene = document.querySelector('.scene');
    scene.dataset.sees = '';
    scene.dataset.acts = 'work';
    document.querySelector('.says__text').textContent = 'Getting Skyhop ready';
  })()`);
  const steps = (current) =>
    js(`document.querySelector('.steps').replaceChildren(...${JSON.stringify(STEPS)}.map((name, at) => {
      const item = document.createElement('li');
      item.textContent = name;
      if (at < ${current}) item.dataset.done = '';
      if (at === ${current}) item.setAttribute('aria-current', 'step');
      return item;
    }))`);
  const box = (selector) =>
    js(`(() => { const r = document.querySelector('${selector}').getBoundingClientRect();
      return [r.x, r.y, r.width, r.height]; })()`);
  const layout = {};
  for (const [system, scales] of Object.entries(SCALES)) {
    await js(`document.documentElement.classList.toggle('mac', ${system === 'mac'})`);
    await steps(0);
    layout[system] = (await box('.screen')).slice(0, 2);
    for (const scale of scales) {
      const strip = (at) => [0, STRIPS[at], 380, STRIPS[at + 1] - STRIPS[at]];
      await shoot(`top-${system}`, scale, strip(0));
      await shoot(`scene-${system}`, scale, strip(1));
      for (const at of [0, 1, 2]) {
        await steps(at);
        await shoot(`steps-${system}-${at}`, scale, strip(2));
      }
    }
  }
  // the pointer alone, on nothing
  await js(`(() => {
    const pointer = document.querySelector('.pointer');
    pointer.style.cssText = 'visibility:visible;offset-path:none;left:8px;top:8px';
    document.body.replaceChildren(pointer);
    document.documentElement.style.background = document.body.style.background = 'none';
    document.body.style.cssText += ';display:block;--lit:#7fe0d0';
  })()`);
  for (const scale of [1, 1.5, 2]) await shoot('pointer', scale, [0, 0, 44, 44]);
  fs.writeFileSync(path.join(ART, 'layout.json'), JSON.stringify(layout) + '\n');
  console.log(JSON.stringify(layout));
}

app.dock?.hide();
app.whenReady().then(make).then(
  () => app.quit(),
  (error) => {
    console.error(error);
    app.exit(1);
  },
);
