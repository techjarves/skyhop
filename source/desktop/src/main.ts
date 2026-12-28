import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Menu,
  nativeImage,
  nativeTheme,
  screen,
  session,
  shell,
  systemPreferences,
  Tray,
  type IpcMainEvent,
  type IpcMainInvokeEvent,
} from 'electron';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  boxAround,
  centreOf,
  growsUp,
  homeOf,
  outline,
  overhang,
  readSaved,
  rounded,
  STRIP,
  stripFrom,
  type Saved,
  type Point,
} from './beacon-place';
import { Engine } from './engine';
import { dragIcon, revealApp, startGuide, type Guide } from './guide';
import { askFor, permissions, restart } from './permissions';
import { data, engineCommand, profile, root } from './place';
import {
  BAR_MODES,
  CHANNELS,
  ENGINE_COMMANDS,
  ENGINE_REQUESTS,
  HOST_REQUESTS,
  includes,
  UI_ACTIONS,
  type BarMode,
  type EngineEvent,
  type Payload,
  type HostRequest,
  type PermissionName,
  type PermissionState,
  type Settings,
  type Theme,
} from './shared/ipc';

// Everything Skyhop writes stays in its data folder, except on Linux what Electron keeps for itself.
mkdirSync(profile, { recursive: true, mode: 0o700 });
app.setPath('userData', profile);
app.setPath('sessionData', profile);
app.setAppLogsPath(path.join(data, 'logs'));

const first = app.requestSingleInstanceLock();
if (!first) app.quit();

const ROW = 2 * STRIP.round; // the strip with nothing under it
const MAX_TEXT = 20_000;
const GEOMETRY_KEYS = ['x', 'y', 'x2', 'y2', 'w', 'h'];

type Page = 'bar' | 'overlay' | 'settings' | 'beacon' | 'setup' | 'guide';
/** Until setup is finished, its window is all there is of Skyhop: no strip and no badge. */
let stage: 'starting' | 'setup' | 'ready' = 'starting';
let bar: BrowserWindow | null = null;
let beacon: BrowserWindow | null = null;
let overlay: BrowserWindow | null = null;
let settings: BrowserWindow | null = null;
let setup: BrowserWindow | null = null;
let guide: Guide | null = null;
let tray: Tray | null = null;
let barMode: BarMode = 'idle';
let quitting = false; // only Quit, or "Quit Skyhop", ends the app; nothing else closes its windows
const engine = new Engine(engineCommand());
const mayHide = !process.env.SKYHOP_SHOW_IN_CAPTURE; // set it to record Skyhop itself during a task

const asset = (name: string) => path.join(app.getAppPath(), 'assets', name);

function load(win: BrowserWindow, page: Page): void {
  void win.loadFile(path.join(__dirname, 'ui', `${page}.html`));
}

function trusted(url: string | undefined): boolean {
  return Boolean(url?.startsWith(pathToFileURL(path.join(__dirname, 'ui')).href + '/'));
}

function harden(win: BrowserWindow): void {
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) void shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event) => event.preventDefault());
}

/** What Electron leaves out for windows that only float over a Mac's screen: native/float.m. */
const native = process.platform === 'darwin' ? loadNative() : null;

function loadNative(): { float: (handle: Buffer) => boolean; letGo: () => boolean; dockIcon: () => number[] | null } | null {
  const module = { exports: {} };
  try {
    process.dlopen(module, asset('float.node'));
    return module.exports as NonNullable<ReturnType<typeof loadNative>>;
  } catch (error) {
    console.error('[panel]', error); // it all still works, but a click on the strip shows Skyhop's name in the menu bar
    return null;
  }
}

function create(options: Electron.BrowserWindowConstructorOptions, page: Page): BrowserWindow {
  const win = new BrowserWindow({
    ...options,
    show: false,
    icon: asset('icon.png'),
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false },
  });
  harden(win);
  if (options.type === 'panel') native?.float(win.getNativeWindowHandle());
  load(win, page);
  win.webContents.on('render-process-gone', (_event, details) => {
    if (details.reason === 'clean-exit' || win.isDestroyed()) return;
    console.error(`[${page}] renderer ${details.reason}; reloading`);
    load(win, page);
  });
  if (page !== 'settings' && page !== 'setup' && page !== 'guide') {
    win.on('close', (event) => {
      if (quitting) return;
      event.preventDefault(); // Alt+F4 on the bar hides it; Skyhop keeps listening
      if (page === 'bar') win.hide();
    });
  }
  return win;
}

// -- windows ------------------------------------------------------------------

/** A window can be gone between two engine events (closed, or its renderer crashed); skip it then. */
// -- motion -------------------------------------------------------------------

// How long the animations in bar.css and beacon.css take. A window hides a little later, so the last frames are never cut.
const BAR_LEAVES_MS = 220;
const BADGE_LEAVES_MS = 180;
const BADGE_WAITS_MS = 140; // when both leave, the badge goes as the strip reaches it
const SPARE_MS = 40;

/** Not when the user asked their computer for less motion, nor where windows can't be see-through. */
function animated(): boolean {
  return seeThrough && !systemPreferences.getAnimationSettings().prefersReducedMotion;
}

/** Fade an ordinary window in and out. Only macOS needs it: Windows and most Linux desktops do it themselves. */
function fade(win: BrowserWindow): void {
  if (process.platform !== 'darwin' || !animated()) {
    win.once('ready-to-show', () => win.show());
    return;
  }
  let timer: NodeJS.Timeout | undefined;
  let leaving = false;
  const run = (ms: number, opacityAt: (share: number) => number, then?: () => void) => {
    clearInterval(timer);
    let spent = 0;
    let last = Date.now();
    timer = setInterval(() => {
      if (win.isDestroyed()) return clearInterval(timer);
      spent += Math.min(Date.now() - last, 20); // macOS can pause as a window opens or closes; don't skip the fade for it
      last = Date.now();
      const share = Math.min(spent / ms, 1);
      win.setOpacity(opacityAt(share));
      if (share < 1) return;
      clearInterval(timer);
      then?.();
    }, 12);
  };
  win.setOpacity(0);
  win.once('ready-to-show', () => {
    win.show();
    run(200, (share) => 1 - (1 - share) ** 3);
  });
  win.on('close', (event) => {
    if (quitting || leaving || !win.isVisible() || win.isMinimized()) return;
    event.preventDefault();
    leaving = true;
    run(
      130,
      (share) => 1 - share,
      () => win.close(),
    );
  });
}

