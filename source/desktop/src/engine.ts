// Runs the Python engine and speaks its JSON-lines protocol.
import { spawn, type ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import readline from 'node:readline';
import type { EngineCommand } from './place';
import type { EngineEvent, Payload } from './shared/ipc';

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}

const REQUEST_TIMEOUT_MS = 45_000;
// These wait for a download, a slow model, the user signing in, or the engine's first start from a slow drive.
const LONG_TIMEOUT_MS: Record<string, number> = { 'settings.get': 180_000, 'provider.check': 180_000, 'plan.install': 1_800_000, 'plan.login': 330_000, 'voice.enable': 3_600_000, 'access.screen': 180_000, 'access.shortcut': 180_000 };
const MAX_RESTART_DELAY_MS = 10_000;

export class Engine extends EventEmitter<{ event: [EngineEvent] }> {
  private proc: ChildProcess | null = null;
  private nextId = 1;
  private pending = new Map<number, Pending>();
  private quitting = false;
  private restartDelay = 500;

  constructor(private readonly command: EngineCommand) {
    super();
  }

  start(): void {
    const { file, args, env } = this.command;
    const proc = spawn(file, args, { env, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
    this.proc = proc;
    readline.createInterface({ input: proc.stdout! }).on('line', (line) => this.receive(line));
    readline.createInterface({ input: proc.stderr! }).on('line', (line) => console.error(`[engine] ${line}`));
    proc.on('error', (error) => this.emit('event', { type: 'error', text: `Could not start the engine: ${error.message}` }));
    proc.on('exit', (code) => this.exited(proc, code));
  }

  request(type: string, payload: Payload = {}): Promise<unknown> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`The engine did not answer ${type}`));
      }, LONG_TIMEOUT_MS[type] ?? REQUEST_TIMEOUT_MS);
      this.pending.set(id, { resolve, reject, timer });
      this.write({ ...payload, type, id });
    });
  }

  send(type: string, payload: Payload = {}): void {
    this.write({ ...payload, type });
  }

  stop(): void {
    this.quitting = true;
    const proc = this.proc;
    if (!proc) return;
    proc.stdin?.end(); // the engine exits when its input closes
    setTimeout(() => proc.exitCode === null && proc.kill(), 2000).unref();
  }

  private write(message: Record<string, unknown>): void {
    const stdin = this.proc?.stdin;
    if (!stdin?.writable) {
      this.emit('event', { type: 'error', text: 'The engine is not running' });
      return;
    }
    stdin.write(JSON.stringify(message) + '\n');
  }

  private receive(line: string): void {
    let event: EngineEvent;
    try {
      event = JSON.parse(line);
    } catch {
      console.error(`[engine] ${line}`);
      return;
    }
    if (event.type === 'ready') this.restartDelay = 500;
    if (event.type !== 'reply') {
      this.emit('event', event);
      return;
    }
    const pending = this.pending.get(Number(event.id));
    if (!pending) return;
    this.pending.delete(Number(event.id));
    clearTimeout(pending.timer);
    if (event.ok) pending.resolve(event.result);
    else pending.reject(new Error(String(event.error)));
  }

  private exited(proc: ChildProcess, code: number | null): void {
    if (this.proc !== proc) return;
    this.proc = null;
    for (const { reject, timer } of this.pending.values()) {
      clearTimeout(timer);
      reject(new Error('The engine stopped'));
    }
    this.pending.clear();
    if (this.quitting) return;
    this.emit('event', { type: 'error', text: `The engine stopped (code ${code}); restarting` });
    this.emit('event', { type: 'working', on: false });
    setTimeout(() => this.start(), this.restartDelay);
    this.restartDelay = Math.min(this.restartDelay * 2, MAX_RESTART_DELAY_MS);
  }
}
