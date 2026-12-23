interface SessionInfo {
  id: string;
  title?: string;
  time?: { created?: number; updated?: number };
}

interface ContentBlock {
  type?: string;
  text?: string;
  tool?: string;
  name?: string;
  input?: unknown;
  output?: unknown;
  state?: { status?: string; output?: string; input?: unknown };
}

interface SessionMessage {
  id?: string;
  type?: string;
  role?: string;
  info?: { id?: string; role?: string };
  content?: ContentBlock[];
  parts?: ContentBlock[];
  text?: string;
}

interface PermissionReq {
  id: string;
  sessionID: string;
  action?: string;
  resources?: string[];
  metadata?: Record<string, unknown>;
}

interface ProviderModel {
  id: string;
  name?: string;
}

interface ProviderInfo {
  id: string;
  name?: string;
  models?: Record<string, ProviderModel> | ProviderModel[];
}

interface DiffEntry {
  file?: string;
  path?: string;
  before?: string;
  after?: string;
  diff?: string;
  patch?: string;
  additions?: number;
  deletions?: number;
}

let activeSessionID: string | null = null;
let sessions: SessionInfo[] = [];
let pendingPerm: PermissionReq | null = null;
let selectedAgent = "";
let selectedModel: { providerID: string; id: string } | null = null;
let diffOpen = false;
let isBusy = false;

const API_ORIGIN = `${window.location.protocol}//${window.location.host}`;
let basicAuthHeader: string | null = null;
try {
  const parsed = new URL(window.location.href);
  const queryPw = parsed.searchParams.get("password")?.trim();
  if (queryPw) {
    basicAuthHeader = `Basic ${btoa(`opencode:${queryPw}`)}`;
    parsed.searchParams.delete("password");
    sessionStorage.setItem("opencode_basic_auth", basicAuthHeader);
    window.history.replaceState(null, "", `${API_ORIGIN}${parsed.pathname}${parsed.search}${parsed.hash}`);
  } else if (parsed.username || parsed.password) {
    basicAuthHeader = `Basic ${btoa(`${decodeURIComponent(parsed.username)}:${decodeURIComponent(parsed.password)}`)}`;
    sessionStorage.setItem("opencode_basic_auth", basicAuthHeader);
    window.history.replaceState(null, "", `${API_ORIGIN}${parsed.pathname}${parsed.search}${parsed.hash}`);
  } else {
    basicAuthHeader = sessionStorage.getItem("opencode_basic_auth");
  }
} catch {
  // Ignore malformed URLs or unavailable sessionStorage
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const url = path.startsWith("http") ? path : `${API_ORIGIN}${path}`;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (basicAuthHeader) headers["Authorization"] = basicAuthHeader;
  if (init?.headers && typeof init.headers === "object" && !Array.isArray(init.headers)) {
    Object.assign(headers, init.headers as Record<string, string>);
  }
  const res = await fetch(url, {
    credentials: "include",
    ...init,
    headers,
  });
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function setStatus(text: string, busy = false): void {
  isBusy = busy;
  const el = document.getElementById("session-status");
  if (!el) return;
  el.textContent = text;
  el.classList.toggle("busy", busy);
}

function renderSessions(): void {
  const list = document.getElementById("session-list");
  if (!list) return;
  list.innerHTML = "";
  for (const s of sessions) {
    const li = document.createElement("li");
    li.className = "session-item" + (s.id === activeSessionID ? " active" : "");
    li.textContent = s.title?.trim() || s.id;
    li.title = s.id;
    li.addEventListener("click", () => {
      activeSessionID = s.id;
      renderSessions();
      void loadMessages(s.id);
    });
    list.appendChild(li);
  }
  const titleEl = document.getElementById("session-title");
  if (titleEl) {
    const cur = sessions.find((s) => s.id === activeSessionID);
    titleEl.textContent = cur ? (cur.title?.trim() || cur.id) : "OpenCode Session";
  }
}

function extractParts(msg: SessionMessage): { role: string; texts: string[]; tools: string[] } {
  const role = msg.type || msg.role || msg.info?.role || "assistant";
  if (role !== "user" && role !== "assistant") {
    return { role, texts: [], tools: [] };
  }
  const texts: string[] = [];
  const tools: string[] = [];
  if (typeof msg.text === "string" && msg.text.trim()) {
    texts.push(msg.text);
  }
  const blocks = Array.isArray(msg.content) ? msg.content : Array.isArray(msg.parts) ? msg.parts : [];
  for (const part of blocks) {
    if (part.type === "text" && typeof part.text === "string" && part.text.trim()) {
      texts.push(part.text);
    } else if (part.type === "tool" || part.tool || part.name) {
      const label = part.name || part.tool || "tool";
      const status = part.state?.status ? ` [${part.state.status}]` : "";
      const rawOut = part.state?.output ?? part.output;
      const out = rawOut !== undefined ? `: ${typeof rawOut === "string" ? rawOut : JSON.stringify(rawOut)}`.slice(0, 240) : "";
      tools.push(`${label}${status}${out}`);
    }
  }
  return { role, texts, tools };
}

function renderMessages(items: SessionMessage[]): void {
  const container = document.getElementById("messages");
  if (!container) return;
  container.innerHTML = "";
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = activeSessionID
      ? "Session ready. Send a prompt below to begin."
      : "No messages yet. Type a prompt below or click + New Session.";
    container.appendChild(empty);
    return;
  }
  for (const item of items) {
    const { role, texts, tools } = extractParts(item);
    if (!texts.length && !tools.length) continue;
    const card = document.createElement("div");
    card.className = `msg ${role === "user" ? "user" : "assistant"}`;
    const roleEl = document.createElement("div");
    roleEl.className = "msg-role";
    roleEl.textContent = role;
    card.appendChild(roleEl);
    if (texts.length) {
      const body = document.createElement("div");
      body.className = "msg-text";
      body.textContent = texts.join("\n\n");
      card.appendChild(body);
    }
    for (const t of tools) {
      const tc = document.createElement("div");
      tc.className = "tool-card";
      tc.textContent = t;
      card.appendChild(tc);
    }
    container.appendChild(card);
  }
  container.scrollTop = container.scrollHeight;
}

