import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Fonts are bundled with the portal and served by it: no requests to Google or any other site.
import "@fontsource-variable/inter/wght.css";
import "@fontsource/space-grotesk/500.css";
import "@fontsource/space-grotesk/700.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import { App } from "./App";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
