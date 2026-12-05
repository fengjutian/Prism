import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import {PreferencesProvider} from "./preferences/Preferences";
import {UIApp} from "./shared/ui/kit";
import "@fontsource-variable/inter";
import "@fontsource-variable/noto-sans-sc";
import "./styles/style.css";
import "./styles/auth.css";
import "./styles/panels.css";
import "./styles/responsive.css";
const rootElement = document.getElementById("root");
if (!rootElement) throw new Error("缺少 #root 挂载点");
ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <PreferencesProvider>
      <UIApp>
        <App />
      </UIApp>
    </PreferencesProvider>
  </React.StrictMode>,
);