function deliver(win: BrowserWindow | null, event: EngineEvent | Record<string, unknown>): void {
  if (win && !win.isDestroyed()) win.webContents.send(CHANNELS.event, event);
}

// Skyhop's floating windows. Tools that minimize an app from the Dock would otherwise take these along.
const FLOATING = {
  frame: false,
  transparent: true,
  resizable: false,
  minimizable: false,
  maximizable: false,
  fullscreenable: false,
  skipTaskbar: true,
  hasShadow: false,
};

// A panel takes clicks and the keyboard without bringing Skyhop to the front, so the user's app stays active.
const PANEL = process.platform === 'darwin' ? { type: 'panel' } : {};

/** Over every app, on every desktop, and over apps that fill the screen. */
function float(win: BrowserWindow, level = 0): void {
  win.setAlwaysOnTop(true, 'screen-saver', level);
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
}

function createOverlay(): void {
  if (overlay) return;
  const { bounds } = screen.getPrimaryDisplay();
  overlay = create({ ...bounds, ...FLOATING, ...PANEL, focusable: false, enableLargerThanScreen: true }, 'overlay');
  overlay.setIgnoreMouseEvents(true);
  float(overlay);
  overlay.on('closed', () => {
    overlay = null;
    if (!quitting && seeThrough) createOverlay(); // however it went, Skyhop keeps its overlay until Quit
  });
  hideFromCapture();
}

const OVERLAY_LINGER_MS = 20_000; // the longest caption has faded by then
let overlayTimer: NodeJS.Timeout | undefined;
let overlayWanted = 0; // until when it has something of its own to show

/** The overlay covers the whole screen, so it is there only while it has something to show. */
function showOverlay(): void {
  clearTimeout(overlayTimer);
  raiseOverlay();
  overlayWanted = Date.now() + OVERLAY_LINGER_MS;
  if (!busy.working) overlayTimer = setTimeout(restOverlay, OVERLAY_LINGER_MS);
}

function raiseOverlay(): void {
  if (!overlay || overlay.isVisible()) return;
  overlay.showInactive();
  hideFromCapture(); // Windows can forget it while a window is hidden
}

function restOverlay(): void {
  if (!busy.working && !landing && !rising && Date.now() >= overlayWanted) overlay?.hide();
}

const busy = { starting: false, working: false, listening: false }; // a spoken task starts without asking the windows first

/** The model must not see Skyhop's own windows in its screenshots. Between tasks, the user's screenshots may show them. */
function hideFromCapture(change: Partial<typeof busy> = {}): void {
  Object.assign(busy, change);
  const on = mayHide && (busy.starting || busy.working || busy.listening);
  for (const win of [overlay, beacon, bar]) if (win && !win.isDestroyed()) win.setContentProtection(on);
}

let badgeTimer: NodeJS.Timeout | undefined;

function drawBadge(): void {
  if (!beacon || beacon.isDestroyed()) return;
  if (stage !== 'ready') return beacon.hide();
  if (badge.hidden && !stripOut()) {
    if (badgeTimer || landing || rising) return; // already on its way
    const away = () => {
      badgeTimer = undefined;
      beacon?.hide();
      makeRoom(false, true);
    };
    if (!beacon.isVisible() || !animated()) return away();
    const wait = barLeaving ? BADGE_WAITS_MS : 0;
    deliver(beacon, { type: 'leave', wait });
    badgeTimer = setTimeout(away, wait + BADGE_LEAVES_MS + SPARE_MS);
    return;
  }
  clearTimeout(badgeTimer);
  badgeTimer = undefined;
  if (animated() && !rising) deliver(beacon, { type: 'arrive', fresh: !beacon.isVisible() });
  if (!beacon.isVisible()) {
    beacon.showInactive();
    placeBeacon(); // some Linux desktops forget where a hidden window was
  }
}

const PLACE_FILE = path.join(profile, 'badge.json'); // where the user dragged the badge to, and whether they closed it
let badge: Saved = { at: null, hidden: false };
let badgeLabelled = false;
let seeThrough = process.platform !== 'linux'; // there, the engine finds out whether the desktop can show it
let dragging: NodeJS.Timeout | undefined;
let pressed: Point | null = null; // where the pointer was then: a quick drag is well under way before it counts as one
let follow = (): void => undefined; // puts the badge under the pointer that holds it

function loadBadge(): void {
  try {
    badge = readSaved(readFileSync(PLACE_FILE, 'utf8'));
  } catch {
    // never dragged or closed
  }
}

function saveBadge(): void {
  try {
    writeFileSync(PLACE_FILE, JSON.stringify({ ...badge.at, hidden: badge.hidden }));
  } catch (error) {
    console.error('[badge]', error);
  }
}

/** The badge's own close button, and "Keep the badge on screen" in Skyhop's menus. */
function showBadge(on: boolean): void {
  dropBeacon();
  badge.hidden = !on;
  saveBadge();
  if (!on && barOpen) closeBar(); // the badge goes with it
  drawBadge();
  drawMenus();
}

/** The badge floats over everything. The user can drag it anywhere, and it comes back there next time. */
let room = 0; // from 0 to 1: how far the badge has moved over to make room for the open strip
let sliding: NodeJS.Timeout | undefined;

