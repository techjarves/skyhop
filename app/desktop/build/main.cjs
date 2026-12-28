// \0rolldown/runtime.js
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __copyProps = (to, from, except, desc) => {
	if (from && typeof from === "object" || typeof from === "function") {
		for (let key of __getOwnPropNames(from)) if (!__hasOwnProp.call(to, key) && key !== except) {
			desc = __getOwnPropDesc(from, key);
			__defProp(to, key, {
				get: desc && desc.get && !desc.configurable ? desc.get : () => from[key],
				enumerable: !desc || desc.enumerable
			});
		}
	}
	return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(isNodeMode || !mod || !mod.__esModule || !__hasOwnProp.call(mod, "default") ? __defProp(target, "default", {
	value: mod,
	enumerable: true
}) : target, mod));
let electron = require("electron");
let node_fs = require("node:fs");
let node_path = require("node:path");
let node_url = require("node:url");
let node_child_process = require("node:child_process");
let node_events = require("node:events");
let node_readline = require("node:readline");
let node_os = require("node:os");
node_path = __toESM(node_path);
node_readline = __toESM(node_readline);
// src/beacon-place.ts
var BADGE = 72;
var LABELLED = {
	width: 156,
	height: 112
};
var EDGE = 12;
/** Top right, out of the way of most windows' own buttons. */
var homeOf = (area) => ({
	x: area.x + area.width - EDGE - BADGE / 2,
	y: area.y + EDGE + BADGE / 2
});
/** The window for a badge centred on `at`, always wholly on the screen. */
function boxAround(at, labelled, area) {
	const size = labelled ? LABELLED : {
		width: BADGE,
		height: BADGE
	};
	const clamp = (value, low, room) => Math.round(Math.max(low, Math.min(value, low + room)));
	return {
		...size,
		x: clamp(at.x - size.width / 2, area.x, area.width - size.width),
		y: clamp(at.y - BADGE / 2, area.y, area.height - size.height)
	};
}
var centreOf = (box) => ({
	x: box.x + box.width / 2,
	y: box.y + BADGE / 2
});
/** A box with round corners, as rows of pixels, for desktops that can't show see-through windows. */
function rounded({ x, y, width, height }, radius) {
	const rows = [{
		x,
		y: y + radius,
		width,
		height: height - 2 * radius
	}];
	for (let row = 0; row < radius; row++) {
		const inset = radius - Math.round(Math.sqrt(radius * radius - (radius - row - .5) ** 2));
		const strip = {
			x: x + inset,
			width: width - 2 * inset,
			height: 1
		};
		rows.push({
			...strip,
			y: y + row
		}, {
			...strip,
			y: y + height - 1 - row
		});
	}
	return rows.filter((row) => row.height > 0);
}
/** The badge's outline there; without it the badge would sit in a black box. The sizes match beacon.css. */
function outline(labelled, closable) {
	const middle = (labelled ? LABELLED.width : BADGE) / 2;
	return [
		...rounded({
			x: middle - ROUND,
			y: BADGE / 2 - ROUND,
			width: 2 * ROUND,
			height: 2 * ROUND
		}, ROUND),
		...closable ? rounded({
			x: middle + 7,
			y: 8,
			width: 20,
			height: 20
		}, 10) : [],
		...labelled ? rounded({
			x: middle - 68,
			y: 68,
			width: 136,
			height: 34
		}, 17) : []
	];
}
var ROUND = 22;
var STRIP = {
	width: 300,
	side: 14,
	above: 5,
	below: 10,
	round: ROUND,
	tallest: 380
};
/** Answers and questions grow up from the strip's row where there is no room below it. */
var growsUp = (at, area) => at.y - ROUND + STRIP.tallest > area.y + area.height && at.y > area.y + area.height / 2;
/** How far a badge centred on `x` moves left, once it is open, for the strip to fit beside it. */
var overhang = (x, area) => Math.max(0, Math.round(x - ROUND + STRIP.width + EDGE - (area.x + area.width)));
/** The window for a strip whose card is `height` tall, with the badge centred on `at` as its left end. */
function stripFrom(at, up, height) {
	const { width, side, above, below } = STRIP;
	return {
		width: width + 2 * side,
		height: height + above + below,
		x: Math.round(at.x - ROUND) - side,
		y: Math.round(up ? at.y + ROUND - height : at.y - ROUND) - above
	};
}
/** What was saved last time; anything unusable in it is left out. */
function readSaved(text) {
	try {
		const { x, y, hidden } = JSON.parse(text);
		return {
			at: typeof x === "number" && typeof y === "number" && Number.isFinite(x) && Number.isFinite(y) ? {
				x,
				y
			} : null,
			hidden: hidden === true
		};
	} catch {
		return {
			at: null,
			hidden: false
		};
	}
}
// src/engine.ts
var REQUEST_TIMEOUT_MS = 45e3;
var LONG_TIMEOUT_MS = {
	"settings.get": 18e4,
	"provider.check": 18e4,
	"plan.install": 18e5,
	"plan.login": 33e4,
	"voice.enable": 36e5,
	"access.screen": 18e4,
	"access.shortcut": 18e4
};
var MAX_RESTART_DELAY_MS = 1e4;
var Engine = class extends node_events.EventEmitter {
	command;
	proc = null;
	nextId = 1;
	pending = /* @__PURE__ */ new Map();
	quitting = false;
	restartDelay = 500;
	constructor(command) {
		super();
		this.command = command;
	}
	start() {
		const { file, args, env } = this.command;
		const proc = (0, node_child_process.spawn)(file, args, {
			env,
			windowsHide: true,
			stdio: [
				"pipe",
				"pipe",
				"pipe"
			]
		});
		this.proc = proc;
		node_readline.default.createInterface({ input: proc.stdout }).on("line", (line) => this.receive(line));
		node_readline.default.createInterface({ input: proc.stderr }).on("line", (line) => console.error(`[engine] ${line}`));
		proc.on("error", (error) => this.emit("event", {
			type: "error",
			text: `Could not start the engine: ${error.message}`
		}));
		proc.on("exit", (code) => this.exited(proc, code));
	}
	request(type, payload = {}) {
		const id = this.nextId++;
		return new Promise((resolve, reject) => {
			const timer = setTimeout(() => {
				this.pending.delete(id);
				reject(/* @__PURE__ */ new Error(`The engine did not answer ${type}`));
			}, LONG_TIMEOUT_MS[type] ?? REQUEST_TIMEOUT_MS);
			this.pending.set(id, {
				resolve,
				reject,
				timer
			});
			this.write({
				...payload,
				type,
				id
			});
		});
	}
	send(type, payload = {}) {
		this.write({
			...payload,
			type
		});
	}
	stop() {
		this.quitting = true;
		const proc = this.proc;
		if (!proc) return;
		proc.stdin?.end();
		setTimeout(() => proc.exitCode === null && proc.kill(), 2e3).unref();
	}
	write(message) {
		const stdin = this.proc?.stdin;
		if (!stdin?.writable) {
			this.emit("event", {
				type: "error",
				text: "The engine is not running"
			});
			return;
		}
		stdin.write(JSON.stringify(message) + "\n");
	}
	receive(line) {
		let event;
		try {
			event = JSON.parse(line);
		} catch {
			console.error(`[engine] ${line}`);
			return;
		}
		if (event.type === "ready") this.restartDelay = 500;
		if (event.type !== "reply") {
			this.emit("event", event);
			return;
		}
		const pending = this.pending.get(Number(event.id));
		if (!pending) return;
		this.pending.delete(Number(event.id));
		clearTimeout(pending.timer);
		if (event.ok) pending.resolve(event.result);
		else pending.reject(new Error(String(event.error)));
	}
	exited(proc, code) {
		if (this.proc !== proc) return;
		this.proc = null;
		for (const { reject, timer } of this.pending.values()) {
			clearTimeout(timer);
			reject(/* @__PURE__ */ new Error("The engine stopped"));
		}
		this.pending.clear();
		if (this.quitting) return;
		this.emit("event", {
			type: "error",
			text: `The engine stopped (code ${code}); restarting`
		});
		this.emit("event", {
			type: "working",
			on: false
		});
		setTimeout(() => this.start(), this.restartDelay);
		this.restartDelay = Math.min(this.restartDelay * 2, MAX_RESTART_DELAY_MS);
	}
};
// src/place.ts
var FLAG = "--skyhop-root=";
var windows = process.platform === "win32";
var mac$1 = process.platform === "darwin";
/** The folder with the launchers in it. A copy run from its source folder keeps its data in ~/.skyhop. */
function rootFrom(argv) {
	const value = argv.find((arg) => arg.startsWith(FLAG))?.slice(14);
	if (!value || !node_path.default.isAbsolute(value)) return null;
	return (0, node_fs.existsSync)(node_path.default.join(value, "setup", "manifest.json")) ? value : null;
}
/** The disk image that is open at `mount`, from what `hdiutil info` prints. */
function imageAt(mount, info) {
	let image = null;
	for (const line of info.split("\n")) if (line.startsWith("====")) image = null;
	else if (line.startsWith("image-path")) image = line.slice(line.indexOf(":") + 1).trim();
	else if (line.endsWith(`\t${mount}`)) return image;
	return null;
}
/** "Quit & Reopen" in System Settings starts Skyhop without its launcher; its disk image still says where it lives. */
function rootFromImage() {
	if (!mac$1 || !electron.app.isPackaged) return null;
	try {
		const image = imageAt(node_path.default.resolve(process.resourcesPath, "../../.."), (0, node_child_process.execFileSync)("/usr/bin/hdiutil", ["info"], {
			encoding: "utf8",
			timeout: 1e4
		}));
		return image && rootFrom([FLAG + node_path.default.resolve(image, "../../..")]);
	} catch {
		return null;
	}
}
var root = rootFrom(process.argv) ?? rootFromImage();
var system = windows ? "windows-x64" : mac$1 ? `macos-${process.arch === "arm64" ? "arm64" : "x64"}` : "linux-x64";
var data = root ? node_path.default.join(root, "data") : process.env.SKYHOP_HOME ?? node_path.default.join((0, node_os.homedir)(), ".skyhop");
/** Downloaded programs. On Linux they stay on this computer: USB drives there often can't run programs. */
var tools = !root ? void 0 : process.platform === "linux" ? node_path.default.join(process.env.XDG_CACHE_HOME ?? node_path.default.join((0, node_os.homedir)(), ".cache"), "skyhop", "tools") : node_path.default.join(root, "runtime", system, "tools");
/**
* Where Electron keeps its own files, apart for each kind of computer. Its lock is a symbolic link, which exFAT and
* FAT32 drives can't hold on Linux: there the files stay on this computer.
*/
var profile = tools && process.platform === "linux" ? node_path.default.join(node_path.default.dirname(tools), "profile") : node_path.default.join(data, "windows", system);
function engineCommand() {
	const env = {
		...process.env,
		SKYHOP_HOME: data,
		SKYHOP_SHELL_PID: String(process.pid)
	};
	for (const name of Object.keys(env)) if (/^PYTHON/i.test(name)) delete env[name];
	if (root) env.SKYHOP_ROOT = root;
	if (tools) env.SKYHOP_TOOLS = tools;
	env.SKYHOP_SYSTEM = system;
	env.SKYHOP_LANGUAGES = electron.app.getPreferredSystemLanguages().join(",") || "en";
	if (!electron.app.isPackaged) {
		const repo = node_path.default.resolve(electron.app.getAppPath(), "..");
		return {
			file: node_path.default.join(repo, ".venv", ...windows ? ["Scripts", "python.exe"] : ["bin", "python"]),
			args: [
				"-X",
				"utf8",
				"-u",
				"-m",
				"skyhop",
				"engine"
			],
			env
		};
	}
	const runtime = node_path.default.resolve(process.resourcesPath, mac$1 ? "../../.." : "../..");
	const bundled = windows ? [node_path.default.join(runtime, "git", "cmd")] : [node_path.default.join(runtime, "git", "bin")];
	bundled.push(node_path.default.join(runtime, "node", windows ? "" : "bin"));
	const own = mac$1 ? [
		"/opt/homebrew/bin",
		"/usr/local/bin",
		node_path.default.join((0, node_os.homedir)(), ".local", "bin")
	] : [];
	const name = Object.keys(env).find((key) => key.toUpperCase() === "PATH") ?? "PATH";
	env[name] = [
		env[name],
		...own,
		...bundled
	].filter(Boolean).join(node_path.default.delimiter);
	return {
		file: node_path.default.join(runtime, "python", ...windows ? ["python.exe"] : ["bin", "python3"]),
		args: [
			"-I",
			"-B",
			"-X",
			"utf8",
			"-u",
			"-m",
			"skyhop",
			"engine"
		],
		env
	};
}
// src/permissions.ts
var PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_";
var mac = process.platform === "darwin";
var atStart = null;
var seen = false;
var screenAllowed = () => seen || electron.systemPreferences.getMediaAccessStatus("screen") === "granted";
function permissions() {
	if (!mac) return {
		needed: false,
		screen: true,
		accessibility: true,
		restart: false
	};
	const screen = screenAllowed();
	const accessibility = electron.systemPreferences.isTrustedAccessibilityClient(false);
	atStart ??= {
		screen,
		accessibility
	};
	return {
		needed: true,
		screen,
		accessibility,
		restart: screen && !atStart.screen || accessibility && !atStart.accessibility
	};
}
var BUNDLE_ID = "local.skyhop.app";
/**
* macOS ties an approval to one exact build of Skyhop. After an update the old approval still shows as
* switched on, but no longer counts. Removing it makes macOS list this build afresh. Only Skyhop's own
* entry is touched, and only while it isn't working, so nothing that works is lost.
*/
function forget(service) {
	if (!electron.app.isPackaged) return Promise.resolve();
	return new Promise((done) => (0, node_child_process.execFile)("/usr/bin/tccutil", [
		"reset",
		service,
		BUNDLE_ID
	], { timeout: 5e3 }, () => done()));
}
var forgotten = /* @__PURE__ */ new Set();
/** Opens the right page of System Settings. The guide beside it gives the user Skyhop's icon to drop in the list. */
async function askFor(name) {
	if (!mac || permissions()[name]) return;
	if (!forgotten.has(name)) {
		forgotten.add(name);
		await forget(name === "screen" ? "ScreenCapture" : "Accessibility");
	}
	await electron.shell.openExternal(`${PANE}${name === "screen" ? "ScreenCapture" : "Accessibility"}`);
}
/** The guide's helper can tell sooner than Electron that screen access has been switched on. */
function screenSeen() {
	seen = true;
}
function restart() {
	const flag = `--skyhop-root=${root}`;
	const args = process.argv.slice(1);
	electron.app.relaunch({ args: !root || args.includes(flag) ? args : [...args, flag] });
	electron.app.quit();
}
// src/guide-place.ts
/** One line from the helper; undefined when it can't be read. */
function readSighting(line) {
	try {
		const { x, y, width, height, titled } = JSON.parse(line);
		return {
			bounds: [
				x,
				y,
				width,
				height
			].every((value) => typeof value === "number" && Number.isFinite(value)) ? {
				x: Math.round(x),
				y: Math.round(y),
				width: Math.round(width),
				height: Math.round(height)
			} : null,
			titled: titled === true
		};
	} catch {
		return;
	}
}
var GAP = 10;
/** Centred just under the window, or over its lower edge when there's no room, and always on the screen. */
function beside(win, size, area) {
	const clamp = (value, low, high) => Math.round(Math.max(low, Math.min(value, high)));
	return {
		...size,
		x: clamp(win.x + (win.width - size.width) / 2, area.x, area.x + area.width - size.width),
		y: clamp(win.y + win.height + GAP, area.y, area.y + area.height - size.height)
	};
}
// src/guide.ts
var SIZE = {
	width: 480,
	height: 128
};
var FAREWELL_MS = 1400;
var GONE_MS = 2e4;
/** Skyhop.app, or Electron.app when Skyhop runs from its source folder. */
var bundle = () => node_path.default.resolve(process.execPath, "../../..");
function dragIcon(sender) {
	const icon = electron.nativeImage.createFromPath(node_path.default.join(electron.app.getAppPath(), "assets", "icon.png")).resize({
		width: 56,
		height: 56,
		quality: "best"
	});
	sender.startDrag({
		file: bundle(),
		icon
	});
}
function revealApp() {
	electron.shell.showItemInFolder(bundle());
}
/**
* Prints where the System Settings window is, a few times a second. Window positions need no permission. Window
* titles need Screen Recording, so seeing one is how Skyhop learns that it has just been switched on.
* It ends with Skyhop: printing fails once nobody reads it.
*/
var WATCH = `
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
function startGuide(first, host) {
	let name = first;
	let finished = false;
	let at = null;
	let lastSeen = Date.now();
	const window = host.open({
		...SIZE,
		type: "panel",
		frame: false,
		transparent: true,
		resizable: false,
		minimizable: false,
		maximizable: false,
		fullscreenable: false,
		skipTaskbar: true,
		acceptFirstMouse: true,
		hasShadow: false
	});
	window.setAlwaysOnTop(true, "floating");
	const tell = () => host.tell(window, {
		type: "guide",
		name,
		finished
	});
	window.webContents.on("did-finish-load", tell);
	const watcher = (0, node_child_process.spawn)("/usr/bin/osascript", [
		"-l",
		"JavaScript",
		"-e",
		WATCH
	], { stdio: [
		"ignore",
		"pipe",
		"ignore"
	] });
	watcher.on("error", (error) => console.error("[guide]", error));
	let rest = "";
	watcher.stdout.setEncoding("utf8").on("data", (text) => {
		const lines = (rest + text).split("\n");
		rest = lines.pop() ?? "";
		const sighting = lines.length ? readSighting(lines[lines.length - 1]) : void 0;
		if (!sighting || window.isDestroyed()) return;
		if (sighting.titled) screenSeen();
		if (!sighting.bounds) {
			if (!finished) window.hide();
			return;
		}
		lastSeen = Date.now();
		const place = beside(sighting.bounds, SIZE, electron.screen.getDisplayMatching(sighting.bounds).workArea);
		if (!at || at.x !== place.x || at.y !== place.y) window.setBounds(at = place);
		if (!window.isVisible()) window.showInactive();
	});
	const progress = setInterval(() => {
		if (finished) return;
		const now = permissions();
		if (now[name]) {
			const other = name === "screen" ? "accessibility" : "screen";
			if (now[other]) {
				finished = true;
				tell();
				setTimeout(close, FAREWELL_MS);
			} else {
				show(other);
				askFor(other);
			}
		} else if (Date.now() - lastSeen > GONE_MS) close();
	}, 500);
	function show(next) {
		name = next;
		lastSeen = Date.now();
		tell();
	}
	function close() {
		if (!window.isDestroyed()) window.destroy();
	}
	window.on("closed", () => {
		clearInterval(progress);
		watcher.kill();
		host.closed(finished);
	});
	return {
		window,
		show,
		close
	};
}
// src/shared/ipc.ts
var CHANNELS = {
	request: "engine:request",
	command: "engine:command",
	event: "engine:event",
	layout: "bar:layout",
	ui: "ui:action",
	host: "host:request"
};
var ENGINE_REQUESTS = [
	"hello",
	"settings.get",
	"settings.save",
	"models.list",
	"microphones.list",
	"preference.set",
	"keys.unlock",
	"keys.protect",
	"provider.check",
	"plan.status",
	"plan.install",
	"plan.login",
	"voice.enable",
	"history.list",
	"history.remove",
	"history.clear"
];
var ENGINE_COMMANDS = [
	"task.run",
	"task.stop",
	"task.confirm",
	"chat.new",
	"voice.start",
	"voice.stop",
	"voice.preview",
	"ai.try"
];
var UI_ACTIONS = [
	"bar:show",
	"bar:hide",
	"bar:toggle",
	"home:open",
	"home:shown",
	"home:left",
	"history:open",
	"settings:open",
	"settings:close",
	"setup:open",
	"setup:close",
	"guide:drag",
	"guide:reveal",
	"guide:close",
	"beacon:press",
	"beacon:grab",
	"beacon:drop",
	"beacon:hide",
	"overlay:landing"
];
var HOST_REQUESTS = [
	"permissions.get",
	"permissions.ask.screen",
	"permissions.ask.accessibility",
	"permissions.ask.shortcut",
	"app.restart"
];
var BAR_MODES = [
	"idle",
	"working",
	"confirm",
	"done"
];
var includes = (list, value) => typeof value === "string" && list.includes(value);
// src/main.ts
(0, node_fs.mkdirSync)(profile, {
	recursive: true,
	mode: 448
});
electron.app.setPath("userData", profile);
electron.app.setPath("sessionData", profile);
electron.app.setAppLogsPath(node_path.default.join(data, "logs"));
var first = electron.app.requestSingleInstanceLock();
if (!first) electron.app.quit();
var ROW = 2 * STRIP.round;
var MAX_TEXT = 2e4;
var GEOMETRY_KEYS = [
	"x",
	"y",
	"x2",
	"y2",
	"w",
	"h"
];
/** Until setup is finished, its window is all there is of Skyhop: no strip and no badge. */
var stage = "starting";
var bar = null;
var beacon = null;
var overlay = null;
var settings = null;
var setup = null;
var guide = null;
var tray = null;
var barMode = "idle";
var quitting = false;
var engine = new Engine(engineCommand());
var mayHide = !process.env.SKYHOP_SHOW_IN_CAPTURE;
var asset = (name) => node_path.default.join(electron.app.getAppPath(), "assets", name);
function load(win, page) {
	win.loadFile(node_path.default.join(__dirname, "ui", `${page}.html`));
}
function trusted(url) {
	return Boolean(url?.startsWith((0, node_url.pathToFileURL)(node_path.default.join(__dirname, "ui")).href + "/"));
}
function harden(win) {
	win.webContents.setWindowOpenHandler(({ url }) => {
		if (url.startsWith("https://")) electron.shell.openExternal(url);
		return { action: "deny" };
	});
	win.webContents.on("will-navigate", (event) => event.preventDefault());
}
/** What Electron leaves out for windows that only float over a Mac's screen: native/float.m. */
var native = process.platform === "darwin" ? loadNative() : null;
function loadNative() {
	const module = { exports: {} };
	try {
		process.dlopen(module, asset("float.node"));
		return module.exports;
	} catch (error) {
		console.error("[panel]", error);
		return null;
	}
}
function create(options, page) {
	const win = new electron.BrowserWindow({
		...options,
		show: false,
		icon: asset("icon.png"),
		webPreferences: {
			preload: node_path.default.join(__dirname, "preload.cjs"),
			contextIsolation: true,
			sandbox: true,
			nodeIntegration: false
		}
	});
	harden(win);
	if (options.type === "panel") native?.float(win.getNativeWindowHandle());
	load(win, page);
	win.webContents.on("render-process-gone", (_event, details) => {
		if (details.reason === "clean-exit" || win.isDestroyed()) return;
		console.error(`[${page}] renderer ${details.reason}; reloading`);
		load(win, page);
	});
	if (page !== "settings" && page !== "setup" && page !== "guide") win.on("close", (event) => {
		if (quitting) return;
		event.preventDefault();
		if (page === "bar") win.hide();
	});
	return win;
}
/** A window can be gone between two engine events (closed, or its renderer crashed); skip it then. */
var BAR_LEAVES_MS = 220;
var BADGE_LEAVES_MS = 180;
var BADGE_WAITS_MS = 140;
var SPARE_MS = 40;
/** Not when the user asked their computer for less motion, nor where windows can't be see-through. */
function animated() {
	return seeThrough && !electron.systemPreferences.getAnimationSettings().prefersReducedMotion;
}
/** Fade an ordinary window in and out. Only macOS needs it: Windows and most Linux desktops do it themselves. */
function fade(win) {
	if (process.platform !== "darwin" || !animated()) {
		win.once("ready-to-show", () => win.show());
		return;
	}
	let timer;
	let leaving = false;
	const run = (ms, opacityAt, then) => {
		clearInterval(timer);
		let spent = 0;
		let last = Date.now();
		timer = setInterval(() => {
			if (win.isDestroyed()) return clearInterval(timer);
			spent += Math.min(Date.now() - last, 20);
			last = Date.now();
			const share = Math.min(spent / ms, 1);
			win.setOpacity(opacityAt(share));
			if (share < 1) return;
			clearInterval(timer);
			then?.();
		}, 12);
	};
	win.setOpacity(0);
	win.once("ready-to-show", () => {
		win.show();
		run(200, (share) => 1 - (1 - share) ** 3);
	});
	win.on("close", (event) => {
		if (quitting || leaving || !win.isVisible() || win.isMinimized()) return;
		event.preventDefault();
		leaving = true;
		run(130, (share) => 1 - share, () => win.close());
	});
}
function deliver(win, event) {
	if (win && !win.isDestroyed()) win.webContents.send(CHANNELS.event, event);
}
var FLOATING = {
	frame: false,
	transparent: true,
	resizable: false,
	minimizable: false,
	maximizable: false,
	fullscreenable: false,
	skipTaskbar: true,
	hasShadow: false
};
var PANEL = process.platform === "darwin" ? { type: "panel" } : {};
/** Over every app, on every desktop, and over apps that fill the screen. */
function float(win, level = 0) {
	win.setAlwaysOnTop(true, "screen-saver", level);
	win.setVisibleOnAllWorkspaces(true, {
		visibleOnFullScreen: true,
		skipTransformProcessType: true
	});
}
function createOverlay() {
	if (overlay) return;
	const { bounds } = electron.screen.getPrimaryDisplay();
	overlay = create({
		...bounds,
		...FLOATING,
		...PANEL,
		focusable: false,
		enableLargerThanScreen: true
	}, "overlay");
	overlay.setIgnoreMouseEvents(true);
	float(overlay);
	overlay.on("closed", () => {
		overlay = null;
		if (!quitting && seeThrough) createOverlay();
	});
	hideFromCapture();
}
var OVERLAY_LINGER_MS = 2e4;
var overlayTimer;
var overlayWanted = 0;
/** The overlay covers the whole screen, so it is there only while it has something to show. */
function showOverlay() {
	clearTimeout(overlayTimer);
	raiseOverlay();
	overlayWanted = Date.now() + OVERLAY_LINGER_MS;
	if (!busy.working) overlayTimer = setTimeout(restOverlay, OVERLAY_LINGER_MS);
}
function raiseOverlay() {
	if (!overlay || overlay.isVisible()) return;
	overlay.showInactive();
	hideFromCapture();
}
function restOverlay() {
	if (!busy.working && !landing && !rising && Date.now() >= overlayWanted) overlay?.hide();
}
var busy = {
	starting: false,
	working: false,
	listening: false
};
/** The model must not see Skyhop's own windows in its screenshots. Between tasks, the user's screenshots may show them. */
function hideFromCapture(change = {}) {
	Object.assign(busy, change);
	const on = mayHide && (busy.starting || busy.working || busy.listening);
	for (const win of [
		overlay,
		beacon,
		bar
	]) if (win && !win.isDestroyed()) win.setContentProtection(on);
}
var badgeTimer;
function drawBadge() {
	if (!beacon || beacon.isDestroyed()) return;
	if (stage !== "ready") return beacon.hide();
	if (badge.hidden && !stripOut()) {
		if (badgeTimer || landing || rising) return;
		const away = () => {
			badgeTimer = void 0;
			beacon?.hide();
			makeRoom(false, true);
		};
		if (!beacon.isVisible() || !animated()) return away();
		const wait = barLeaving ? BADGE_WAITS_MS : 0;
		deliver(beacon, {
			type: "leave",
			wait
		});
		badgeTimer = setTimeout(away, wait + BADGE_LEAVES_MS + SPARE_MS);
		return;
	}
	clearTimeout(badgeTimer);
	badgeTimer = void 0;
	if (animated() && !rising) deliver(beacon, {
		type: "arrive",
		fresh: !beacon.isVisible()
	});
	if (!beacon.isVisible()) {
		beacon.showInactive();
		placeBeacon();
	}
}
var PLACE_FILE = node_path.default.join(profile, "badge.json");
var badge = {
	at: null,
	hidden: false
};
var badgeLabelled = false;
var seeThrough = process.platform !== "linux";
var dragging;
var pressed = null;
var follow = () => void 0;
function loadBadge() {
	try {
		badge = readSaved((0, node_fs.readFileSync)(PLACE_FILE, "utf8"));
	} catch {}
}
function saveBadge() {
	try {
		(0, node_fs.writeFileSync)(PLACE_FILE, JSON.stringify({
			...badge.at,
			hidden: badge.hidden
		}));
	} catch (error) {
		console.error("[badge]", error);
	}
}
/** The badge's own close button, and "Keep the badge on screen" in Skyhop's menus. */
function showBadge(on) {
	dropBeacon();
	badge.hidden = !on;
	saveBadge();
	if (!on && barOpen) closeBar();
	drawBadge();
	drawMenus();
}
/** The badge floats over everything. The user can drag it anywhere, and it comes back there next time. */
var room = 0;
var sliding;
function makeRoom(open, atOnce = !animated()) {
	clearInterval(sliding);
	const from = room;
	const to = open ? 1 : 0;
	if (from === to) return;
	const step = (share) => {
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
function placeBeacon() {
	if (!beacon || beacon.isDestroyed()) return;
	const at = badge.at ?? homeOf(electron.screen.getPrimaryDisplay().workArea);
	const { workArea } = electron.screen.getDisplayNearestPoint({
		x: Math.round(at.x),
		y: Math.round(at.y)
	});
	const box = boxAround(at, badgeLabelled, workArea);
	box.x -= Math.round(room * overhang(centreOf(box).x, workArea));
	beacon.setBounds(box);
	placeBar();
	if (process.platform === "linux") beacon.setShape(seeThrough ? [{
		...box,
		x: 0,
		y: 0
	}] : outline(badgeLabelled, barOpen));
}
function grabBeacon() {
	if (!beacon || dragging) return;
	const from = pressed ?? electron.screen.getCursorScreenPoint();
	const start = centreOf(beacon.getBounds());
	follow = () => {
		const now = electron.screen.getCursorScreenPoint();
		badge.at = {
			x: start.x + now.x - from.x,
			y: start.y + now.y - from.y
		};
		placeBeacon();
	};
	dragging = setInterval(follow, 8);
}
function dropBeacon() {
	if (!dragging) return;
	clearInterval(dragging);
	dragging = void 0;
	if (!beacon || beacon.isDestroyed()) return;
	follow();
	badge.at = centreOf(beacon.getBounds());
	saveBadge();
	placeBeacon();
}
/** "Listening", under the badge; the open strip says so itself. */
function labelBeacon() {
	const on = busy.listening && !rising && !bar?.isVisible();
	if (badgeLabelled === on) return;
	badgeLabelled = on;
	deliver(beacon, {
		type: "label",
		on
	});
	placeBeacon();
}
function createBeacon() {
	dropBeacon();
	beacon = create({
		width: 72,
		height: 72,
		...FLOATING,
		...PANEL,
		focusable: false,
		acceptFirstMouse: true
	}, "beacon");
	placeBeacon();
	float(beacon, 1);
	beacon.once("ready-to-show", () => {
		drawBadge();
		pictureBadge().catch((error) => console.error("[dock]", error));
	});
	beacon.on("closed", () => {
		beacon = null;
		if (!quitting) createBeacon();
	});
	hideFromCapture();
}
function createBar() {
	bar = create({
		width: STRIP.width + 2 * STRIP.side,
		height: ROW + STRIP.above + STRIP.below,
		...FLOATING,
		...PANEL,
		acceptFirstMouse: true
	}, "bar");
	float(bar);
	bar.on("closed", () => {
		bar = null;
		if (!quitting) createBar();
	});
	hideFromCapture();
	bar.on("show", () => {
		hideFromCapture();
		watchWords();
		barChanged();
	});
	bar.on("focus", () => beacon?.moveTop());
	bar.on("hide", () => {
		watchWords();
		keepBar();
		risen();
		barChanged();
	});
}
var homeShown = false;
/** What the user says shows in Skyhop's text fields as they say it: only then is it worth writing down so early. */
function watchWords() {
	if (quitting || !busy.listening) return;
	const seen = (win) => Boolean(win && !win.isDestroyed() && win.isVisible() && !win.isMinimized());
	engine.send("voice.watch", { on: seen(bar) || homeShown && seen(settings) });
}
var barOpen = false;
var blinking = false;
var stripOut = () => Boolean(bar && !bar.isDestroyed() && bar.isVisible() && !barLeaving);
/** While the bar is open, the Dock icon shows an arrow (a click puts the bar away) and the badge its close button. */
function barChanged(flown = false) {
	if (blinking) return;
	const out = stripOut();
	const open = out && (barMode === "idle" || barMode === "done");
	drawBadge();
	labelBeacon();
	if (rising) return;
	if (out || !badge.hidden) makeRoom(out);
	if (open === barOpen) return;
	barOpen = open;
	deliver(beacon, {
		type: "bar",
		open,
		busy: out || Boolean(landing),
		flown
	});
	if (process.platform === "linux" && !dragging) placeBeacon();
	if (!landing) drawDock();
}
function drawDock() {
	electron.app.dock?.setIcon(asset(barOpen ? "dock-open.png" : "dock.png"));
}
/**
* Give the keyboard back to the user's app; answers how long that takes. The strip only has to let go of it.
* But a Dock app stays in front after its windows close, and would swallow what the agent types: hiding Skyhop
* brings the user's app forward, and the windows that only float come straight back.
*/
function stepBack() {
	if (process.platform !== "darwin" || !electron.app.isActive()) return 0;
	if (native?.letGo()) return 60;
	electron.app.hide();
	setTimeout(floatAgain, 120);
	return 300;
}
function floatAgain() {
	if (quitting) return;
	if (busy.working) overlay?.showInactive();
	drawBadge();
	if (barMode === "working") bar?.showInactive();
}
var barLeaving;
var afterBar;
/** The bar folds back into the badge, and only then hides. If the badge goes too, both drop into the Dock. */
function putBarAway(then) {
	risen();
	if (!bar?.isVisible() || !animated()) {
		bar?.hide();
		then?.();
		return;
	}
	if (then) afterBar = then;
	if (barLeaving) return;
	const icon = badge.hidden ? dockIcon() : null;
	if (icon) land(icon).catch((error) => console.error("[dock]", error));
	else deliver(bar, { type: "leave" });
	barLeaving = setTimeout(barGone, icon ? LAND_STARTS_MS : 260);
	barChanged();
}
function barGone() {
	const next = afterBar;
	bar?.hide();
	if (landing) landing.after = next;
	else next?.();
}
var LAND_MS = 460;
var LAND_STARTS_MS = 400;
var landing;
var badgePicture;
/** The middle of Skyhop's icon in the Dock, if the overlay reaches from the badge to there. */
function dockIcon() {
	const [x, y, width, height] = native?.dockIcon() ?? [];
	if (!width || !height || !beacon || !overlay || overlay.isDestroyed()) return null;
	const size = Math.min(width, height);
	const { bounds, id } = electron.screen.getPrimaryDisplay();
	const at = {
		x: x < bounds.x + bounds.width / 2 && height < width ? x + width - size / 2 : x + size / 2,
		y: y + size / 2
	};
	if ([at, centreOf(beacon.getBounds())].some((one) => electron.screen.getDisplayNearestPoint({
		x: Math.round(one.x),
		y: Math.round(one.y)
	}).id !== id)) return null;
	const within = (value, low, length) => Math.min(Math.max(value, low), low + length);
	return {
		x: within(at.x, bounds.x, bounds.width),
		y: within(at.y, bounds.y, bounds.height)
	};
}
/** What a window shows, and where that is on the overlay. */
async function picture(win) {
	const image = await win.webContents.capturePage();
	const { x, y } = onOverlay(win.getBounds());
	const { scaleFactor } = electron.screen.getDisplayMatching(win.getBounds());
	const { width, height } = image.getSize();
	return {
		x,
		y,
		width: width / scaleFactor,
		height: height / scaleFactor,
		image: image.isEmpty() ? "" : image.toDataURL()
	};
}
function onOverlay(at) {
	const origin = overlay.getBounds();
	return {
		...at,
		x: at.x - origin.x,
		y: at.y - origin.y
	};
}
/** Resolves once the window shows what it was last told, or soon if it can't. */
async function drawn(win) {
	await Promise.race([win.webContents.executeJavaScript("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))"), new Promise((resolve) => setTimeout(resolve, 60))]);
}
/** Before it has ever been on the screen, for the first way out of the Dock. */
async function pictureBadge() {
	if (!native || !overlay || !beacon || beacon.isVisible()) return;
	deliver(beacon, { type: "pose" });
	await new Promise((resolve) => setTimeout(resolve, 200));
	if (!beacon.isVisible()) badgePicture = await picture(beacon);
}
async function land(to) {
	if (!bar || !beacon || !overlay) return;
	const mine = landing = {};
	deliver(beacon, { type: "pose" });
	raiseOverlay();
	await drawn(beacon);
	const [strip, end] = await Promise.all([picture(bar), picture(beacon)]);
	badgePicture = end;
	if (landing === mine) deliver(overlay, {
		type: "land",
		strip,
		badge: end,
		icon: onOverlay(to),
		ms: LAND_MS
	});
}
/** The overlay has the pictures in place, and sets off with them. */
function landingStarted() {
	if (rising) {
		clearTimeout(rising.end);
		rising.end = setTimeout(risen, LAND_MS);
	}
	if (!landing || landing.end) return;
	landing.end = setTimeout(landed, LAND_MS);
	clearTimeout(barLeaving);
	barGone();
	beacon?.hide();
	deliver(bar, { type: "leave" });
}
function landed() {
	const after = landing?.after;
	landing = void 0;
	drawDock();
	deliver(overlay, {
		type: "land",
		off: true
	});
	restOverlay();
	after?.();
}
/** Skyhop is wanted again before it got there. */
function takeOff() {
	if (!landing) return;
	clearTimeout(landing.end);
	landing = void 0;
	deliver(overlay, {
		type: "land",
		off: true
	});
}
var rising;
/**
* Opened from the Dock with nothing of Skyhop on the screen, it comes out of its icon: the way in, backwards.
* The real windows open meanwhile, unseen, so what the user types right after the click arrives.
*/
function rise() {
	takeOff();
	if (rising || !badge.hidden || !badgePicture || !animated() || !bar || !beacon || bar.isVisible() || beacon.isVisible()) return;
	const icon = dockIcon();
	if (!icon) return;
	rising = { end: setTimeout(risen, 860) };
	for (const win of [bar, beacon]) win.setOpacity(0);
	labelBeacon();
	makeRoom(true, true);
	deliver(beacon, { type: "pose" });
	raiseOverlay();
	electron.app.dock?.setIcon(asset("dock-open.png"));
	const at = onOverlay(beacon.getBounds());
	const x = at.x + (at.width - badgePicture.width) / 2;
	deliver(overlay, {
		type: "rise",
		badge: {
			...badgePicture,
			x,
			y: at.y
		},
		icon: onOverlay(icon),
		ms: LAND_MS
	});
}
/** The badge is on its way; the strip is wanted only for the second half of it. */
async function stripFollows() {
	const mine = rising;
	if (!bar || !mine) return;
	const strip = await picture(bar);
	if (rising === mine) deliver(overlay, {
		type: "rise",
		strip
	});
}
/** The real windows take over from the pictures of them. */
function risen() {
	if (!rising) return;
	clearTimeout(rising.end);
	rising = void 0;
	for (const win of [bar, beacon]) if (win && !win.isDestroyed()) win.setOpacity(1);
	barChanged(true);
	if (!barOpen) drawDock();
	setTimeout(() => {
		if (landing || rising) return;
		deliver(overlay, {
			type: "land",
			off: true
		});
		restOverlay();
	}, 10);
}
/** It is wanted after all, or already gone. */
function keepBar() {
	clearTimeout(barLeaving);
	barLeaving = afterBar = void 0;
}
function closeBar() {
	putBarAway(() => {
		if (!setup && !settings) stepBack();
	});
}
/** A tap on the badge, or on Skyhop in the Dock. */
function toggleBar() {
	if (barMode === "working") stepBack();
	else if (barMode !== "confirm" && bar?.isVisible() && !barLeaving) closeBar();
	else showBar();
}
/** macOS brings an app to the front when its Dock icon is clicked. The strip only floats, so the user's app gets that back. */
function dockClicked() {
	if (setup || stage !== "ready") return setupFirst();
	if (!(barMode === "confirm" || !bar?.isVisible() || Boolean(barLeaving)) || barMode === "working") return toggleBar();
	if (process.platform !== "darwin" || settings || !electron.app.isActive()) {
		rise();
		return toggleBar();
	}
	const open = () => {
		clearTimeout(late);
		electron.app.off("did-resign-active", open);
		floatAgain();
		rise();
		showBar();
	};
	const late = setTimeout(open, 120);
	electron.app.on("did-resign-active", open);
	electron.app.hide();
}
/** The menus of the tray icon and, on a Mac, of the Dock icon and the menu bar. */
/** The strip has no place in the Dock, so minimizing it rolls it up. */
function minimize() {
	const win = [
		electron.BrowserWindow.getFocusedWindow(),
		settings,
		setup
	].find((one) => one && one !== bar && one.isMinimizable() && one.isVisible());
	if (win) win.minimize();
	if (bar?.isVisible() && (barMode === "idle" || barMode === "done")) closeBar();
}
function drawMenus() {
	const own = [
		{
			label: "Open Skyhop",
			click: () => showBar()
		},
		{
			label: "Home",
			click: () => openSettings("home")
		},
		{
			label: "History",
			click: () => openSettings("history")
		},
		{
			label: "Settings",
			click: () => openSettings("ai")
		},
		{
			label: "Setup",
			click: openSetup
		},
		{
			label: "Keep the badge on screen",
			type: "checkbox",
			checked: !badge.hidden,
			click: () => showBadge(badge.hidden)
		}
	];
	tray?.setContextMenu(electron.Menu.buildFromTemplate([
		...own,
		{ type: "separator" },
		{
			label: "Quit Skyhop",
			click: () => electron.app.quit()
		}
	]));
	if (process.platform !== "darwin") return;
	electron.app.dock?.setMenu(electron.Menu.buildFromTemplate(own));
	electron.Menu.setApplicationMenu(electron.Menu.buildFromTemplate([
		{
			label: "Skyhop",
			submenu: [
				...own,
				{ type: "separator" },
				{
					role: "hide",
					label: "Hide Skyhop"
				},
				{ type: "separator" },
				{
					role: "quit",
					label: "Quit Skyhop"
				}
			]
		},
		{ role: "editMenu" },
		{
			label: "Window",
			submenu: [
				{
					label: "Minimize",
					accelerator: "Cmd+M",
					click: minimize
				},
				{ role: "zoom" },
				{ role: "close" }
			]
		}
	]));
}
function showBar(label = "") {
	if (stage !== "ready") return setupFirst();
	if (!bar) return;
	const fresh = animated() && !rising && (!bar.isVisible() || Boolean(barLeaving));
	takeOff();
	keepBar();
	placeBar();
	deliver(bar, {
		type: "summon",
		label,
		fresh
	});
	barChanged();
	if (process.platform === "darwin") bar.showInactive();
	else bar.show();
	bar.moveTop();
	bar.focus();
	stripFollows().catch((error) => console.error("[dock]", error));
}
/** Before the agent's next keys, or Skyhop would type into its own strip. The strip stays where it is all the while. */
function releaseKeyboard(then) {
	if (process.platform === "darwin") {
		setTimeout(then, stepBack());
		return;
	}
	if (!bar?.isVisible() && !setup) return then();
	blinking = true;
	bar?.hide();
	setTimeout(() => {
		if (barMode !== "idle") bar?.showInactive();
		placeBeacon();
		blinking = false;
		barChanged();
	}, 40);
	setTimeout(then, 180);
}
var up = false;
var cardHeight = ROW;
/** The strip unrolls to the right of the badge and goes where it goes. */
function placeBar() {
	if (!bar || bar.isDestroyed() || !beacon || beacon.isDestroyed()) return;
	const at = centreOf(beacon.getBounds());
	if (!dragging) {
		up = growsUp(at, electron.screen.getDisplayNearestPoint({
			x: Math.round(at.x),
			y: Math.round(at.y)
		}).workArea);
		deliver(bar, {
			type: "way",
			up,
			still: !animated(),
			roomy: mayHide && process.platform !== "linux"
		});
	}
	const box = stripFrom(at, up, cardHeight);
	bar.setBounds(box);
	if (process.platform !== "linux") return;
	if (seeThrough) return bar.setShape([{
		...box,
		x: 0,
		y: 0
	}]);
	bar.setShape(rounded({
		x: STRIP.side,
		y: STRIP.above,
		width: STRIP.width,
		height: cardHeight
	}, STRIP.round));
}
var ASIDE_MS = 1500;
var asideTimer;
/** Skyhop is about to click where its own strip is: let the click through to the app underneath. */
function stepAside(event) {
	if (barMode !== "working" || !bar?.isVisible()) return;
	const { x, y } = event.args;
	if (typeof x !== "number" || typeof y !== "number") return;
	const { bounds } = electron.screen.getPrimaryDisplay();
	const box = bar.getBounds();
	const [left, top] = [x + bounds.x - box.x, y + bounds.y - box.y];
	if (left < 0 || top < 0 || left > box.width || top > box.height) return;
	bar.setIgnoreMouseEvents(true);
	deliver(bar, {
		type: "aside",
		on: true
	});
	clearTimeout(asideTimer);
	asideTimer = setTimeout(stepBackIn, ASIDE_MS);
}
function stepBackIn() {
	if (asideTimer) deliver(overlay, { type: "covered" });
	clearTimeout(asideTimer);
	asideTimer = void 0;
	if (!bar || bar.isDestroyed()) return;
	bar.setIgnoreMouseEvents(false);
	deliver(bar, {
		type: "aside",
		on: false
	});
}
function layoutBar(mode, height) {
	if (!bar) return;
	if (mode !== barMode) stepBackIn();
	if (mode !== "idle") risen();
	barMode = mode;
	cardHeight = Math.round(Math.min(Math.max(height, ROW), STRIP.tallest));
	const comes = mode !== "idle" && !stripOut() && !blinking;
	if (comes) {
		takeOff();
		keepBar();
		deliver(bar, {
			type: "enter",
			fresh: animated()
		});
	}
	barChanged();
	placeBar();
	if (comes && (stage === "ready" || mode === "working" || mode === "confirm")) bar.showInactive();
	if (mode === "confirm" || mode === "done") bar.moveTop();
}
/** Skyhop's own window: Home, History and the settings. */
function openSettings(page) {
	if (stage !== "ready") return setupFirst();
	if (settings) {
		deliver(settings, {
			type: "page",
			page
		});
		settings.show();
		settings.focus();
		return;
	}
	settings = create({
		width: 1040,
		height: 740,
		minWidth: 760,
		minHeight: 520,
		title: "Skyhop",
		autoHideMenuBar: true,
		...process.platform === "darwin" ? { titleBarStyle: "hiddenInset" } : {},
		backgroundColor: electron.nativeTheme.shouldUseDarkColors ? "#262624" : "#fafafa"
	}, "settings");
	fade(settings);
	if (page !== "home") settings.webContents.once("did-finish-load", () => deliver(settings, {
		type: "page",
		page
	}));
	for (const change of [
		"show",
		"hide",
		"minimize",
		"restore"
	]) settings.on(change, watchWords);
	settings.on("closed", () => {
		settings = null;
		watchWords();
		if (!bar?.isVisible() && !setup && !quitting) stepBack();
		if (!quitting) engine.send("voice.hush");
	});
}
/** What the user gets instead of the strip, the badge or Home before setup is finished. */
function setupFirst() {
	if (stage !== "starting" || setup) openSetup();
}
/** Whether setup was finished on this drive. The engine knows too, but its first start can take many seconds. */
function onboarded() {
	try {
		return JSON.parse((0, node_fs.readFileSync)(node_path.default.join(data, "config.json"), "utf8")).onboarded === true;
	} catch {
		return false;
	}
}
function openSetup() {
	if (setup) {
		setup.show();
		setup.focus();
		return;
	}
	setup = create({
		width: 940,
		height: 720,
		useContentSize: true,
		...process.platform === "darwin" ? { titleBarStyle: "hiddenInset" } : {},
		resizable: false,
		maximizable: false,
		fullscreenable: false,
		title: "Welcome to Skyhop",
		autoHideMenuBar: true,
		backgroundColor: electron.nativeTheme.shouldUseDarkColors ? "#17191c" : "#fafafa"
	}, "setup");
	fade(setup);
	setup.once("show", () => electron.app.focus({ steal: true }));
	setup.on("closed", () => {
		setup = null;
		if (!bar?.isVisible() && !settings && !quitting) stepBack();
	});
}
/** Everywhere but on macOS the engine knows what is allowed. A Wayland desktop asks the user itself; on Windows Skyhop does. */
async function engineAccess(type) {
	const linux = process.platform === "linux";
	const parent = setup && linux ? `x11:${setup.getNativeWindowHandle().readUInt32LE(0).toString(16)}` : "";
	const request = type === "permissions.ask.screen" ? "access.screen" : type === "permissions.ask.shortcut" ? "access.shortcut" : "access.get";
	const { system, ...answer } = await engine.request(request, { parent });
	return {
		needed: Boolean(system),
		accessibility: answer.screen,
		restart: false,
		...answer,
		...system ? { system } : {}
	};
}
/** Opens System Settings with a small panel beside it that holds Skyhop's icon, ready to drag into the list. */
async function guideTo(name) {
	await askFor(name);
	if (process.platform !== "darwin" || permissions()[name]) return;
	if (guide) {
		guide.show(name);
		return;
	}
	guide = startGuide(name, {
		open: (options) => create(options, "guide"),
		tell: deliver,
		closed: (finished) => {
			guide = null;
			if (finished && !quitting) openSetup();
		}
	});
}
/** What to show first: setup, the passphrase, or the bar. */
async function welcome() {
	const { config, locked } = await engine.request("settings.get");
	electron.nativeTheme.themeSource = config.theme;
	const { screen: sees, accessibility } = process.platform === "win32" ? await engineAccess("permissions.get") : permissions();
	if (!config.onboarded || locked || !sees || !accessibility) {
		stage = "setup";
		bar?.hide();
		drawBadge();
		if (!setup) openSetup();
		return;
	}
	stage = "ready";
	drawBadge();
	if (!bar?.isVisible()) dockClicked();
}
function createTray() {
	const mac = process.platform === "darwin";
	const image = electron.nativeImage.createFromPath(asset(mac ? "trayTemplate.png" : "tray.png"));
	tray = new electron.Tray(image);
	tray.setToolTip("Skyhop");
	tray.on("click", () => showBar());
}
/** The macOS engine already reports screen points; scale physical pixels on other platforms. */
function toDip(event) {
	if (process.platform === "darwin") return event;
	const scale = electron.screen.getPrimaryDisplay().scaleFactor;
	const args = { ...event.args };
	for (const key of GEOMETRY_KEYS) if (typeof args[key] === "number") args[key] = args[key] / scale;
	if (args.geom && typeof args.geom === "object") {
		const geom = { ...args.geom };
		for (const key of GEOMETRY_KEYS) if (typeof geom[key] === "number") geom[key] = geom[key] / scale;
		args.geom = geom;
	}
	return {
		...event,
		args
	};
}
/** Where the user's pointer is in the overlay's own coordinates; at the nearest edge when on another screen. */
function pointerOnOverlay() {
	const { bounds } = electron.screen.getPrimaryDisplay();
	const { x, y } = electron.screen.getCursorScreenPoint();
	return {
		x: Math.min(Math.max(x - bounds.x, 0), bounds.width - 1),
		y: Math.min(Math.max(y - bounds.y, 0), bounds.height - 1)
	};
}
function route(event) {
	switch (event.type) {
		case "overlay":
			showOverlay();
			stepAside(toDip(event));
			deliver(overlay, toDip(event));
			return;
		case "summon":
			deliver(setup, event);
			showBar(String(event.label ?? ""));
			return;
		case "working":
			beacon?.setIgnoreMouseEvents(Boolean(event.on));
			hideFromCapture({
				starting: false,
				working: Boolean(event.on)
			});
			showOverlay();
			if (event.on) {
				settings?.hide();
				settings?.close();
				dropBeacon();
				if (process.platform === "darwin" && electron.app.isHidden()) floatAgain();
				stepBack();
			}
			deliver(overlay, event.on ? {
				...event,
				at: pointerOnOverlay()
			} : event);
			deliver(bar, event);
			deliver(beacon, event);
			return;
		case "recording":
			hideFromCapture({ listening: Boolean(event.on) });
			watchWords();
			labelBeacon();
			deliver(bar, event);
			deliver(beacon, event);
			deliver(settings, event);
			return;
		case "microphone":
			deliver(bar, event);
			deliver(beacon, event);
			deliver(settings, event);
			return;
		case "level":
			deliver(bar, event);
			deliver(beacon, event);
			return;
		case "ready":
			seeThrough = Boolean(event.see_through);
			if (seeThrough) createOverlay();
			placeBeacon();
			welcome().catch((error) => console.error(error));
			return;
		case "desktop":
			seeThrough = Boolean(event.see_through);
			if (seeThrough) createOverlay();
			else overlay?.destroy();
			placeBeacon();
			return;
		case "quit":
			electron.app.quit();
			return;
		default:
			if (event.type === "finished") hideFromCapture({ starting: false });
			deliver(bar, event);
			deliver(settings, event);
			deliver(setup, event);
	}
}
function payload(value) {
	if (value === void 0) return {};
	if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("payload must be an object");
	const entries = Object.entries(value);
	if (entries.length > 20) throw new Error("payload has too many fields");
	for (const [, v] of entries) if (!(v === null || typeof v === "boolean" || typeof v === "number" && Number.isFinite(v) || typeof v === "string" && v.length <= MAX_TEXT)) throw new Error("payload values must be short strings, numbers or booleans");
	return value;
}
function fromApp(event) {
	return trusted(event.senderFrame?.url);
}
function listen() {
	electron.ipcMain.handle(CHANNELS.request, (event, type, body) => {
		if (!fromApp(event) || !includes(ENGINE_REQUESTS, type)) throw new Error("not allowed");
		const values = payload(body);
		return engine.request(type, values).then((result) => {
			if (type === "preference.set" && values.theme) electron.nativeTheme.themeSource = values.theme;
			return result;
		});
	});
	electron.ipcMain.handle(CHANNELS.host, async (event, type) => {
		if (!fromApp(event) || !includes(HOST_REQUESTS, type)) throw new Error("not allowed");
		if (process.platform !== "darwin" && type !== "app.restart") return engineAccess(type);
		if (type === "permissions.ask.screen") await guideTo("screen");
		if (type === "permissions.ask.accessibility") await guideTo("accessibility");
		if (type === "app.restart") restart();
		return permissions();
	});
	electron.ipcMain.on(CHANNELS.command, (event, type, body) => {
		if (!fromApp(event) || !includes(ENGINE_COMMANDS, type)) return;
		try {
			const values = payload(body);
			if (type === "task.run") hideFromCapture({ starting: true });
			if (type === "task.run" && event.sender === settings?.webContents) {
				settings.hide();
				settings.close();
			}
			if (type === "task.run") releaseKeyboard(() => engine.send(type, values));
			else if (type === "task.confirm") setTimeout(() => engine.send(type, values), stepBack());
			else engine.send(type, values);
		} catch (error) {
			console.error(error);
		}
	});
	electron.ipcMain.on(CHANNELS.layout, (event, mode, height) => {
		if (!fromApp(event) || event.sender !== bar?.webContents) return;
		if (includes(BAR_MODES, mode) && typeof height === "number" && Number.isFinite(height)) layoutBar(mode, height);
	});
	electron.ipcMain.on(CHANNELS.ui, (event, action) => {
		if (!fromApp(event) || !includes(UI_ACTIONS, action)) return;
		if (action === "bar:show") {
			if (event.sender === setup?.webContents) stage = "ready";
			drawBadge();
			showBar();
		}
		if (action === "bar:hide" && bar?.isVisible()) closeBar();
		if (action === "bar:toggle") toggleBar();
		if (action === "beacon:hide") showBadge(false);
		if (action === "overlay:landing" && event.sender === overlay?.webContents) landingStarted();
		if (event.sender === beacon?.webContents) {
			if (action === "beacon:press") pressed = electron.screen.getCursorScreenPoint();
			if (action === "beacon:grab") grabBeacon();
			if (action === "beacon:drop") dropBeacon();
		}
		if (action === "home:open") openSettings("home");
		if ((action === "home:shown" || action === "home:left") && event.sender === settings?.webContents) {
			homeShown = action === "home:shown";
			watchWords();
		}
		if (action === "history:open") openSettings("history");
		if (action === "settings:open") openSettings("ai");
		if (action === "settings:close") settings?.close();
		if (action === "setup:open") openSetup();
		if (action === "setup:close") setup?.close();
		if (event.sender !== guide?.window.webContents) return;
		if (action === "guide:drag") dragIcon(event.sender);
		if (action === "guide:reveal") revealApp();
		if (action === "guide:close") guide.close();
	});
}
electron.app.on("second-instance", () => setup ? openSetup() : showBar());
electron.app.on("activate", dockClicked);
electron.app.on("window-all-closed", () => void 0);
electron.app.on("before-quit", () => {
	quitting = true;
	guide?.close();
	engine.stop();
});
electron.app.whenReady().then(() => {
	if (!first) return;
	if (electron.app.isPackaged && !root) {
		electron.dialog.showErrorBox("Skyhop", "Start Skyhop with windows.bat, linux.sh or mac.sh in its own folder.");
		electron.app.exit(1);
		return;
	}
	electron.app.dock?.show();
	permissions();
	const allowed = /* @__PURE__ */ new Set(["clipboard-sanitized-write"]);
	electron.session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => callback(allowed.has(permission)));
	electron.session.defaultSession.setPermissionCheckHandler((_wc, permission) => allowed.has(permission));
	listen();
	if (process.platform !== "linux") createOverlay();
	createBar();
	loadBadge();
	createBeacon();
	electron.screen.on("display-metrics-changed", placeBeacon);
	electron.screen.on("display-removed", placeBeacon);
	createTray();
	electron.app.dock?.setIcon(asset("dock.png"));
	drawMenus();
	engine.on("event", route);
	engine.start();
	if (onboarded()) return;
	stage = "setup";
	openSetup();
});