function renderPermission(): void {
  const banner = document.getElementById("permission-banner");
  const detail = document.getElementById("permission-detail");
  if (!banner || !detail) return;
  if (!pendingPerm) {
    banner.classList.add("hidden");
    detail.textContent = "";
    return;
  }
  banner.classList.remove("hidden");
  const resources = (pendingPerm.resources || []).join(", ");
  detail.textContent = `Action: ${pendingPerm.action || "tool"}\nTarget: ${resources || "(workspace)"}`;
}

async function refreshSessions(autoSelect = false): Promise<void> {
  const resp = await api<{ data?: SessionInfo[] }>("/api/session");
  sessions = Array.isArray(resp?.data) ? resp.data : [];
  if ((autoSelect || !activeSessionID) && sessions.length > 0) {
    activeSessionID = sessions[0].id;
  }
  renderSessions();
  if (activeSessionID) {
    await loadMessages(activeSessionID);
  } else {
    renderMessages([]);
  }
}

async function loadMessages(sessionID: string): Promise<void> {
  try {
    const resp = await api<{ data?: SessionMessage[] }>(
      `/api/session/${encodeURIComponent(sessionID)}/message?order=asc`,
    );
    renderMessages(Array.isArray(resp?.data) ? resp.data : []);
  } catch {
    renderMessages([]);
  }
  if (diffOpen) {
    await refreshDiff();
  }
}

function formatDiffEntries(entries: DiffEntry[]): string {
  if (!entries.length) return "No file changes detected.";
  return entries
    .map((entry) => {
      const name = entry.file || entry.path || "(file)";
      if (typeof entry.diff === "string" && entry.diff.trim()) return `--- ${name}\n${entry.diff}`;
      if (typeof entry.patch === "string" && entry.patch.trim()) return `--- ${name}\n${entry.patch}`;
      const before = typeof entry.before === "string" ? entry.before : "";
      const after = typeof entry.after === "string" ? entry.after : "";
      const stats =
        entry.additions !== undefined || entry.deletions !== undefined
          ? ` (+${entry.additions ?? 0} -${entry.deletions ?? 0})`
          : "";
      return `=== ${name}${stats} ===\n--- before\n${before}\n+++ after\n${after}`;
    })
    .join("\n\n");
}