function makeRoom(open: boolean, atOnce = !animated()): void {
  clearInterval(sliding);
  const from = room;
  const to = open ? 1 : 0;
  if (from === to) return;
  const step = (share: number) => {
    room = from + (to - from) * (open ? 1 - (1 - share) ** 3 : share * share * (3 - 2 * share));
    if (!dragging) placeBeacon();
  };
  if (atOnce) return step(1);
  let spent = 0;
  let last = Date.now();
  sliding = setInterval(() => {
    spent += Math.min(Date.now() - last, 20);
    last = Date.now();
    const share = Math.min(spent / (open ? 300 : BAR_LEAVES_MS), 1);
    if (share === 1) clearInterval(sliding);
    step(share);
  }, 10);
}

function placeBeacon(): void {
  if (!beacon || beacon.isDestroyed()) return;
  const at = badge.at ?? homeOf(screen.getPrimaryDisplay().workArea);
  const { workArea } = screen.getDisplayNearestPoint({ x: Math.round(at.x), y: Math.round(at.y) });
  const box = boxAround(at, badgeLabelled, workArea);
  box.x -= Math.round(room * overhang(centreOf(box).x, workArea));
  beacon.setBounds(box);
  placeBar();
  // Always a whole outline: on Linux an empty one hides the window instead of clearing its shape.
  if (process.platform === 'linux') beacon.setShape(seeThrough ? [{ ...box, x: 0, y: 0 }] : outline(badgeLabelled, barOpen));
}

function grabBeacon(): void {
  if (!beacon || dragging) return;
  const from = pressed ?? screen.getCursorScreenPoint();
  const start = centreOf(beacon.getBounds());
  follow = () => {
    const now = screen.getCursorScreenPoint();
    badge.at = { x: start.x + now.x - from.x, y: start.y + now.y - from.y };
    placeBeacon();
  };
  dragging = setInterval(follow, 8);
}

function dropBeacon(): void {
  if (!dragging) return;
  clearInterval(dragging);
  dragging = undefined;
  if (!beacon || beacon.isDestroyed()) return;
  follow(); // the last bit of the way
  badge.at = centreOf(beacon.getBounds()); // where it really is, after the screen's edges
  saveBadge();
  placeBeacon(); // answers may grow the other way from here
}

/** "Listening", under the badge; the open strip says so itself. */
function labelBeacon(): void {
  const on = busy.listening && !rising && !bar?.isVisible();
  if (badgeLabelled === on) return;
  badgeLabelled = on;
  deliver(beacon, { type: 'label', on });
  placeBeacon();
}

function createBeacon(): void {
  dropBeacon();
  beacon = create({ width: 72, height: 72, ...FLOATING, ...PANEL, focusable: false, acceptFirstMouse: true }, 'beacon');
  placeBeacon();
  float(beacon, 1); // over the strip it is the end of
  beacon.once('ready-to-show', () => {
    drawBadge();
    void pictureBadge().catch((error) => console.error('[dock]', error));
  });
  beacon.on('closed', () => {
    beacon = null;
    if (!quitting) createBeacon(); // however it went, Skyhop keeps its beacon until Quit
  });
  hideFromCapture();
}

function createBar(): void {
  bar = create(
    {
      width: STRIP.width + 2 * STRIP.side,
      height: ROW + STRIP.above + STRIP.below,
      ...FLOATING,
      ...PANEL,
      acceptFirstMouse: true, // its buttons work at the first click, whoever has the keyboard
    },
    'bar',
  );
  float(bar);
  bar.on('closed', () => {
    bar = null;
    if (!quitting) createBar(); // however it went, Skyhop keeps its bar until Quit
  });
  hideFromCapture();
  bar.on('show', () => {
    hideFromCapture();
    watchWords();
    barChanged();
  });
  bar.on('focus', () => beacon?.moveTop()); // Windows and Linux raise the window that gets the keyboard
  bar.on('hide', () => {
    watchWords();
    keepBar();
    risen();
    barChanged();
  });
}

let homeShown = false; // in Skyhop's own window; its other pages have no field for a task

/** What the user says shows in Skyhop's text fields as they say it: only then is it worth writing down so early. */
function watchWords(): void {
  if (quitting || !busy.listening) return; // said again once it listens
  const seen = (win: BrowserWindow | null) => Boolean(win && !win.isDestroyed() && win.isVisible() && !win.isMinimized());
  engine.send('voice.watch', { on: seen(bar) || (homeShown && seen(settings)) });
}

// -- the Dock -------------------------------------------------------------------

let barOpen = false;
let blinking = false; // the strip is gone for a moment only, to let go of the keyboard

const stripOut = () => Boolean(bar && !bar.isDestroyed() && bar.isVisible() && !barLeaving);

/** While the bar is open, the Dock icon shows an arrow (a click puts the bar away) and the badge its close button. */
function barChanged(flown = false): void {
  if (blinking) return;
  const out = stripOut();
  const open = out && (barMode === 'idle' || barMode === 'done');
  drawBadge();
  labelBeacon();
  if (rising) return; // the rest once it is there
  if (out || !badge.hidden) makeRoom(out); // a badge that leaves too goes from where it is
  if (open === barOpen) return;
  barOpen = open;
  deliver(beacon, { type: 'bar', open, busy: out || Boolean(landing), flown });
  if (process.platform === 'linux' && !dragging) placeBeacon(); // its outline has the close button in it
  if (!landing) drawDock();
}

function drawDock(): void {
  app.dock?.setIcon(asset(barOpen ? 'dock-open.png' : 'dock.png'));
}

/**
 * Give the keyboard back to the user's app; answers how long that takes. The strip only has to let go of it.
 * But a Dock app stays in front after its windows close, and would swallow what the agent types: hiding Skyhop
 * brings the user's app forward, and the windows that only float come straight back.
 */
