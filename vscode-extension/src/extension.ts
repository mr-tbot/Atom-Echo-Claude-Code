// Atom Echo Claude Link — VSCode side.
// Connects to the local atomecho daemon, reacts to device button events by
// triggering Claude Code voice mode (Ctrl+D into its terminal, or a command),
// and surfaces device/stream state in the status bar.
import * as vscode from "vscode";
import * as cp from "child_process";
import WebSocket from "ws";

let out: vscode.OutputChannel;
let statusItem: vscode.StatusBarItem;
let ws: WebSocket | undefined;
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
let daemonProc: cp.ChildProcess | undefined;
let daemonSpawnAttempted = false;
let deviceConnected = false;
let streaming = false;
let wsConnected = false;
let disposed = false;

function cfg() {
  return vscode.workspace.getConfiguration("atomEcho");
}

function daemonHttp(): string {
  return cfg().get<string>("daemonUrl", "http://127.0.0.1:17846").replace(/\/$/, "");
}

function daemonWsUrl(): string {
  return daemonHttp().replace(/^http/, "ws") + "/ws";
}

function authHeaders(): Record<string, string> {
  const h: Record<string, string> = { "X-AtomEcho": "1" };
  const token = cfg().get<string>("apiToken", "");
  if (token) h["X-AtomEcho-Token"] = token;
  return h;
}

function log(msg: string) {
  out.appendLine(`[${new Date().toISOString()}] ${msg}`);
}

// ---------------- status bar ----------------

function updateStatus() {
  if (!cfg().get<boolean>("statusBar", true)) {
    statusItem.hide();
    return;
  }
  statusItem.show();
  statusItem.command = "atomEcho.menu";
  if (!wsConnected) {
    statusItem.text = "$(debug-disconnect) Echo";
    statusItem.tooltip = "Atom Echo: daemon not connected — click for menu";
    statusItem.backgroundColor = undefined;
    statusItem.color = new vscode.ThemeColor("disabledForeground");
  } else if (!deviceConnected) {
    statusItem.text = "$(circle-slash) Echo";
    statusItem.tooltip = "Atom Echo: daemon up, device offline";
    statusItem.backgroundColor = undefined;
    statusItem.color = undefined;
  } else if (streaming) {
    statusItem.text = "$(record) Echo LIVE";
    statusItem.tooltip = "Atom Echo: mic streaming — press button or click to stop";
    statusItem.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
    statusItem.color = undefined;
  } else {
    statusItem.text = "$(unmute) Echo";
    statusItem.tooltip = "Atom Echo: device ready — press button to talk";
    statusItem.backgroundColor = undefined;
    statusItem.color = undefined;
  }
}

// ---------------- claude terminal helpers ----------------

async function findClaudeTerminal(): Promise<vscode.Terminal | undefined> {
  const byName = vscode.window.terminals.find((t) =>
    /claude/i.test(t.name)
  );
  return byName;
}

async function focusClaudeTerminalAndSend(seq: string) {
  // Prefer the Claude Code extension's own opener — it creates or focuses its terminal.
  let term = await findClaudeTerminal();
  if (!term) {
    try {
      await vscode.commands.executeCommand("claude-vscode.terminal.open");
      await new Promise((r) => setTimeout(r, 400));
      // strictly claude-named terminals — sending \u0004 (EOF) to a random shell kills it
      term = await findClaudeTerminal();
    } catch {
      // extension not installed / not terminal mode
    }
  }
  if (!term) {
    log("no Claude terminal found — cannot send sequence");
    vscode.window.setStatusBarMessage("Atom Echo: no Claude Code terminal found", 3000);
    return;
  }
  term.show(false); // focus so voice input lands in the right place
  await new Promise((r) => setTimeout(r, 120));
  // sendSequence targets the active terminal
  await vscode.commands.executeCommand("workbench.action.terminal.sendSequence", {
    text: seq,
  });
  log(`sent sequence ${JSON.stringify(seq)} to terminal '${term.name}'`);
}

// Claude Code's voice mode is an internal command (registered at runtime, not in
// its package.json): claude-vscode.toggleDictation. Emulating the Ctrl+D keybinding
// means executing that command with the Claude panel focused — NOT typing 0x04 into
// a terminal.
const CLAUDE_DICTATION_COMMAND = "claude-vscode.toggleDictation";

