// The decisions behind the setup window, apart from the page so they can be tested.
import type { PermissionState, Settings } from '../shared/ipc';

export type Step = 'unlock' | 'model' | 'permissions' | 'tour' | 'voice' | 'try';

/** Only the screens this user still needs, on this computer. */
export function stepsFor(
  settings: Pick<Settings, 'locked'> & { config: { onboarded: boolean; voice: boolean } },
  grants: PermissionState,
): Step[] {
  const steps: Step[] = settings.locked ? ['unlock'] : [];
  if (!settings.config.onboarded || !settings.locked) steps.push('model');
  if (grants.needed && (!settings.locked || !settings.config.onboarded || !(grants.screen && grants.accessibility)))
    steps.push('permissions');
  if (!settings.config.onboarded || !settings.locked) steps.push('tour', ...(settings.config.voice ? [] : ['voice' as const]), 'try');
  return steps;
}

/** How far a download is, in words. The speed is over the last few seconds, so it follows the connection. */
export function downloadWords(done: number, total: number, perSecond: number): string {
  const size = `${Math.round(done / 1e6)} of ${Math.round(total / 1e6)} MB`;
  if (done >= total) return size;
  if (perSecond < 20_000) return `${size}. Waiting for the internet…`;
  const seconds = (total - done) / perSecond;
  const left =
    seconds < 50 ? 'less than a minute left' : seconds < 3570 ? `about ${Math.round(seconds / 60)} min left` : 'over an hour left';
  return `${size} at ${(perSecond / 1e6).toFixed(1)} MB/s, ${left}`;
}

export const nextStep = (steps: Step[], step: Step): Step | undefined => steps[steps.indexOf(step) + 1];

export const keyLabel = (saved: boolean, optional: boolean): string =>
  saved ? 'Saved on this drive' : optional ? 'Leave empty if it needs none' : 'Paste your key';

/** A plain http address, other than this computer: keys and screenshots would travel unencrypted. */
export function insecure(address: string): boolean {
  try {
    const url = new URL(address.trim());
    return url.protocol === 'http:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  } catch {
    return false;
  }
}

/** A shortcut in the engine's form, <ctrl>+<alt>+o, as the keys are called on this computer. */
export function keyWords(value: string, mac: boolean): string {
  const names: Record<string, string> = mac ? { alt: 'Option', cmd: 'Cmd' } : { cmd: 'Win' };
  return value
    .split('+')
    .map((part) => part.replace(/[<>]/g, ''))
    .map((part) => names[part] ?? part.charAt(0).toUpperCase() + part.slice(1))
    .join(' + ');
}

/** An error from another process, without the plumbing around it. */
export const plain = (error: unknown): string =>
  String((error as Error)?.message ?? error).replace(/^Error invoking remote method '[^']+': (?:Error: )?/, '');