function stepBack(): number {
  if (process.platform !== 'darwin' || !app.isActive()) return 0;
  if (native?.letGo()) return 60;
  app.hide();
  setTimeout(floatAgain, 120);
  return 300;
}

function floatAgain(): void {
  if (quitting) return;
  if (busy.working) overlay?.showInactive();
  drawBadge();
  if (barMode === 'working') bar?.showInactive();
}

let barLeaving: NodeJS.Timeout | undefined;
let afterBar: (() => void) | undefined;

/** The bar folds back into the badge, and only then hides. If the badge goes too, both drop into the Dock. */
function putBarAway(then?: () => void): void {
  risen();
  if (!bar?.isVisible() || !animated()) {
    bar?.hide();
    then?.();
    return;
  }
  if (then) afterBar = then;
  if (barLeaving) return; // already on its way
  const icon = badge.hidden ? dockIcon() : null;
  if (icon) land(icon).catch((error) => console.error('[dock]', error));
  else deliver(bar, { type: 'leave' });
  barLeaving = setTimeout(barGone, icon ? LAND_STARTS_MS : BAR_LEAVES_MS + SPARE_MS);
  barChanged();
}

function barGone(): void {
  const next = afterBar;
  bar?.hide();
  if (landing) landing.after = next;
  else next?.();
}

// The overlay draws the way into the Dock, and out of it: it moves pictures of the strip and the badge more smoothly than windows move.
const LAND_MS = 460;
const LAND_STARTS_MS = 400; // it starts far sooner; if it can't, the windows go without it
let landing: { after?: () => void; end?: NodeJS.Timeout } | undefined;
let badgePicture: Picture | undefined; // the same every time, so the way out can start at once

/** The middle of Skyhop's icon in the Dock, if the overlay reaches from the badge to there. */
function dockIcon(): Point | null {
  const [x, y, width, height] = native?.dockIcon() ?? [];
  if (!width || !height || !beacon || !overlay || overlay.isDestroyed()) return null;
  const size = Math.min(width, height); // the dot of a running app is beside the icon
  const { bounds, id } = screen.getPrimaryDisplay();
  const onLeft = x < bounds.x + bounds.width / 2 && height < width;
  const at = { x: onLeft ? x + width - size / 2 : x + size / 2, y: y + size / 2 };
  const from = centreOf(beacon.getBounds());
  if ([at, from].some((one) => screen.getDisplayNearestPoint({ x: Math.round(one.x), y: Math.round(one.y) }).id !== id)) return null;
  const within = (value: number, low: number, length: number) => Math.min(Math.max(value, low), low + length); // a hidden Dock is off the screen
  return { x: within(at.x, bounds.x, bounds.width), y: within(at.y, bounds.y, bounds.height) };
}

interface Picture extends Point {
  width: number;
  height: number;
  image: string;
}

/** What a window shows, and where that is on the overlay. */
async function picture(win: BrowserWindow): Promise<Picture> {
  const image = await win.webContents.capturePage();
  const { x, y } = onOverlay(win.getBounds());
  // Its own size, not the window's, which can change. It comes in pixels, two or more to a point on a sharp screen.
  const { scaleFactor } = screen.getDisplayMatching(win.getBounds());
  const { width, height } = image.getSize();
  return { x, y, width: width / scaleFactor, height: height / scaleFactor, image: image.isEmpty() ? '' : image.toDataURL() };
}

function onOverlay<T extends Point>(at: T): T {
  const origin = overlay!.getBounds();
  return { ...at, x: at.x - origin.x, y: at.y - origin.y };
}

/** Resolves once the window shows what it was last told, or soon if it can't. */
async function drawn(win: BrowserWindow): Promise<void> {
  const frames = 'new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))';
  await Promise.race([win.webContents.executeJavaScript(frames), new Promise((resolve) => setTimeout(resolve, 60))]);
}

/** Before it has ever been on the screen, for the first way out of the Dock. */
async function pictureBadge(): Promise<void> {
  if (!native || !overlay || !beacon || beacon.isVisible()) return;
  deliver(beacon, { type: 'pose' });
  await new Promise((resolve) => setTimeout(resolve, 200)); // its own shadow fades first
  if (!beacon.isVisible()) badgePicture = await picture(beacon);
}

async function land(to: Point): Promise<void> {
  if (!bar || !beacon || !overlay) return;
  const mine = (landing = {});
  deliver(beacon, { type: 'pose' });
  raiseOverlay();
  await drawn(beacon);
  const [strip, end] = await Promise.all([picture(bar), picture(beacon)]);
  badgePicture = end;
  if (landing === mine) deliver(overlay, { type: 'land', strip, badge: end, icon: onOverlay(to), ms: LAND_MS });
}

/** The overlay has the pictures in place, and sets off with them. */
function landingStarted(): void {
  if (rising) {
    clearTimeout(rising.end);
    rising.end = setTimeout(risen, LAND_MS);
  }
  if (!landing || landing.end) return;
  landing.end = setTimeout(landed, LAND_MS);
  clearTimeout(barLeaving);
  barGone();
  beacon?.hide();
  deliver(bar, { type: 'leave' }); // so next time it doesn't start from what it showed last
}

function landed(): void {
  const after = landing?.after;
  landing = undefined;
  drawDock();
  deliver(overlay, { type: 'land', off: true });
  restOverlay();
  after?.();
}

/** Skyhop is wanted again before it got there. */
function takeOff(): void {
  if (!landing) return;
  clearTimeout(landing.end);
  landing = undefined;
  deliver(overlay, { type: 'land', off: true });
}

let rising: { end: NodeJS.Timeout } | undefined;

/**
 * Opened from the Dock with nothing of Skyhop on the screen, it comes out of its icon: the way in, backwards.
 * The real windows open meanwhile, unseen, so what the user types right after the click arrives.
 */