async function execDictation(commandId: string): Promise<boolean> {
  try {
    // focus the Claude Code input first so dictation lands in it
    await vscode.commands.executeCommand("claude-vscode.focus");
    await new Promise((r) => setTimeout(r, 150));
  } catch {
    // panel may already be focused or focus command unavailable — try anyway
  }
  try {
    await vscode.commands.executeCommand(commandId);
    log(`executed ${commandId}`);
    return true;
  } catch (e) {
    log(`${commandId} failed: ${e}`);
    return false;
  }
}

async function triggerVoice() {
  const action = cfg().get<string>("trigger.action", "auto");
  const commandId =
    cfg().get<string>("trigger.commandId", "") || CLAUDE_DICTATION_COMMAND;
  if (action === "none") return;
  if (action === "terminalCtrlD") {
    await focusClaudeTerminalAndSend("\u0004");
    return;
  }
  if (action === "command") {
    await execDictation(commandId);
    return;
  }
  // auto: dictation command first (panel voice mode), terminal Ctrl+D as fallback
  if (await execDictation(commandId)) return;
  if (usesClaudeTerminal()) {
    log("falling back to terminal Ctrl+D");
    await focusClaudeTerminalAndSend("\u0004");
  } else {
    vscode.window.showWarningMessage(
      "Atom Echo: could not trigger Claude Code voice mode — is the Claude Code extension installed?"
    );
  }
}

function usesClaudeTerminal(): boolean {
  // claude-vscode's "useTerminal" mode, or any terminal named like claude exists
  const useTerminal = vscode.workspace
    .getConfiguration("claudeCode")
    .get<boolean>("useTerminal", false);
  return useTerminal || vscode.window.terminals.some((t) => /claude/i.test(t.name));
}

async function triggerLongPress() {
  const mode = cfg().get<string>("trigger.longPress", "send");
  if (mode === "none") return;
  if (mode === "command") {
    const id = cfg().get<string>("trigger.longPressCommandId", "");
    if (id) {
      try {
        await vscode.commands.executeCommand(id);
      } catch (e) {
        log(`longpress command failed: ${e}`);
      }
    }
    return;
  }
  if (mode === "escape") {
    await focusClaudeTerminalAndSend("\u001b"); // interrupt Claude
    return;
  }
  // "send": stop dictation (if the mic was live) and focus the Claude input —
  // the daemon presses Enter after trigger.send_delay_ms to submit the prompt
  if (streaming) {
    try {
      await vscode.commands.executeCommand(CLAUDE_DICTATION_COMMAND);
      log("dictation stopped for send");
    } catch (e) {
      log(`dictation stop failed: ${e}`);
    }
  }
  try {
    await vscode.commands.executeCommand("claude-vscode.focus");
  } catch {}
  log("prompt focused — daemon will press Enter");
}

// Triple press: start over. Stop dictation (while the daemon still reports the
// mic as live) and focus the Claude input — the daemon then sends ctrl+a backspace
// to clear it once the transcript has finalized.
async function triggerWipe() {
  if (streaming) {
    try {
      await vscode.commands.executeCommand(CLAUDE_DICTATION_COMMAND);
      log("dictation stopped for wipe");
    } catch (e) {
      log(`dictation stop failed: ${e}`);
    }
  }
  try {
    await vscode.commands.executeCommand("claude-vscode.focus");
  } catch {}
  log("input focused — daemon will clear it");
  vscode.window.setStatusBarMessage("$(clear-all) Atom Echo: input wiped — go again", 2500);
}

// ---------------- daemon connection ----------------

function scheduleReconnect(delayMs: number) {
  if (disposed || !cfg().get<boolean>("autoConnect", true)) return;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(() => connect(), delayMs);
}

async function daemonReachable(): Promise<boolean> {
  try {
    const res = await fetch(daemonHttp() + "/status", {
      headers: authHeaders(),
      signal: AbortSignal.timeout(1500),
    });
    return res.ok;
  } catch {
    return false;
  }
}

