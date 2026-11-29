import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./style.css";
import { registerServiceWorker } from "./services/notifications";

const telegram = window.Telegram?.WebApp;

if (telegram) {
  telegram.ready();
  telegram.expand();
}

// The admin PWA must be able to receive Web Push while the tab is closed.
registerServiceWorker();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