function rise(): void {
  takeOff();
  if (rising || !badge.hidden || !badgePicture || !animated() || !bar || !beacon || bar.isVisible() || beacon.isVisible()) return;
  const icon = dockIcon();
  if (!icon) return;
  rising = { end: setTimeout(risen, LAND_STARTS_MS + LAND_MS) };
  for (const win of [bar, beacon]) win.setOpacity(0);
  labelBeacon(); // as the end of the strip it has none
  makeRoom(true, true);
  deliver(beacon, { type: 'pose' });
  raiseOverlay();
  app.dock?.setIcon(asset('dock-open.png'));
  const at = onOverlay(beacon.getBounds());
  const x = at.x + (at.width - badgePicture.width) / 2; // where its middle will be, however wide its window was then
  deliver(overlay, { type: 'rise', badge: { ...badgePicture, x, y: at.y }, icon: onOverlay(icon), ms: LAND_MS });
}

/** The badge is on its way; the strip is wanted only for the second half of it. */
async function stripFollows(): Promise<void> {
  const mine = rising;
  if (!bar || !mine) return;
  const strip = await picture(bar);
  if (rising === mine) deliver(overlay, { type: 'rise', strip });
}

/** The real windows take over from the pictures of them. */
function risen(): void {
  if (!rising) return;
  clearTimeout(rising.end);
  rising = undefined;
  for (const win of [bar, beacon]) if (win && !win.isDestroyed()) win.setOpacity(1);
  barChanged(true);
  if (!barOpen) drawDock();
  setTimeout(() => {
    if (landing || rising) return;
    deliver(overlay, { type: 'land', off: true });
    restOverlay();
  }, 10); // the pictures go once the windows are there
}

/** It is wanted after all, or already gone. */
function keepBar(): void {
  clearTimeout(barLeaving);
  barLeaving = afterBar = undefined;
}

function closeBar(): void {
  putBarAway(() => {
    if (!setup && !settings) stepBack();
  });
}

/** A tap on the badge, or on Skyhop in the Dock. */
function toggleBar(): void {
  if (barMode === 'working')
    stepBack(); // the task goes on in the user's app
  else if (barMode !== 'confirm' && bar?.isVisible() && !barLeaving) closeBar();
  else showBar();
}

/** macOS brings an app to the front when its Dock icon is clicked. The strip only floats, so the user's app gets that back. */
function dockClicked(): void {
  if (setup || stage !== 'ready') return setupFirst();
  const opens = barMode === 'confirm' || !bar?.isVisible() || Boolean(barLeaving);
  if (!opens || barMode === 'working') return toggleBar();
  if (process.platform !== 'darwin' || settings || !app.isActive()) {
    // only macOS has isActive
    rise();
    return toggleBar();
  }
  // Open as soon as the user's app has the front back, and not before: that would keep it here.
  const open = () => {
    clearTimeout(late);
    app.off('did-resign-active', open);
    floatAgain();
    rise();
    showBar();
  };
  const late = setTimeout(open, 120);
  app.on('did-resign-active', open);
  app.hide();
}

/** The menus of the tray icon and, on a Mac, of the Dock icon and the menu bar. */
/** The strip has no place in the Dock, so minimizing it rolls it up. */
function minimize(): void {
  const win = [BrowserWindow.getFocusedWindow(), settings, setup].find(
    (one) => one && one !== bar && one.isMinimizable() && one.isVisible(),
  );
  if (win) win.minimize();
  if (bar?.isVisible() && (barMode === 'idle' || barMode === 'done')) closeBar();
}

function drawMenus(): void {
  const own: Electron.MenuItemConstructorOptions[] = [
    { label: 'Open Skyhop', click: () => showBar() },
    { label: 'Home', click: () => openSettings('home') },
    { label: 'History', click: () => openSettings('history') },
    { label: 'Settings', click: () => openSettings('ai') },
    { label: 'Setup', click: openSetup },
    { label: 'Keep the badge on screen', type: 'checkbox', checked: !badge.hidden, click: () => showBadge(badge.hidden) },
  ];
  tray?.setContextMenu(Menu.buildFromTemplate([...own, { type: 'separator' }, { label: 'Quit Skyhop', click: () => app.quit() }]));
  if (process.platform !== 'darwin') return;
  app.dock?.setMenu(Menu.buildFromTemplate(own));
  Menu.setApplicationMenu(
    Menu.buildFromTemplate([
      {
        label: 'Skyhop',
        submenu: [
          ...own,
          { type: 'separator' },
          { role: 'hide', label: 'Hide Skyhop' },
          { type: 'separator' },
          { role: 'quit', label: 'Quit Skyhop' },
        ],
      },
      { role: 'editMenu' },
      // Not Electron's own window menu: macOS adds "Minimise All" to that, which takes the badge and the strip along.
      { label: 'Window', submenu: [{ label: 'Minimize', accelerator: 'Cmd+M', click: minimize }, { role: 'zoom' }, { role: 'close' }] },
    ]),
  );
}

// The bar takes the keyboard, so the user can type a task straight away.
function showBar(label = ''): void {
  if (stage !== 'ready') return setupFirst();
  if (!bar) return;
  const fresh = animated() && !rising && (!bar.isVisible() || Boolean(barLeaving));
  takeOff();
  keepBar();
  placeBar();
  deliver(bar, { type: 'summon', label, fresh });
  barChanged();
  if (process.platform === 'darwin')
    bar.showInactive(); // show() would bring all of Skyhop to the front
  else bar.show();
  bar.moveTop();
  bar.focus();
  void stripFollows().catch((error) => console.error('[dock]', error));
}

