// Electron 主进程：启动 AlphaForge 引擎 → 等健康 → 加载界面；退出时回收子进程。
const { app, BrowserWindow, shell } = require("electron");
const path = require("path");
const { getFreePort, startServer, waitForHealth } = require("./launcher");

let serverChild = null;
let win = null;
let quitting = false;
let engineLog = "";

async function bootEngine() {
  const port = process.env.ALPHAFORGE_PORT ? Number(process.env.ALPHAFORGE_PORT) : await getFreePort();
  serverChild = startServer(port);
  serverChild.stdout.on("data", (d) => { engineLog += d; process.stdout.write("[engine] " + d); });
  serverChild.stderr.on("data", (d) => { engineLog += d; process.stderr.write("[engine] " + d); });
  serverChild.on("error", (e) => { engineLog += "spawn error: " + e.message + "\n"; });
  serverChild.on("exit", (code) => {
    if (!quitting && code !== 0) console.error("[engine] 退出，code=" + code);
  });
  return port;
}

function showError(message) {
  const tail = engineLog.slice(-2400).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  const py = process.env.ALPHAFORGE_PYTHON || "python3";
  const html =
    `<!doctype html><meta charset="utf-8"><body style="font-family:-apple-system,'PingFang SC',system-ui;` +
    `background:#1c1e24;color:#f4efe8;padding:34px;line-height:1.6">` +
    `<h2 style="margin:0 0 8px">引擎启动失败</h2>` +
    `<p style="opacity:.7;font-size:14px">${message}</p>` +
    `<p style="opacity:.7;font-size:14px">打包版内置自包含引擎；若以源码方式运行，当前解释器 <code>${py}</code> ` +
    `需有 numpy/pandas/scipy/pyarrow。可用 <code>ALPHAFORGE_PYTHON=$(which python3) npm start</code> 重启。</p>` +
    `<pre style="white-space:pre-wrap;background:#262a32;color:#cdd3dd;padding:14px;border-radius:10px;` +
    `font:12px ui-monospace,Menlo,monospace;max-height:48vh;overflow:auto">${tail || "(无引擎输出)"}</pre>` +
    `</body>`;
  return "data:text/html;charset=utf-8," + encodeURIComponent(html);
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440,
    height: 940,
    minWidth: 1080,
    minHeight: 700,
    titleBarStyle: "hiddenInset",
    backgroundColor: "#1c1e24",
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true },
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });
  win.loadFile(path.join(__dirname, "loading.html"));
}

app.whenReady().then(async () => {
  createWindow();
  try {
    const port = await bootEngine();
    await waitForHealth(port);
    await win.loadURL(`http://127.0.0.1:${port}/`);
  } catch (e) {
    console.error(e);
    if (win) await win.loadURL(showError(e.message));
  }
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

function cleanup() {
  quitting = true;
  if (serverChild && !serverChild.killed) {
    try {
      serverChild.kill("SIGTERM");
    } catch (_) {
      /* ignore */
    }
  }
}

app.on("before-quit", cleanup);
app.on("window-all-closed", () => {
  cleanup();
  app.quit();
});
process.on("exit", cleanup);
