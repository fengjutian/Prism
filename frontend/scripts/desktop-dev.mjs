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
import {existsSync, mkdirSync, readFileSync, writeFileSync} from "node:fs";
import {homedir} from "node:os";
import {setTimeout as delay} from "node:timers/promises";
import path from "node:path";
import process from "node:process";
import {fileURLToPath} from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, "..");
const root = path.resolve(frontend, "..");
const isWindows = process.platform === "win32";
const {identifier} = JSON.parse(readFileSync(path.join(frontend, "src-tauri", "tauri.conf.json"), "utf8"));
const configRoot = isWindows
  ? process.env.APPDATA || path.join(homedir(), "AppData", "Roaming")
  : process.platform === "darwin"
    ? path.join(homedir(), "Library", "Application Support")
    : process.env.XDG_CONFIG_HOME || path.join(homedir(), ".config");
const desktopConfig = path.join(configRoot, identifier);
const artifactConfig = path.join(desktopConfig, "artifact-directory.txt");
const defaultArtifactDirectory = isWindows ? "C:\\.prism" : path.join(homedir(), ".prism");
if (!existsSync(artifactConfig)) {
  mkdirSync(desktopConfig, {recursive: true});
  mkdirSync(defaultArtifactDirectory, {recursive: true});
  writeFileSync(artifactConfig, defaultArtifactDirectory, "utf8");
}
const backendEnv = {
  ...process.env,
  OAOS_DESKTOP_CHAT_READS: "1",
  LOCAL_DIRECTORY_CONFIG_FILE:
    process.env.LOCAL_DIRECTORY_CONFIG_FILE?.trim() || path.join(desktopConfig, "local-directory.txt"),
  ARTIFACT_DIR:
    process.env.ARTIFACT_DIR?.trim() || readFileSync(artifactConfig, "utf8").trim() || defaultArtifactDirectory,
};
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
  child.once("error", (error) => {
    console.error(`[desktop] Could not launch ${command}: ${error.message}`);
    shutdown(1);
  });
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
const backendPort = process.env.OAOS_DESKTOP_BACKEND_PORT?.trim() || "8011";
const frontendPort = "5174";
backendArgs.push("--backend-port", backendPort, "--frontend-port", frontendPort, "--no-reload");

const healthUrl = `http://127.0.0.1:${backendPort}/health`;
async function backendReady() {
  try {
    const response = await fetch(healthUrl, {signal: AbortSignal.timeout(1000)});
    return response.ok && (await response.json()).status === "ok";
  } catch {
    return false;
  }
}

const viteBin = path.join(frontend, "node_modules", "vite", "bin", "vite.js");
if (!existsSync(viteBin)) {
  console.error("[desktop] Vite is not installed. Run `npm ci` in frontend first.");
  process.exit(1);
}

let ready = false;
if (await backendReady()) {
  if (process.env.OAOS_DESKTOP_REUSE_BACKEND !== "1") {
    console.error(`[desktop] Agent Core is already running at ${healthUrl}. Stop it and restart desktop:dev so Prism can start Agent Core with the local folder configuration.`);
    console.error("[desktop] To reuse an intentionally configured Agent Core, set OAOS_DESKTOP_REUSE_BACKEND=1 and configure LOCAL_DIRECTORY_CONFIG_FILE in that backend before starting it.");
    process.exit(1);
  }
  ready = true;
  console.log(`[desktop] Reusing Agent Core at ${healthUrl}.`);
  console.log("[desktop] To use local folder permissions, the reused backend must already have LOCAL_DIRECTORY_CONFIG_FILE configured.");
} else {
  if (shuttingDown) process.exit(0);
  if (!backendEnv.DESKTOP_SHELL_COMMAND) {
    const executor = path.join(root, "rust-executor");
    const target = path.join(executor, "target");
    const build = spawnSync(
      "cargo",
      ["build", "--locked", "--bin", "prism-shell", "--target-dir", target],
      {cwd: executor, stdio: "inherit", windowsHide: true},
    );
    if (build.status === 0) {
      backendEnv.DESKTOP_SHELL_COMMAND = path.join(target, "debug", isWindows ? "prism-shell.exe" : "prism-shell");
    } else {
      console.warn("[desktop] Desktop Shell build failed. Local and native modes are unavailable.");
    }
  }
  console.log("[desktop] starting Agent Core…");
  const backend = start(backendCommand, backendArgs, {
    cwd: root,
    env: backendEnv,
  });

  backend.once("exit", (code) => {
    if (shuttingDown) return;
    console.error(`[desktop] Agent Core exited (${code ?? "unknown"}). See the backend output above.`);
    if (!ready) shutdown(1);
  });
  const deadline = Date.now() + 180_000;
  while (!shuttingDown && !(await backendReady())) {
    if (Date.now() >= deadline) {
      console.error(`[desktop] Agent Core did not become ready at ${healthUrl} within 180 seconds.`);
      shutdown(1);
      break;
    }
    await delay(250);
  }
  ready = !shuttingDown;
}

if (shuttingDown) await delay(350);
else {
  console.log(`[desktop] starting Vite dev server on http://localhost:${frontendPort} …`);
  const viteEnv = {...process.env};
  viteEnv.VITE_API_BASE_URL = process.env.OAOS_DESKTOP_API_BASE?.trim()
    || `http://127.0.0.1:${backendPort}/api/v1`;
  const vite = start(process.execPath, [viteBin, "--port", frontendPort, "--strictPort"], {
    cwd: frontend,
    env: viteEnv,
  });

  vite.once("exit", (code) => {
    if (shuttingDown) return;
    console.log(`[desktop] Vite exited (${code ?? 0}); stopping Agent Core.`);
    shutdown(code ?? 0);
  });
}
