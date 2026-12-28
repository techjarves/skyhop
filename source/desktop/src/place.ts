// Where Skyhop lives: the folder on the USB drive, and the runtime unpacked for this computer.
import { app } from 'electron';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';

const FLAG = '--skyhop-root=';
const windows = process.platform === 'win32';
const mac = process.platform === 'darwin';

/** The folder with the launchers in it. A copy run from its source folder keeps its data in ~/.skyhop. */
export function rootFrom(argv: readonly string[]): string | null {
  const value = argv.find((arg) => arg.startsWith(FLAG))?.slice(FLAG.length);
  if (!value || !path.isAbsolute(value)) return null;
  return existsSync(path.join(value, 'setup', 'manifest.json')) ? value : null;
}

/** The disk image that is open at `mount`, from what `hdiutil info` prints. */
export function imageAt(mount: string, info: string): string | null {
  let image: string | null = null;
  for (const line of info.split('\n')) {
    if (line.startsWith('====')) image = null;
    else if (line.startsWith('image-path')) image = line.slice(line.indexOf(':') + 1).trim();
    else if (line.endsWith(`\t${mount}`)) return image;
  }
  return null;
}

/** "Quit & Reopen" in System Settings starts Skyhop without its launcher; its disk image still says where it lives. */
function rootFromImage(): string | null {
  if (!mac || !app.isPackaged) return null;
  try {
    const mount = path.resolve(process.resourcesPath, '../../..');
    const image = imageAt(mount, execFileSync('/usr/bin/hdiutil', ['info'], { encoding: 'utf8', timeout: 10_000 }));
    return image && rootFrom([FLAG + path.resolve(image, '../../..')]); // <root>/runtime/<system>/skyhop.dmg
  } catch {
    return null;
  }
}

export const root = rootFrom(process.argv) ?? rootFromImage();
export const system = windows ? 'windows-x64' : mac ? `macos-${process.arch === 'arm64' ? 'arm64' : 'x64'}` : 'linux-x64';
export const data = root ? path.join(root, 'data') : (process.env.SKYHOP_HOME ?? path.join(homedir(), '.skyhop'));

/** Downloaded programs. On Linux they stay on this computer: USB drives there often can't run programs. */
const tools = !root
  ? undefined
  : process.platform === 'linux'
    ? path.join(process.env.XDG_CACHE_HOME ?? path.join(homedir(), '.cache'), 'skyhop', 'tools')
    : path.join(root, 'runtime', system, 'tools');

/**
 * Where Electron keeps its own files, apart for each kind of computer. Its lock is a symbolic link, which exFAT and
 * FAT32 drives can't hold on Linux: there the files stay on this computer.
 */
export const profile =
  tools && process.platform === 'linux' ? path.join(path.dirname(tools), 'profile') : path.join(data, 'windows', system);

export interface EngineCommand {
  file: string;
  args: string[];
  env: NodeJS.ProcessEnv;
}

export function engineCommand(): EngineCommand {
  const env: NodeJS.ProcessEnv = { ...process.env, SKYHOP_HOME: data, SKYHOP_SHELL_PID: String(process.pid) };
  // Python settings from the user's own shell must not reach the bundled one.
  for (const name of Object.keys(env)) if (/^PYTHON/i.test(name)) delete env[name];
  if (root) env.SKYHOP_ROOT = root;
  if (tools) env.SKYHOP_TOOLS = tools;
  env.SKYHOP_SYSTEM = system;
  // Speech is written in the alphabets of these languages only. A computer with none set works in English.
  env.SKYHOP_LANGUAGES = app.getPreferredSystemLanguages().join(',') || 'en';
  if (!app.isPackaged) {
    const repo = path.resolve(app.getAppPath(), '..');
    const python = path.join(repo, '.venv', ...(windows ? ['Scripts', 'python.exe'] : ['bin', 'python']));
    return { file: python, args: ['-X', 'utf8', '-u', '-m', 'skyhop', 'engine'], env };
  }
  // macOS: <image>/Skyhop.app/Contents/Resources; elsewhere: <runtime>/electron/resources
  const runtime = path.resolve(process.resourcesPath, mac ? '../../..' : '../..');
  const bundled = windows ? [path.join(runtime, 'git', 'cmd')] : [path.join(runtime, 'git', 'bin')];
  bundled.push(path.join(runtime, 'node', windows ? '' : 'bin'));
  const own = mac ? ['/opt/homebrew/bin', '/usr/local/bin', path.join(homedir(), '.local', 'bin')] : [];
  const name = Object.keys(env).find((key) => key.toUpperCase() === 'PATH') ?? 'PATH';
  env[name] = [env[name], ...own, ...bundled].filter(Boolean).join(path.delimiter); // the user's own tools come first
  const python = path.join(runtime, 'python', ...(windows ? ['python.exe'] : ['bin', 'python3']));
  return { file: python, args: ['-I', '-B', '-X', 'utf8', '-u', '-m', 'skyhop', 'engine'], env };
}