/** Before the agent's next keys, or Skyhop would type into its own strip. The strip stays where it is all the while. */
function releaseKeyboard(then: () => void): void {
  if (process.platform === 'darwin') {
    setTimeout(then, stepBack());
    return;
  }
  if (!bar?.isVisible() && !setup) return then();
  // On Windows and Linux only a window that hides lets go of the keyboard, so the strip blinks.
  blinking = true;
  bar?.hide();
  setTimeout(() => {
    if (barMode !== 'idle') bar?.showInactive();
    placeBeacon();
    blinking = false;
    barChanged();
  }, 40);
  setTimeout(then, 180);
}

let up = false;
let cardHeight = ROW;

/** The strip unrolls to the right of the badge and goes where it goes. */
function placeBar(): void {
  if (!bar || bar.isDestroyed() || !beacon || beacon.isDestroyed()) return;
  const at = centreOf(beacon.getBounds());
  if (!dragging) {
    up = growsUp(at, screen.getDisplayNearestPoint({ x: Math.round(at.x), y: Math.round(at.y) }).workArea);
    deliver(bar, { type: 'way', up, still: !animated(), roomy: mayHide && process.platform !== 'linux' });
  }
  const box = stripFrom(at, up, cardHeight);
  bar.setBounds(box);
  if (process.platform !== 'linux') return;
  if (seeThrough) return bar.setShape([{ ...box, x: 0, y: 0 }]);
  // On a plain Linux desktop, cut the window down to the card in it.
  bar.setShape(rounded({ x: STRIP.side, y: STRIP.above, width: STRIP.width, height: cardHeight }, STRIP.round));
}

const ASIDE_MS = 1500;
let asideTimer: NodeJS.Timeout | undefined;

/** Skyhop is about to click where its own strip is: let the click through to the app underneath. */
function stepAside(event: EngineEvent): void {
  if (barMode !== 'working' || !bar?.isVisible()) return;
  const { x, y } = event.args as Record<string, unknown>;
  if (typeof x !== 'number' || typeof y !== 'number') return;
  const { bounds } = screen.getPrimaryDisplay();
  const box = bar.getBounds();
  const [left, top] = [x + bounds.x - box.x, y + bounds.y - box.y];
  if (left < 0 || top < 0 || left > box.width || top > box.height) return;
  bar.setIgnoreMouseEvents(true);
  deliver(bar, { type: 'aside', on: true });
  clearTimeout(asideTimer);
  asideTimer = setTimeout(stepBackIn, ASIDE_MS);
}

function stepBackIn(): void {
  if (asideTimer) deliver(overlay, { type: 'covered' }); // its cursor would show from behind the strip
  clearTimeout(asideTimer);
  asideTimer = undefined;
  if (!bar || bar.isDestroyed()) return;
  bar.setIgnoreMouseEvents(false);
  deliver(bar, { type: 'aside', on: false });
}

function layoutBar(mode: BarMode, height: number): void {
  if (!bar) return;
  if (mode !== barMode) stepBackIn();
  if (mode !== 'idle') risen();
  barMode = mode;
  cardHeight = Math.round(Math.min(Math.max(height, ROW), STRIP.tallest));
  const comes = mode !== 'idle' && !stripOut() && !blinking;
  if (comes) {
    takeOff();
    keepBar();
    deliver(bar, { type: 'enter', fresh: animated() });
  }
  barChanged();
  placeBar();
  // While it works, the strip never takes the keyboard, so the agent's typing still reaches the user's app.
  // Nor does it with a question or an answer: the user may be typing elsewhere, and Enter would press Allow.
  // Until setup is finished only a task shows it, for its Stop and Allow; not the news that the engine gives.
  if (comes && (stage === 'ready' || mode === 'working' || mode === 'confirm')) bar.showInactive();
  if (mode === 'confirm' || mode === 'done') bar.moveTop();
}

type Section = 'home' | 'history' | 'ai';

/** Skyhop's own window: Home, History and the settings. */
function openSettings(page: Section): void {
  if (stage !== 'ready') return setupFirst();
  if (settings) {
    deliver(settings, { type: 'page', page });
    settings.show();
    settings.focus();
    return;
  }
  settings = create(
    {
      width: 1040,
      height: 740,
      minWidth: 760,
      minHeight: 520,
      title: 'Skyhop',
      autoHideMenuBar: true,
      ...(process.platform === 'darwin' ? { titleBarStyle: 'hiddenInset' as const } : {}),
      backgroundColor: nativeTheme.shouldUseDarkColors ? '#262624' : '#fafafa',
    },
    'settings',
  );
  fade(settings);
  if (page !== 'home') settings.webContents.once('did-finish-load', () => deliver(settings, { type: 'page', page }));
  for (const change of ['show', 'hide', 'minimize', 'restore'] as const) settings.on(change as 'show', watchWords);
  settings.on('closed', () => {
    settings = null;
    watchWords();
    if (!bar?.isVisible() && !setup && !quitting) stepBack();
    if (!quitting) engine.send('voice.hush'); // a voice being tried out stops with the window
  });
}

/** What the user gets instead of the strip, the badge or Home before setup is finished. */
function setupFirst(): void {
  if (stage !== 'starting' || setup) openSetup(); // while starting, `welcome` is about to tell what comes first
}

/** Whether setup was finished on this drive. The engine knows too, but its first start can take many seconds. */
function onboarded(): boolean {
  try {
    return JSON.parse(readFileSync(path.join(data, 'config.json'), 'utf8')).onboarded === true;
  } catch {
    return false;
  }
}

function openSetup(): void {
  if (setup) {
    setup.show();
    setup.focus();
    return;
  }
  setup = create(
    {
      width: 940,
      height: 720,
      useContentSize: true,
      ...(process.platform === 'darwin' ? { titleBarStyle: 'hiddenInset' as const } : {}),
      resizable: false,
      maximizable: false,
      fullscreenable: false,
      title: 'Welcome to Skyhop',
      autoHideMenuBar: true,
      backgroundColor: nativeTheme.shouldUseDarkColors ? '#17191c' : '#fafafa',
    },
    'setup',
  );
  fade(setup);
  setup.once('show', () => app.focus({ steal: true })); // a menu bar app doesn't come to the front by itself
  setup.on('closed', () => {
    setup = null;
    if (!bar?.isVisible() && !settings && !quitting) stepBack();
  });
}

