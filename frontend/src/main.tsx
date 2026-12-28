import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { installDiagnostics } from "./lib/telemetry";

import App from "./App";
import "./styles/global.css";
import "./styles/workspace.css";

installDiagnostics();

// Una pagina aperta prima di un aggiornamento chiede pezzi del bundle che la
// nuova release non ha più: si ricarica una volta, per prendere quella nuova.
// La guardia evita un ciclo se il file manca davvero.
window.addEventListener("vite:preloadError", (event) => {
  const key = "reload-after-update";
  try {
    const last = Number(sessionStorage.getItem(key) ?? 0);
    if (Date.now() - last < 30_000) return;
    sessionStorage.setItem(key, String(Date.now()));
  } catch { return; }
  event.preventDefault();
  window.location.reload();
});

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>
);
