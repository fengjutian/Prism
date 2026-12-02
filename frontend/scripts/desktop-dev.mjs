#!/usr/bin/env node
/**
 * Tauri's beforeDevCommand.
 *
 * `tauri dev` needs a Vite server before it opens the window, but the desktop
 * client also needs Agent Core. Start both here so one command brings up the
 * whole stack:
 *
 *   npm run desktop:dev
 *
 * The backend launcher is the repository's existing dev.ps1/dev.sh, so Python
 * 3.12+ discovery, venv setup, dependency installation and CORS configuration
 * stay in one place.
 */
import {spawn, spawnSync} from "node:child_process";
import {existsSync} from "node:fs";
import path from "node:path";
import process from "node:process";
import {fileURLToPath} from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, "..");
const root = path.resolve(frontend, "..");
const isWindows = process.platform === "win32";
const children = new Set();
let shuttingDown = false;

function start(command, args, options) {
  const child = spawn(command, args, {
    ...options,
    stdio: "inherit",
    windowsHide: true,
    // On POSIX this creates a process group so cleanup can kill the whole tree.
    detached: !isWindows,
  });
  children.add(child);
  child.once("exit", () => children.delete(child));
  return child;
}

function killTree(child) {
  if (!child || child.killed || child.pid == null) return;
  try {
    if (isWindows) {
      spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], {
        stdio: "ignore",
        windowsHide: true,
      });
    } else {
      process.kill(-child.pid, "SIGTERM");
    }
  } catch {
    /* The child may already be gone. */
  }
}

function shutdown(exitCode = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) killTree(child);
  setTimeout(() => process.exit(exitCode), 300);
}

process.on("SIGINT", () => shutdown(0));
process.on("SIGTERM", () => shutdown(0));
process.on("SIGHUP", () => shutdown(0));

const backendCommand = isWindows
  ? path.join(process.env.SystemRoot ?? "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
  : "sh";
const backendArgs = isWindows
  ? ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path.join(root, "scripts", "dev.ps1"), "--backend-only"]
  : [path.join(root, "scripts", "dev.sh"), "--backend-only"];
const backendPort = process.env.OAOS_DESKTOP_BACKEND_PORT?.trim();
if (backendPort) backendArgs.push("--backend-port", backendPort);

console.log("[desktop] starting Agent Core…");
const backend = start(backendCommand, backendArgs, {
  cwd: root,
  env: process.env,
});

const viteBin = path.join(frontend, "node_modules", "vite", "bin", "vite.js");
if (!existsSync(viteBin)) {
  console.error("[desktop] Vite is not installed. Run `npm ci` in frontend first.");
  shutdown(1);
  process.exit(1);
}

console.log("[desktop] starting Vite dev server on http://localhost:5173 …");
const viteEnv = {...process.env};
const apiBase = process.env.OAOS_DESKTOP_API_BASE?.trim()
  || `http://127.0.0.1:${backendPort || "8000"}/api/v1`;
viteEnv.VITE_API_BASE_URL = apiBase;
const vite = start(process.execPath, [viteBin, "--port", "5173", "--strictPort"], {
  cwd: frontend,
  env: viteEnv,
});

vite.once("exit", (code) => {
  if (shuttingDown) return;
  console.log(`[desktop] Vite exited (${code ?? 0}); stopping Agent Core.`);
  shutdown(code ?? 0);
});

backend.once("exit", (code) => {
  if (shuttingDown) return;
  console.warn(`[desktop] Agent Core exited (${code ?? 0}); the client will show as offline.`);
});