/** Everywhere but on macOS the engine knows what is allowed. A Wayland desktop asks the user itself; on Windows Skyhop does. */
async function engineAccess(type: HostRequest): Promise<PermissionState> {
  const linux = process.platform === 'linux';
  const parent = setup && linux ? `x11:${setup.getNativeWindowHandle().readUInt32LE(0).toString(16)}` : ''; // the question opens in front of it
  const request =
    type === 'permissions.ask.screen' ? 'access.screen' : type === 'permissions.ask.shortcut' ? 'access.shortcut' : 'access.get';
  const { system, ...answer } = (await engine.request(request, { parent })) as Pick<PermissionState, 'system' | 'screen' | 'shortcut'>;
  return { needed: Boolean(system), accessibility: answer.screen, restart: false, ...answer, ...(system ? { system } : {}) };
}

/** Opens System Settings with a small panel beside it that holds Skyhop's icon, ready to drag into the list. */
async function guideTo(name: PermissionName): Promise<void> {
  await askFor(name);
  if (process.platform !== 'darwin' || permissions()[name]) return;
  if (guide) {
    guide.show(name);
    return;
  }
  guide = startGuide(name, {
    open: (options) => create(options, 'guide'),
    tell: deliver,
    closed: (finished) => {
      guide = null;
      if (finished && !quitting) openSetup();
    },
  });
}

/** What to show first: setup, the passphrase, or the bar. */
async function welcome(): Promise<void> {
  const { config, locked } = (await engine.request('settings.get')) as Settings;
  nativeTheme.themeSource = config.theme;
  const { screen: sees, accessibility } = process.platform === 'win32' ? await engineAccess('permissions.get') : permissions();
  if (!config.onboarded || locked || !sees || !accessibility) {
    stage = 'setup';
    bar?.hide();
    drawBadge();
    if (!setup) openSetup();
    return;
  }
  stage = 'ready';
  drawBadge();
  if (!bar?.isVisible()) dockClicked(); // starting Skyhop puts it in front too
}

function createTray(): void {
  const mac = process.platform === 'darwin';
  const image = nativeImage.createFromPath(asset(mac ? 'trayTemplate.png' : 'tray.png'));
  tray = new Tray(image);
  tray.setToolTip('Skyhop');
  tray.on('click', () => showBar());
}

// -- engine events --------------------------------------------------------------

/** The macOS engine already reports screen points; scale physical pixels on other platforms. */
function toDip(event: EngineEvent): EngineEvent {
  if (process.platform === 'darwin') return event;
  const scale = screen.getPrimaryDisplay().scaleFactor;
  const args = { ...(event.args as Record<string, unknown>) };
  for (const key of GEOMETRY_KEYS) if (typeof args[key] === 'number') args[key] = (args[key] as number) / scale;
  if (args.geom && typeof args.geom === 'object') {
    const geom = { ...(args.geom as Record<string, unknown>) };
    for (const key of GEOMETRY_KEYS) if (typeof geom[key] === 'number') geom[key] = (geom[key] as number) / scale;
    args.geom = geom;
  }
  return { ...event, args };
}

/** Where the user's pointer is in the overlay's own coordinates; at the nearest edge when on another screen. */
function pointerOnOverlay(): Electron.Point {
  const { bounds } = screen.getPrimaryDisplay();
  const { x, y } = screen.getCursorScreenPoint();
  return {
    x: Math.min(Math.max(x - bounds.x, 0), bounds.width - 1),
    y: Math.min(Math.max(y - bounds.y, 0), bounds.height - 1),
  };
}

function route(event: EngineEvent): void {
  switch (event.type) {
    case 'overlay':
      showOverlay();
      stepAside(toDip(event));
      deliver(overlay, toDip(event));
      return;
    case 'summon':
      deliver(setup, event);
      showBar(String(event.label ?? ''));
      return;
    case 'working':
      // Out of the agent's way while it clicks, and never in front of the app it types into.
      beacon?.setIgnoreMouseEvents(Boolean(event.on));
      hideFromCapture({ starting: false, working: Boolean(event.on) });
      showOverlay();
      if (event.on) {
        settings?.hide(); // a task said out loud, or typed in the strip, is about the user's apps too
        settings?.close();
        dropBeacon();
        if (process.platform === 'darwin' && app.isHidden()) floatAgain();
        stepBack();
      }
      deliver(overlay, event.on ? { ...event, at: pointerOnOverlay() } : event); // its cursor sets off from the user's
      deliver(bar, event);
      deliver(beacon, event);
      return;
    case 'recording':
      hideFromCapture({ listening: Boolean(event.on) });
      watchWords();
      labelBeacon();
      deliver(bar, event);
      deliver(beacon, event);
      deliver(settings, event);
      return;
    case 'microphone':
      deliver(bar, event);
      deliver(beacon, event);
      deliver(settings, event);
      return;
    case 'level':
      deliver(bar, event);
      deliver(beacon, event);
      return;
    case 'ready':
      seeThrough = Boolean(event.see_through);
      if (seeThrough) createOverlay();
      placeBeacon();
      void welcome().catch((error) => console.error(error));
      return;
    case 'desktop': // a see-through window turns solid black when a Linux desktop stops drawing them
      seeThrough = Boolean(event.see_through);
      if (seeThrough) createOverlay();
      else overlay?.destroy();
      placeBeacon();
      return;
    case 'quit': // the user said "Quit Skyhop"
      app.quit();
      return;
    default:
      if (event.type === 'finished') hideFromCapture({ starting: false }); // answered without a task
      deliver(bar, event);
      deliver(settings, event);
      deliver(setup, event);
  }
}