function spawnDaemon() {
  if (daemonProc && daemonProc.exitCode === null) return;
  const command = cfg().get<string>("daemonCommand", "atomecho");
  log(`spawning daemon: ${command} run`);
  try {
    daemonProc =
      process.platform === "win32"
        ? cp.spawn(`"${command}" run`, [], { shell: true })
        : cp.spawn(command, ["run"]);
    daemonProc.stdout?.on("data", (d) => out.append(`[daemon] ${d}`));
    daemonProc.stderr?.on("data", (d) => out.append(`[daemon] ${d}`));
    daemonProc.on("exit", (code) => {
      log(`daemon exited (${code})`);
      daemonProc = undefined;
    });
    daemonProc.on("error", (e) => {
      log(`daemon spawn failed: ${e.message} — set atomEcho.daemonCommand`);
      daemonProc = undefined;
    });
  } catch (e) {
    log(`daemon spawn threw: ${e}`);
  }
}

let connectGen = 0;

async function connect() {
  if (disposed) return;
  const gen = ++connectGen;
  if (ws) {
    try {
      ws.close();
    } catch {}
    ws = undefined;
  }
  if (!(await daemonReachable())) {
    if (disposed || gen !== connectGen) return;
    if (cfg().get<boolean>("autoStartDaemon", true) && !daemonSpawnAttempted) {
      // transient hiccups must not spawn a duplicate daemon — re-verify first
      await new Promise((r) => setTimeout(r, 800));
      if (disposed || gen !== connectGen) return;
      if (await daemonReachable()) {
        scheduleReconnect(500);
        return;
      }
      daemonSpawnAttempted = true;
      spawnDaemon();
      scheduleReconnect(2500);
      return;
    }
    scheduleReconnect(5000);
    return;
  }
  if (disposed || gen !== connectGen) return;
  const url = daemonWsUrl();
  log(`connecting ${url}`);
  const sock = new WebSocket(url, { headers: authHeaders() });
  ws = sock;
  sock.on("open", () => {
    if (ws !== sock) { sock.close(); return; }
    wsConnected = true;
    daemonSpawnAttempted = false;
    log("daemon connected");
    sendClientHello();
    sendFocusState();
    updateStatus();
  });
  sock.on("message", (data) => {
    if (ws !== sock) return; // superseded socket must not double-handle events
    try {
      const m = JSON.parse(data.toString());
      handleDaemonEvent(m);
    } catch {}
  });
  sock.on("close", () => {
    if (ws === sock) {
      wsConnected = false;
      deviceConnected = false;
      streaming = false;
      updateStatus();
      log("daemon connection closed");
      scheduleReconnect(4000);
    }
  });
  sock.on("error", (e) => {
    log(`ws error: ${e.message}`);
  });
}

function windowName(): string {
  return (
    vscode.workspace.name ||
    vscode.workspace.workspaceFolders?.[0]?.name ||
    "window"
  );
}

function sendFocusState() {
  try {
    ws?.send(JSON.stringify({ t: "focus", focused: vscode.window.state.focused }));
  } catch {}
}

function sendClientHello() {
  try {
    ws?.send(JSON.stringify({ t: "client_hello", name: windowName() }));
  } catch {}
}

function handleDaemonEvent(m: { t: string; [k: string]: unknown }) {
  switch (m.t) {
    case "button":
      // status only — the daemon routes a separate "trigger" to exactly one window
      break;
    case "trigger":
      if (m.event === "press") {
        void triggerVoice();
      } else if (m.event === "longpress") {
        void triggerLongPress();
      } else if (m.event === "triplepress") {
        void triggerWipe();
      }
      break;
    case "device":
      deviceConnected = Boolean(m.connected);
      updateStatus();
      break;
    case "stream":
      streaming = Boolean(m.on);
      updateStatus();
      break;
    case "event_played":
      log(`event: ${m.name}`);
      break;
    case "window":
      log(`button target window -> ${m.name}`);
      if (m.name === windowName()) {
        vscode.window.setStatusBarMessage("$(record-keys) Atom Echo targets THIS window", 2500);
      }
      break;
  }
}

// ---------------- commands ----------------

async function apiPost(path: string, body?: unknown): Promise<unknown> {
  const res = await fetch(daemonHttp() + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(15000),
  });
  return res.json();
}

