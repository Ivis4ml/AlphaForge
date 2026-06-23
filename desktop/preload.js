const { contextBridge } = require("electron");
// 仅暴露一个只读标记，告知前端运行在桌面壳内（contextIsolation 开启，无 Node 暴露）。
contextBridge.exposeInMainWorld("alphaforgeApp", { isDesktop: true, platform: process.platform });
