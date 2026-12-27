let electron = require("electron");
// src/shared/ipc.ts
var CHANNELS = {
	request: "engine:request",
	command: "engine:command",
	event: "engine:event",
	layout: "bar:layout",
	ui: "ui:action",
	host: "host:request"
};
// src/preload.ts
electron.contextBridge.exposeInMainWorld("skyhop", {
	request: (type, payload = {}) => electron.ipcRenderer.invoke(CHANNELS.request, type, payload),
	command: (type, payload = {}) => electron.ipcRenderer.send(CHANNELS.command, type, payload),
	layout: (mode, height) => electron.ipcRenderer.send(CHANNELS.layout, mode, height),
	ui: (action) => electron.ipcRenderer.send(CHANNELS.ui, action),
	host: (type) => electron.ipcRenderer.invoke(CHANNELS.host, type),
	onEvent: (callback) => {
		const listener = (_, event) => callback(event);
		electron.ipcRenderer.on(CHANNELS.event, listener);
		return () => electron.ipcRenderer.removeListener(CHANNELS.event, listener);
	}
});
