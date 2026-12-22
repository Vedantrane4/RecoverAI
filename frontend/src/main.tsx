import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import Chat from "./Chat";
import Console from "./Console";

// /c/<token> is the customer chat; everything else is the authenticated operations console.
const match = window.location.pathname.match(/^\/c\/([A-Za-z0-9_-]{20,64})\/?$/);

createRoot(document.getElementById("root")!).render(
  <StrictMode>{match ? <Chat token={match[1]} /> : <Console />}</StrictMode>,
);
