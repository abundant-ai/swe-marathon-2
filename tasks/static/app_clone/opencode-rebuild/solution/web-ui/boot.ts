import { startApp } from "./app";

startApp().catch((err) => {
  const root = document.getElementById("messages");
  if (root) {
    root.textContent = `OpenCode Web UI initialization error: ${String(err)}`;
  }
});
