import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import Chat from "./Chat";
import Console from "./Console";

import AboutPage from "./Guide";

// /c/<token> is the customer chat; /about is the public project guide (static, no data);
// everything else is the authenticated operations console.
const path = window.location.pathname;
const match = path.match(/^\/c\/([A-Za-z0-9_-]{20,64})\/?$/);

createRoot(document.getElementById("root")!).render(
  <StrictMode>{match ? <Chat token={match[1]} /> : /^\/about\/?$/.test(path) ? <AboutPage /> : <Console />}</StrictMode>,
);
