import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";
import Chat from "./Chat";

// /c/<token> is the customer chat; everything else is the (P6) operations area.
const match = window.location.pathname.match(/^\/c\/([A-Za-z0-9_-]{20,64})\/?$/);

createRoot(document.getElementById("root")!).render(
  <StrictMode>{match ? <Chat token={match[1]} /> : <App />}</StrictMode>,
);