async function refreshDiff(): Promise<void> {
  const pre = document.getElementById("diff-content");
  if (!pre) return;
  const parts: string[] = [];
  if (activeSessionID) {
    try {
      const resp = await api<{ data?: DiffEntry[] }>(
        `/api/session/${encodeURIComponent(activeSessionID)}/diff`,
      );
      if (Array.isArray(resp?.data) && resp.data.length > 0) {
        parts.push(formatDiffEntries(resp.data));
      }
    } catch {
      // Fall back to workspace VCS diff below
    }
  }
  if (!parts.length) {
    try {
      const vcs = await api<{ data?: DiffEntry[] | string }>("/api/vcs/diff");
      if (typeof vcs?.data === "string" && vcs.data.trim()) {
        parts.push(vcs.data);
      } else if (Array.isArray(vcs?.data) && vcs.data.length > 0) {
        parts.push(formatDiffEntries(vcs.data));
      }
    } catch {
      // Ignore if VCS diff unavailable
    }
  }
  pre.textContent = parts.length ? parts.join("\n\n") : "No file changes detected.";
}

async function switchModel(providerID: string, modelID: string): Promise<void> {
  selectedModel = { providerID, id: modelID };
  if (!activeSessionID) return;
  await api(`/api/session/${encodeURIComponent(activeSessionID)}/model`, {
    method: "POST",
    body: JSON.stringify({ model: selectedModel }),
  }).catch(() => {});
}

async function loadModels(): Promise<void> {
  const sel = document.getElementById("model-select") as HTMLSelectElement | null;
  if (!sel) return;
  let configuredModel = "";
  try {
    const cfg = await api<{ data?: { model?: string }; model?: string }>("/api/config");
    configuredModel = cfg?.data?.model || cfg?.model || "";
  } catch {
    // Config read optional
  }
  const options: Array<{ providerID: string; id: string; label: string }> = [];
  try {
    const resp = await api<{ data?: ProviderInfo[] }>("/api/provider");
    for (const prov of Array.isArray(resp?.data) ? resp.data : []) {
      const models = Array.isArray(prov.models)
        ? prov.models
        : prov.models && typeof prov.models === "object"
          ? Object.values(prov.models)
          : [];
      for (const m of models) {
        if (!m?.id) continue;
        options.push({
          providerID: prov.id,
          id: m.id,
          label: `${prov.id}/${m.id}`,
        });
      }
    }
  } catch {
    // Provider list optional
  }
  sel.innerHTML = "";
  for (const item of options) {
    const opt = document.createElement("option");
    opt.value = `${item.providerID}::${item.id}`;
    opt.textContent = item.label;
    sel.appendChild(opt);
  }
  // Pre-select the configured default model in the dropdown without overriding opencode.json until the user changes it.
  const preferred =
    options.find((o) => o.label === configuredModel) ||
    options.find((o) => o.providerID === "mock");
  if (preferred) {
    sel.value = `${preferred.providerID}::${preferred.id}`;
  }
  sel.addEventListener("change", () => {
    const [providerID, id] = sel.value.split("::");
    if (providerID && id) {
      void switchModel(providerID, id);
    }
  });
}

async function refreshPermissions(): Promise<void> {
  try {
    const resp = await api<{ data?: PermissionReq[] }>("/api/permission/request");
    const list = Array.isArray(resp?.data) ? resp.data : [];
    pendingPerm = list[0] || null;
    renderPermission();
  } catch {
    pendingPerm = null;
    renderPermission();
  }
}

async function createSession(): Promise<string> {
  const resp = await api<{ data: SessionInfo }>("/api/session", {
    method: "POST",
    body: JSON.stringify({}),
  });
  activeSessionID = resp.data.id;
  await refreshSessions(false);
  return activeSessionID;
}

