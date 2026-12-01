import "@ant-design/v5-patch-for-react-19";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import {PreferencesProvider} from "./preferences/Preferences";
import {AntdProvider} from "./theme/AntdProvider";
import "./styles/style.css";
import "./styles/auth.css";
import "./styles/panels.css";
import "./styles/responsive.css";
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <PreferencesProvider>
      <AntdProvider><App/></AntdProvider>
    </PreferencesProvider>
  </React.StrictMode>
);