async function menu() {
  const items: (vscode.QuickPickItem & { act: () => Promise<void> | void })[] = [
    {
      label: streaming ? "$(mic-off) Stop voice streaming" : "$(mic) Start voice streaming",
      act: async () => void (await apiPost("/voice/toggle")),
    },
    { label: "$(bell) Test chime", act: () => testChime() },
    { label: "$(plug) Reconnect to daemon", act: () => void connect() },
    { label: "$(terminal) Start daemon", act: () => spawnDaemon() },
    { label: "$(output) Show logs", act: () => out.show() },
    { label: "$(settings-gear) Daemon settings (all options)", act: () => daemonSettings() },
    { label: "$(broadcast) Provision device (USB)", act: () => provisionDevice() },
    {
      label: "$(gear) Extension settings",
      act: () =>
        void vscode.commands.executeCommand(
          "workbench.action.openSettings",
          "atomEcho"
        ),
    },
  ];
  const pick = await vscode.window.showQuickPick(items, {
    title: `Atom Echo — daemon ${wsConnected ? "up" : "down"}, device ${
      deviceConnected ? "connected" : "offline"
    }`,
  });
  if (pick) await pick.act();
}

async function testChime() {
  try {
    const res = await fetch(daemonHttp() + "/chime", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ name: "complete" }),
      signal: AbortSignal.timeout(3000),
    });
    const body = (await res.json()) as { ok: boolean };
    if (!body.ok) {
      vscode.window.showWarningMessage("Atom Echo: chime not sent (device offline?)");
    }
  } catch (e) {
    vscode.window.showErrorMessage(`Atom Echo: daemon unreachable (${e})`);
  }
}

async function openDaemonConfig() {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const base =
    process.platform === "win32"
      ? `${process.env.APPDATA || home + "\\AppData\\Roaming"}\\atom-echo-claude`
      : `${process.env.XDG_CONFIG_HOME || home + "/.config"}/atom-echo-claude`;
  const uri = vscode.Uri.file(`${base}/config.toml`);
  try {
    await vscode.window.showTextDocument(uri);
  } catch {
    vscode.window.showWarningMessage(
      `Atom Echo: no config at ${uri.fsPath} — run the daemon once to create it`
    );
  }
}

// ---------------- daemon config editor ----------------

async function apiGet(path: string): Promise<unknown> {
  const res = await fetch(daemonHttp() + path, {
    headers: authHeaders(),
    signal: AbortSignal.timeout(3000),
  });
  return res.json();
}

async function apiPut(path: string, body: unknown): Promise<unknown> {
  const res = await fetch(daemonHttp() + path, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(3000),
  });
  return res.json();
}

// Flat quick-pick editor over the daemon's GET/PUT /config — every option,
// including custom key combos and remote-access settings, editable in-place.
async function daemonSettings() {
  let config: Record<string, Record<string, unknown>>;
  try {
    config = (await apiGet("/config")) as Record<string, Record<string, unknown>>;
  } catch (e) {
    vscode.window.showErrorMessage(`Atom Echo: daemon unreachable (${e})`);
    return;
  }
  for (;;) {
    const items: (vscode.QuickPickItem & { section?: string; key?: string })[] = [];
    for (const [section, values] of Object.entries(config)) {
      items.push({ label: section.toUpperCase(), kind: vscode.QuickPickItemKind.Separator });
      for (const [key, value] of Object.entries(values)) {
        const secret = /token|psk|pass/.test(key) && value;
        items.push({
          label: `${section}.${key}`,
          description: secret ? "••••••" : JSON.stringify(value),
          section,
          key,
        });
      }
    }
    const pick = await vscode.window.showQuickPick(items, {
      title: "Atom Echo — Daemon Settings (Enter to edit, Esc to close)",
      placeHolder: "network.api_bind = 0.0.0.0 enables remote VSCode; actions.* = custom key combos",
    });
    if (!pick || !pick.section || !pick.key) return;
    const cur = config[pick.section][pick.key];
    const input = await vscode.window.showInputBox({
      title: `${pick.section}.${pick.key}`,
      value: typeof cur === "string" ? cur : JSON.stringify(cur),
      prompt: typeof cur === "boolean" ? "true / false" : undefined,
    });
    if (input === undefined) continue;
    let value: unknown = input;
    if (typeof cur === "boolean") value = input.trim().toLowerCase() === "true";
    else if (typeof cur === "number") value = Number(input);
    try {
      const res = (await apiPut("/config", { [pick.section]: { [pick.key]: value } })) as {
        ok: boolean;
        restart_required?: string[];
        config: Record<string, Record<string, unknown>>;
      };
      config = res.config;
      if (res.restart_required?.length) {
        vscode.window.showInformationMessage(
          `Atom Echo: saved — restart the daemon to apply [${res.restart_required.join(", ")}]`
        );
      }
    } catch (e) {
      vscode.window.showErrorMessage(`Atom Echo: save failed (${e})`);
    }
  }
}

