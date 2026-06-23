// 不启动 Electron，仅验证 launcher 能拉起引擎并通过健康检查（node test_launcher.js）。
const { getFreePort, startServer, waitForHealth } = require("./launcher");

(async () => {
  const port = await getFreePort();
  console.log("分配端口:", port);
  const child = startServer(port);
  child.stdout.on("data", (d) => process.stdout.write("[engine] " + d));
  child.stderr.on("data", (d) => process.stderr.write("[engine] " + d));
  try {
    await waitForHealth(port);
    const http = require("http");
    http.get(`http://127.0.0.1:${port}/api/health`, (res) => {
      let body = "";
      res.on("data", (c) => (body += c));
      res.on("end", () => {
        console.log("健康检查:", body);
        child.kill("SIGTERM");
        process.exit(0);
      });
    });
  } catch (e) {
    console.error("失败:", e.message);
    child.kill("SIGTERM");
    process.exit(1);
  }
})();