async function sendPrompt(text: string): Promise<void> {
  const trimmed = text.trim();
  if (!trimmed) return;
  setStatus("Running...", true);
  try {
    const sid = activeSessionID || (await createSession());
    if (selectedAgent) {
      await api(`/api/session/${encodeURIComponent(sid)}/agent`, {
        method: "POST",
        body: JSON.stringify({ agent: selectedAgent }),
      }).catch(() => {});
    }
    if (selectedModel) {
      await api(`/api/session/${encodeURIComponent(sid)}/model`, {
        method: "POST",
        body: JSON.stringify({ model: selectedModel }),
      }).catch(() => {});
    }
    await api(`/api/session/${encodeURIComponent(sid)}/prompt`, {
      method: "POST",
      body: JSON.stringify({ text: trimmed }),
    });
    await refreshSessions(false);
    await refreshPermissions();
  } finally {
    if (!pendingPerm) setStatus("Ready", false);
  }
}

async function replyPermission(decision: "once" | "always" | "reject"): Promise<void> {
  if (!pendingPerm) return;
  const req = pendingPerm;
  pendingPerm = null;
  renderPermission();
  await api(
    `/api/session/${encodeURIComponent(req.sessionID)}/permission/${encodeURIComponent(req.id)}/reply`,
    { method: "POST", body: JSON.stringify({ decision }) },
  );
  await refreshPermissions();
  if (activeSessionID) await loadMessages(activeSessionID);
  setStatus("Ready", false);
}

function connectEvents(): void {
  const es = new EventSource(`${API_ORIGIN}/api/event`, { withCredentials: true });
  es.onmessage = () => {
    void refreshPermissions();
    if (activeSessionID) void loadMessages(activeSessionID);
    void refreshSessions(false);
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectEvents, 2000);
  };
}

export async function startApp(): Promise<void> {
  try {
    const info = await api<{ version?: string }>("/api/info");
    const badge = document.getElementById("version-badge");
    if (badge && info?.version) badge.textContent = `v${info.version}`;
  } catch {
    // Keep default version label
  }

  try {
    const agents = await api<{ data?: Array<{ id?: string; name?: string }> }>("/api/agent");
    const sel = document.getElementById("agent-select") as HTMLSelectElement | null;
    if (sel && Array.isArray(agents?.data)) {
      sel.innerHTML = "";
      for (const a of agents.data) {
        const id = a.id || a.name || "";
        if (!id) continue;
        const opt = document.createElement("option");
        opt.value = id;
        opt.textContent = a.name || id;
        sel.appendChild(opt);
      }
      selectedAgent = sel.value;
      sel.addEventListener("change", () => {
        selectedAgent = sel.value;
      });
    }
  } catch {
    // Agent list optional
  }

  await loadModels();

  document.getElementById("diff-toggle-btn")?.addEventListener("click", () => {
    diffOpen = !diffOpen;
    document.getElementById("diff-panel")?.classList.toggle("hidden", !diffOpen);
    if (diffOpen) void refreshDiff();
  });
  document.getElementById("diff-refresh-btn")?.addEventListener("click", () => {
    void refreshDiff();
  });

  document.getElementById("new-session-btn")?.addEventListener("click", () => {
    void createSession();
  });
  document.getElementById("perm-once-btn")?.addEventListener("click", () => {
    void replyPermission("once");
  });
  document.getElementById("perm-always-btn")?.addEventListener("click", () => {
    void replyPermission("always");
  });
  document.getElementById("perm-reject-btn")?.addEventListener("click", () => {
    void replyPermission("reject");
  });

  const form = document.getElementById("composer");
  const input = document.getElementById("prompt-input") as HTMLTextAreaElement | null;
  form?.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!input) return;
    const val = input.value;
    input.value = "";
    void sendPrompt(val);
  });
  input?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      const val = input.value;
      input.value = "";
      void sendPrompt(val);
    }
  });

  await refreshSessions(true);
  await refreshPermissions();
  connectEvents();
  setInterval(() => {
    if (activeSessionID) void loadMessages(activeSessionID);
    void refreshPermissions();
    if (isBusy) void refreshSessions(false);
  }, 1500);
}
