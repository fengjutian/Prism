# Prism Desktop

Tauri 2 desktop shell for the existing React + TypeScript web client. It keeps
the full Prism workspace (chat, agents, skills, knowledge, runs,
approvals, organization) and adds native window chrome, a command palette, a
server switcher, and a client-focused sign-in screen.

The Chinese documentation, including the experimental embedded-backend
(Sidecar) design and its current limitations, is at
[`docs/features/client/desktop-client.md`](../docs/features/client/desktop-client.md).

## Requirements

- Node.js 20+ and npm (the repository is developed with Node 24)
- Rust stable (1.77.2+) and Cargo
- Windows: WebView2 Runtime (preinstalled on current Windows 10/11)

## Development

```powershell
cd frontend
npm ci
npm run desktop:dev
```

`desktop:dev` starts the full stack in one command:

1. Agent Core on `http://127.0.0.1:8011` and waits for `/health` to report ready;
2. Vite on `http://localhost:5174`;
3. the Tauri window.

Closing the window stops Vite and any Agent Core instance started by the launcher.
If Agent Core is already running on the selected port, stop it before starting
the desktop launcher. To reuse a separately managed instance, set
`OAOS_DESKTOP_REUSE_BACKEND=1` for the desktop launcher and configure
`LOCAL_DIRECTORY_CONFIG_FILE` in that Agent Core process before starting it.
Point it to the desktop configuration file `local-directory.txt` (on Windows,
`%APPDATA%\com.openagentos.desktop\local-directory.txt`). To use another backend port, set
`OAOS_DESKTOP_BACKEND_PORT` and point the UI at it with
`OAOS_DESKTOP_API_BASE` (for example `http://localhost:8011/api/v1`).

The regular browser experience is unchanged and still needs Agent Core running
separately:

```powershell
npm run dev
```

## Build

```powershell
cd frontend
npm run desktop:check   # compile the Rust/WebView app without an installer
npm run desktop:build   # NSIS installer in src-tauri/target/release/bundle
```

The app icon set lives in `src-tauri/icons/` and is generated from
`src-tauri/icons/app-icon.svg`. The desktop icon uses the same Prism mark as
the application's title bar and sidebar.

## Connecting to a server

During development the client talks to Agent Core on
`http://127.0.0.1:8000`. A packaged build is intended to connect to a deployed
Agent Core over HTTP(S); the experimental embedded-sidecar build uses
`http://127.0.0.1:18765` instead. The address can be changed from:

- the server pill in the title bar;
- the sign-in screen footer;
- **Settings → 服务器连接**.

You can enter either the server root (`https://agents.example.com`) or a full
API base (`https://agents.example.com/api/v1`). The client normalises the value
and stores it locally. Saving reconnects and clears the current session.

The backend must allow the desktop origin. The current default already includes
`http://tauri.localhost`, `https://tauri.localhost`, and `tauri://localhost`.
For a remote deployment, set `CORS_ORIGINS` accordingly, for example:

```dotenv
CORS_ORIGINS=https://app.example.com,http://tauri.localhost,tauri://localhost
```

OIDC login depends on the IdP accepting the desktop redirect URI for the
deployment. Password login and API-key-backed service accounts work without
extra desktop configuration.

## Open-source UI

The desktop layer deliberately stays on the project's existing open-source
stack rather than adding a second design system:

| Library | License | Use |
| --- | --- | --- |
| [Base UI](https://base-ui.com/) (`@base-ui/react`) | MIT | Dialog, select, primitives |
| [Lucide](https://lucide.dev/) (`lucide-react`) | ISC | All interface and navigation icons |
| [ChatScope](https://chatscope.io/) | MIT | Message input, message bubbles |
| [Monaco Editor](https://microsoft.github.io/monaco-editor/) | MIT | Workflow JSON editor |
| [Tauri](https://tauri.app/) | MIT / Apache-2.0 | Native shell |

## Layout

```text
frontend/
  src-tauri/
    capabilities/default.json   native window permissions
    icons/                      generated app icons + source SVG
    src/lib.rs                  Tauri entry + client_info command
    tauri.conf.json             window, dev URL, bundle configuration
  src/client/config.ts          runtime server address
  src/desktop/                  title bar, window controls, palette, hooks
  src/features/client/          server connection dialog
  src/pages/DesktopLoginPage.tsx
```

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl/⌘ K` | Command palette: jump to pages or agents |
| `↑` / `↓` | Move through palette results |
| `Enter` | Open the selected result |
| `Esc` | Close the palette or a dialog |
