import { StrictMode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import App from "./App";
import { readInitialSnapshot } from "./api";
import "./styles.css";

performance.mark("traceguard:module-ready");
const root = document.getElementById("root");

if (root === null) {
  throw new Error("TraceGuard mount element is missing.");
}

const initialSnapshot = readInitialSnapshot();
flushSync(() => {
  createRoot(root).render(
    <StrictMode>
      <App initialSnapshot={initialSnapshot} />
    </StrictMode>,
  );
});
