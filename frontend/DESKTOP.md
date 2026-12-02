# Agent Platform Desktop

Tauri 2 desktop shell for the existing React + TypeScript web client. It keeps
the full Agent Platform workspace (chat, agents, skills, knowledge, runs,
approvals, organization) and adds native window chrome, a command palette, a
server switcher, and a client-focused sign-in screen.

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

`desktop:dev` starts Vite on `http://localhost:5173` and opens the Tauri window.
Start Agent Core in another terminal (or point the client at a deployed server):

```powershell
# repository root
.\scripts\dev.ps1 --backend-only
```

The regular browser experience is unchanged:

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
`src-tauri/icons/app-icon.svg`. The vector mark uses the open-source Lucide
`bot` geometry (ISC); the surrounding Agent Platform badge is original.

## Connecting to a server

The packaged app talks to an Agent Platform Agent Core over HTTP(S). The
default is `http://localhost:8000`, and the address can be changed from:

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
| [ChatScope](https://chatscope.io/) | MIT | Message input |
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