// Guided USB provisioning — device must be plugged into the daemon's machine.
async function provisionDevice() {
  const ssid = await vscode.window.showInputBox({
    title: "Atom Echo Provisioning (1/4) — WiFi SSID",
    prompt: "Network the Atom Echo should join (2.4 GHz)",
  });
  if (!ssid) return;
  const psk = await vscode.window.showInputBox({
    title: "Atom Echo Provisioning (2/4) — WiFi password",
    password: true,
  });
  if (psk === undefined) return;
  const host = await vscode.window.showInputBox({
    title: "Atom Echo Provisioning (3/4) — daemon host IP (fallback)",
    prompt: "Static IP of the machine running the daemon; empty = mDNS discovery only",
    value: "",
  });
  if (host === undefined) return;
  const vol = await vscode.window.showInputBox({
    title: "Atom Echo Provisioning (4/4) — chime volume 0.0–1.0",
    value: "0.7",
  });
  if (vol === undefined) return;
  const body: Record<string, unknown> = { ssid, psk, vol: Number(vol) || 0.7 };
  if (host) body.host = host;
  try {
    const res = (await apiPost("/provision", body)) as {
      ok: boolean; error?: string; port?: string;
    };
    if (res.ok) {
      vscode.window.showInformationMessage(
        `Atom Echo: provisioned via ${res.port} (auth token paired automatically) — device rebooting`
      );
    } else {
      vscode.window.showErrorMessage(`Atom Echo: provisioning failed — ${res.error}`);
    }
  } catch (e) {
    vscode.window.showErrorMessage(`Atom Echo: provisioning failed (${e})`);
  }
}

// ---------------- lifecycle ----------------

export function activate(context: vscode.ExtensionContext) {
  out = vscode.window.createOutputChannel("Atom Echo");
  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 90);
  context.subscriptions.push(out, statusItem);
  updateStatus();

  context.subscriptions.push(
    vscode.commands.registerCommand("atomEcho.connect", () => connect()),
    vscode.commands.registerCommand("atomEcho.disconnect", () => {
      if (reconnectTimer) clearTimeout(reconnectTimer);
      ws?.close();
      ws = undefined;
      wsConnected = false;
      updateStatus();
    }),
    vscode.commands.registerCommand("atomEcho.toggleVoice", async () => {
      try {
        await apiPost("/voice/toggle");
      } catch {
        vscode.window.showErrorMessage("Atom Echo: daemon unreachable");
      }
    }),
    vscode.commands.registerCommand("atomEcho.testChime", () => testChime()),
    vscode.commands.registerCommand("atomEcho.startDaemon", () => spawnDaemon()),
    vscode.commands.registerCommand("atomEcho.menu", () => menu()),
    vscode.commands.registerCommand("atomEcho.showLogs", () => out.show()),
    vscode.commands.registerCommand("atomEcho.openDaemonConfig", () => openDaemonConfig()),
    vscode.commands.registerCommand("atomEcho.daemonSettings", () => daemonSettings()),
    vscode.commands.registerCommand("atomEcho.provisionDevice", () => provisionDevice()),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("atomEcho.statusBar")) updateStatus();
      if (e.affectsConfiguration("atomEcho.daemonUrl")) void connect();
    }),
    vscode.window.onDidChangeWindowState(() => sendFocusState())
  );

  if (cfg().get<boolean>("autoConnect", true)) {
    void connect();
  }
  log("Atom Echo Claude Link activated");
}

export function deactivate() {
  disposed = true;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  ws?.close();
  // deliberately leave a spawned daemon running — other windows/tools may use it
}