// -- IPC from the windows -------------------------------------------------------

function payload(value: unknown): Payload {
  if (value === undefined) return {};
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('payload must be an object');
  const entries = Object.entries(value);
  if (entries.length > 20) throw new Error('payload has too many fields');
  for (const [, v] of entries) {
    const ok =
      v === null ||
      typeof v === 'boolean' ||
      (typeof v === 'number' && Number.isFinite(v)) ||
      (typeof v === 'string' && v.length <= MAX_TEXT);
    if (!ok) throw new Error('payload values must be short strings, numbers or booleans');
  }
  return value as Payload;
}

function fromApp(event: IpcMainEvent | IpcMainInvokeEvent): boolean {
  return trusted(event.senderFrame?.url);
}

function listen(): void {
  ipcMain.handle(CHANNELS.request, (event, type: unknown, body: unknown) => {
    if (!fromApp(event) || !includes(ENGINE_REQUESTS, type)) throw new Error('not allowed');
    const values = payload(body);
    return engine.request(type, values).then((result) => {
      if (type === 'preference.set' && values.theme) nativeTheme.themeSource = values.theme as Theme; // checked by the engine
      return result;
    });
  });
  ipcMain.handle(CHANNELS.host, async (event, type: unknown) => {
    if (!fromApp(event) || !includes(HOST_REQUESTS, type)) throw new Error('not allowed');
    if (process.platform !== 'darwin' && type !== 'app.restart') return engineAccess(type);
    if (type === 'permissions.ask.screen') await guideTo('screen');
    if (type === 'permissions.ask.accessibility') await guideTo('accessibility');
    if (type === 'app.restart') restart();
    return permissions();
  });
  ipcMain.on(CHANNELS.command, (event, type: unknown, body: unknown) => {
    if (!fromApp(event) || !includes(ENGINE_COMMANDS, type)) return;
    try {
      const values = payload(body);
      if (type === 'task.run') hideFromCapture({ starting: true });
      if (type === 'task.run' && event.sender === settings?.webContents) {
        settings.hide(); // at once: the task is about the user's apps, and the AI must not see this window
        settings.close();
      }
      if (type === 'task.run') releaseKeyboard(() => engine.send(type, values));
      else if (type === 'task.confirm')
        setTimeout(() => engine.send(type, values), stepBack()); // elsewhere the engine hands it back
      else engine.send(type, values);
    } catch (error) {
      console.error(error);
    }
  });
  ipcMain.on(CHANNELS.layout, (event, mode: unknown, height: unknown) => {
    if (!fromApp(event) || event.sender !== bar?.webContents) return;
    if (includes(BAR_MODES, mode) && typeof height === 'number' && Number.isFinite(height)) layoutBar(mode, height);
  });
  ipcMain.on(CHANNELS.ui, (event, action: unknown) => {
    if (!fromApp(event) || !includes(UI_ACTIONS, action)) return;
    if (action === 'bar:show') {
      if (event.sender === setup?.webContents) stage = 'ready'; // the last thing that setup does
      drawBadge();
      showBar();
    }
    if (action === 'bar:hide' && bar?.isVisible()) closeBar();
    if (action === 'bar:toggle') toggleBar();
    if (action === 'beacon:hide') showBadge(false);
    if (action === 'overlay:landing' && event.sender === overlay?.webContents) landingStarted();
    if (event.sender === beacon?.webContents) {
      if (action === 'beacon:press') pressed = screen.getCursorScreenPoint();
      if (action === 'beacon:grab') grabBeacon();
      if (action === 'beacon:drop') dropBeacon();
    }
    if (action === 'home:open') openSettings('home');
    if ((action === 'home:shown' || action === 'home:left') && event.sender === settings?.webContents) {
      homeShown = action === 'home:shown';
      watchWords();
    }
    if (action === 'history:open') openSettings('history');
    if (action === 'settings:open') openSettings('ai');
    if (action === 'settings:close') settings?.close();
    if (action === 'setup:open') openSetup();
    if (action === 'setup:close') setup?.close();
    if (event.sender !== guide?.window.webContents) return;
    if (action === 'guide:drag') dragIcon(event.sender);
    if (action === 'guide:reveal') revealApp();
    if (action === 'guide:close') guide.close();
  });
}

// -- lifecycle -------------------------------------------------------------------

app.on('second-instance', () => (setup ? openSetup() : showBar()));
app.on('activate', dockClicked);
app.on('window-all-closed', () => undefined); // lives in the tray
app.on('before-quit', () => {
  quitting = true;
  guide?.close();
  engine.stop();
});

void app.whenReady().then(() => {
  if (!first) return;
  if (app.isPackaged && !root) {
    dialog.showErrorBox('Skyhop', 'Start Skyhop with windows.bat, linux.sh or mac.sh in its own folder.');
    app.exit(1);
    return;
  }
  void app.dock?.show(); // Info.plist calls Skyhop a menu bar app, because it runs on with no window open
  permissions(); // remembers what was allowed when Skyhop started
  const allowed = new Set(['clipboard-sanitized-write']); // the Copy button in settings
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => callback(allowed.has(permission)));
  session.defaultSession.setPermissionCheckHandler((_wc, permission) => allowed.has(permission));
  listen();
  if (process.platform !== 'linux') createOverlay(); // there, only once the engine says the desktop can show it
  createBar();
  loadBadge();
  createBeacon();
  screen.on('display-metrics-changed', placeBeacon);
  screen.on('display-removed', placeBeacon);
  createTray();
  app.dock?.setIcon(asset('dock.png'));
  drawMenus();
  engine.on('event', route);
  engine.start();
  if (onboarded()) return;
  stage = 'setup';
  openSetup(); // at once: it waits for the engine itself
});
