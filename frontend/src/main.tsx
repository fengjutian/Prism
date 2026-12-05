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
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <PreferencesProvider>
      <UIApp>
        <App />
      </UIApp>
    </PreferencesProvider>
  </React.StrictMode>,
);
