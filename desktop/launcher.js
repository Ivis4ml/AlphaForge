// 纯 Node 工具：分配空闲端口、拉起 AlphaForge 引擎服务、轮询健康检查。
// 不依赖 electron，便于单独测试（node test_launcher.js）。
const net = require("net");
const http = require("http");
const os = require("os");
const path = require("path");
const fs = require("fs");
const { spawn } = require("child_process");

// 可写工作区：runs/ 与 .cache/ 落在此（应用包只读）。默认 ~/AlphaForge，可由 env 覆盖。
function dataHome() {
  const h = process.env.ALPHAFORGE_HOME || path.join(os.homedir(), "AlphaForge");
  try {
    fs.mkdirSync(h, { recursive: true });
  } catch (_) {
    /* ignore */
  }
  return h;
}

function pythonBin() {
  return process.env.ALPHAFORGE_PYTHON || "python3";
}

// 自包含引擎二进制：仅在打包后的应用（resources/engine）或显式 ALPHAFORGE_ENGINE_BIN 时使用。
// 开发态（npm start）不自动选用本地 engine-dist，始终用最新的 python 源码。
function engineBin() {
  const candidates = [
    process.env.ALPHAFORGE_ENGINE_BIN,
    process.resourcesPath ? path.join(process.resourcesPath, "engine", "alphaforge-engine") : null,
  ];
  for (const c of candidates) {
    try {
      if (c && fs.existsSync(c)) return c;
    } catch (_) {
      /* ignore */
    }
  }
  return null;
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function startServer(port) {
  const home = dataHome();
  const env = {
    ...process.env,
    PYTHONUNBUFFERED: "1",
    ALPHAFORGE_PORT: String(port),
    ALPHAFORGE_HOME: home,
    ALPHAFORGE_LLM_MODE: process.env.ALPHAFORGE_LLM_MODE || "auto",
  };
  const opts = { cwd: home, env, stdio: ["ignore", "pipe", "pipe"] };
  const bin = engineBin();
  if (bin) {
    return spawn(bin, [], opts); // 自包含二进制：端口由 ALPHAFORGE_PORT 注入
  }
  return spawn(pythonBin(), ["-m", "alphaforge.apps.cli", "serve", "--port", String(port)], opts);
}

function waitForHealth(port, timeoutMs = 60000, intervalMs = 400) {
  const url = `http://127.0.0.1:${port}/api/health`;
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const retry = () => {
      if (Date.now() - start > timeoutMs) reject(new Error("引擎健康检查超时"));
      else setTimeout(tick, intervalMs);
    };
    const tick = () => {
      const req = http.get(url, (res) => {
        if (res.statusCode === 200) {
          res.resume();
          resolve(true);
        } else {
          res.resume();
          retry();
        }
      });
      req.on("error", retry);
      req.setTimeout(2000, () => {
        req.destroy();
        retry();
      });
    };
    tick();
  });
}

module.exports = { dataHome, pythonBin, getFreePort, startServer, waitForHealth };
