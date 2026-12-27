// macOS asks the user to approve two things. Skyhop can open the right page and see the answer, nothing more.
import { app, shell, systemPreferences } from 'electron';
import { execFile } from 'node:child_process';
import { root } from './place';
import type { PermissionName, PermissionState } from './shared/ipc';

const PANE = 'x-apple.systempreferences:com.apple.preference.security?Privacy_';
const mac = process.platform === 'darwin';
let atStart: { screen: boolean; accessibility: boolean } | null = null;

let seen = false;

const screenAllowed = () => seen || systemPreferences.getMediaAccessStatus('screen') === 'granted';

export function permissions(): PermissionState {
  if (!mac) return { needed: false, screen: true, accessibility: true, restart: false };
  const screen = screenAllowed();
  const accessibility = systemPreferences.isTrustedAccessibilityClient(false);
  atStart ??= { screen, accessibility };
  return {
    needed: true,
    screen,
    accessibility,
    // Screen access, and hearing Esc and the shortcut, only work from the program's next start.
    restart: (screen && !atStart.screen) || (accessibility && !atStart.accessibility),
  };
}

const BUNDLE_ID = 'local.skyhop.app'; // the same as in setup/build.py

/**
 * macOS ties an approval to one exact build of Skyhop. After an update the old approval still shows as
 * switched on, but no longer counts. Removing it makes macOS list this build afresh. Only Skyhop's own
 * entry is touched, and only while it isn't working, so nothing that works is lost.
 */
function forget(service: 'Accessibility' | 'ScreenCapture'): Promise<void> {
  if (!app.isPackaged) return Promise.resolve();
  return new Promise((done) => execFile('/usr/bin/tccutil', ['reset', service, BUNDLE_ID], { timeout: 5000 }, () => done()));
}

const forgotten = new Set<PermissionName>(); // once per run: a second press must not undo what the user just switched on

/** Opens the right page of System Settings. The guide beside it gives the user Skyhop's icon to drop in the list. */
export async function askFor(name: PermissionName): Promise<void> {
  if (!mac || permissions()[name]) return;
  if (!forgotten.has(name)) {
    forgotten.add(name);
    await forget(name === 'screen' ? 'ScreenCapture' : 'Accessibility');
  }
  await shell.openExternal(`${PANE}${name === 'screen' ? 'ScreenCapture' : 'Accessibility'}`);
}

/** The guide's helper can tell sooner than Electron that screen access has been switched on. */
export function screenSeen(): void {
  seen = true;
}

export function restart(): void {
  const flag = `--skyhop-root=${root}`;
  const args = process.argv.slice(1);
  app.relaunch({ args: !root || args.includes(flag) ? args : [...args, flag] });
  app.quit();
}
