// Walks the user through System Settings on a Mac: a small panel under its window holds Skyhop's icon, and
// dropping that in the list is all it takes. It works even when macOS hasn't listed Skyhop by itself.
import {
  app,
  nativeImage,
  screen,
  shell,
  type BrowserWindow,
  type BrowserWindowConstructorOptions,
  type Rectangle,
  type WebContents,
} from 'electron';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { askFor, permissions, screenSeen } from './permissions';
import { beside, readSighting } from './guide-place';
import type { PermissionName } from './shared/ipc';

const SIZE = { width: 480, height: 128 };
const FAREWELL_MS = 1400; // long enough to read "All set"
const GONE_MS = 20_000; // System Settings has been closed or left; the user can press the button again

export interface Guide {
  window: BrowserWindow;
  show(name: PermissionName): void;
  close(): void;
}

interface Host {
  open(options: BrowserWindowConstructorOptions): BrowserWindow;
  tell(win: BrowserWindow, event: Record<string, unknown>): void;
  closed(finished: boolean): void;
}

/** Skyhop.app, or Electron.app when Skyhop runs from its source folder. */
const bundle = () => path.resolve(process.execPath, '../../..');

export function dragIcon(sender: WebContents): void {
  const icon = nativeImage
    .createFromPath(path.join(app.getAppPath(), 'assets', 'icon.png'))
    .resize({ width: 56, height: 56, quality: 'best' });
  sender.startDrag({ file: bundle(), icon });
}

export function revealApp(): void {
  shell.showItemInFolder(bundle());
}

/**
 * Prints where the System Settings window is, a few times a second. Window positions need no permission. Window
 * titles need Screen Recording, so seeing one is how Skyhop learns that it has just been switched on.
 * It ends with Skyhop: printing fails once nobody reads it.
 */
const WATCH = `
ObjC.import('AppKit');
ObjC.import('CoreGraphics');
const out = $.NSFileHandle.fileHandleWithStandardOutput;
function look() {
  const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('com.apple.systempreferences');
  const pid = Number(apps.count) ? apps.objectAtIndex(0).processIdentifier : -1;
  const all = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(1, 0))).filter((w) => w.kCGWindowLayer === 0);
  // Small windows in front are the password and "Quit & Reopen" questions; the panel stays for those.
  const front = all.find((w) => w.kCGWindowBounds.Width >= 500 && w.kCGWindowBounds.Height >= 300);
  if (!front || front.kCGWindowOwnerPID !== pid) return {};
  const b = front.kCGWindowBounds;
  return { x: b.X, y: b.Y, width: b.Width, height: b.Height, titled: Boolean(front.kCGWindowName) };
}
for (;;) {
  out.writeData($(JSON.stringify(look()) + '\\n').dataUsingEncoding($.NSUTF8StringEncoding));
  delay(0.2);
}`;

export function startGuide(first: PermissionName, host: Host): Guide {
  let name = first;
  let finished = false;
  let at: Rectangle | null = null;
  let lastSeen = Date.now();
  const window = host.open({
    ...SIZE,
    type: 'panel', // takes the mouse without bringing Skyhop in front of System Settings
    frame: false,
    transparent: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    acceptFirstMouse: true,
    hasShadow: false,
  });
  window.setAlwaysOnTop(true, 'floating');

  const tell = () => host.tell(window, { type: 'guide', name, finished });
  window.webContents.on('did-finish-load', tell);

  const watcher = spawn('/usr/bin/osascript', ['-l', 'JavaScript', '-e', WATCH], { stdio: ['ignore', 'pipe', 'ignore'] });
  watcher.on('error', (error) => console.error('[guide]', error));
  let rest = '';
  watcher.stdout.setEncoding('utf8').on('data', (text: string) => {
    const lines = (rest + text).split('\n');
    rest = lines.pop() ?? '';
    const sighting = lines.length ? readSighting(lines[lines.length - 1]) : undefined;
    if (!sighting || window.isDestroyed()) return;
    if (sighting.titled) screenSeen();
    if (!sighting.bounds) {
      if (!finished) window.hide();
      return;
    }
    lastSeen = Date.now();
    const place = beside(sighting.bounds, SIZE, screen.getDisplayMatching(sighting.bounds).workArea);
    if (!at || at.x !== place.x || at.y !== place.y) window.setBounds((at = place));
    if (!window.isVisible()) window.showInactive();
  });

  const progress = setInterval(() => {
    if (finished) return;
    const now = permissions();
    if (now[name]) {
      const other: PermissionName = name === 'screen' ? 'accessibility' : 'screen';
      if (now[other]) {
        finished = true;
        tell();
        setTimeout(close, FAREWELL_MS);
      } else {
        show(other);
        void askFor(other);
      }
    } else if (Date.now() - lastSeen > GONE_MS) close();
  }, 500);

  function show(next: PermissionName): void {
    name = next;
    lastSeen = Date.now();
    tell();
  }

  function close(): void {
    if (!window.isDestroyed()) window.destroy();
  }

  window.on('closed', () => {
    clearInterval(progress);
    watcher.kill();
    host.closed(finished);
  });
  return { window, show, close };
}
