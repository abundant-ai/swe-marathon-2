interface SessionInfo {
  id: string;
  title?: string;
  agent?: string;
  model?: { providerID?: string; id?: string; modelID?: string };
  time?: { created?: number; updated?: number };
}

interface ToolFileMeta {
  file?: string;
  path?: string;
  relativePath?: string;
  patch?: string;
  diff?: string;
  additions?: number;
  deletions?: number;
}

interface ContentBlock {
  type?: string;
  text?: string;
  tool?: string;
  name?: string;
  input?: Record<string, unknown> | unknown;
  output?: unknown;
  state?: {
    status?: string;
    output?: string;
    content?: Array<{ type?: string; text?: string }>;
    input?: Record<string, unknown> | unknown;
    metadata?: { files?: ToolFileMeta[]; diff?: string; patch?: string; output?: string };
  };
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

interface ModelEntry {
  id?: string;
  modelID?: string;
  providerID?: string;
  name?: string;
}

interface ConfigDoc {
  type?: string;
  info?: {
    model?: { providerID?: string; model?: string } | string;
    providers?: Record<string, { models?: Record<string, { name?: string }> }>;
  };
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
let streamingTextBySession: Record<string, string> = {};
let lastMessages: SessionMessage[] = [];

function sessionIdFromUrl(): string | null {
  const m =
    window.location.hash.match(/#\/?session\/([^/?#]+)/) ||
    window.location.pathname.match(/\/session\/([^/?#]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

function setActiveSession(id: string | null): void {
  activeSessionID = id;
  if (id) {
    const targetHash = `#/session/${encodeURIComponent(id)}`;
    if (window.location.hash !== targetHash) {
      window.history.pushState(null, "", targetHash);
    }
  }
}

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

function syncSessionControls(s?: SessionInfo | null): void {
  if (!s) return;
  if (typeof s.agent === "string" && s.agent.trim()) {
    selectedAgent = s.agent.trim();
    const agentSel = document.getElementById("agent-select") as HTMLSelectElement | null;
    if (agentSel && Array.from(agentSel.options).some((o) => o.value === selectedAgent)) {
      agentSel.value = selectedAgent;
    }
  }
  const m = s.model;
  const pid = m?.providerID;
  const mid = m?.id || m?.modelID;
  if (pid && mid) {
    selectedModel = { providerID: pid, id: mid };
    const modelSel = document.getElementById("model-select") as HTMLSelectElement | null;
    const key = `${pid}::${mid}`;
    if (modelSel && Array.from(modelSel.options).some((o) => o.value === key)) {
      modelSel.value = key;
    }
  }
}

async function syncActiveSessionFromServer(sessionID: string): Promise<void> {
  const cached = sessions.find((s) => s.id === sessionID);
  if (cached) syncSessionControls(cached);
  try {
    const resp = await api<{ data?: SessionInfo }>(`/api/session/${encodeURIComponent(sessionID)}`);
    if (resp?.data) syncSessionControls(resp.data);
  } catch {
    // Session detail fetch optional
  }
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
      setActiveSession(s.id);
      renderSessions();
      void syncActiveSessionFromServer(s.id);
      void loadMessages(s.id);
    });
    list.appendChild(li);
  }
  const titleEl = document.getElementById("session-title");
  if (titleEl) {
    const cur = sessions.find((s) => s.id === activeSessionID);
    titleEl.textContent = cur ? (cur.title?.trim() || cur.id) : "OpenCode Session";
    if (cur) syncSessionControls(cur);
  }
}

interface ToolView {
  label: string;
  editSummary?: string;
  diffText?: string;
}

function extractParts(msg: SessionMessage): { role: string; texts: string[]; tools: ToolView[] } {
  const role = msg.type || msg.role || msg.info?.role || "assistant";
  if (role !== "user" && role !== "assistant") {
    return { role, texts: [], tools: [] };
  }
  const texts: string[] = [];
  const tools: ToolView[] = [];
  if (typeof msg.text === "string" && msg.text.trim()) {
    texts.push(msg.text);
  }
  const blocks = Array.isArray(msg.content) ? msg.content : Array.isArray(msg.parts) ? msg.parts : [];
  for (const part of blocks) {
    if (part.type === "text" && typeof part.text === "string" && part.text.trim()) {
      texts.push(part.text);
    } else if (part.type === "tool" || part.tool || part.name) {
      const name = part.name || part.tool || "tool";
      const statusStr = part.state?.status || "";
      const status = statusStr ? ` [${statusStr}]` : "";
      const stateContent = Array.isArray(part.state?.content)
        ? part.state!.content!.map((c) => (typeof c?.text === "string" ? c.text : "")).filter(Boolean).join("\n")
        : "";
      const rawOut = part.state?.output ?? part.output ?? (stateContent || undefined) ?? part.state?.metadata?.output;
      const outStr = rawOut !== undefined ? (typeof rawOut === "string" ? rawOut : JSON.stringify(rawOut)) : "";
      const out = outStr ? `: ${outStr}`.slice(0, 240) : "";
      const metaFiles = Array.isArray(part.state?.metadata?.files) ? part.state!.metadata!.files! : [];
      const inp = (part.state?.input ?? part.input) as Record<string, unknown> | undefined;
      if (name === "edit" || metaFiles.length > 0) {
        const f0 = metaFiles[0];
        const rawPath = String(f0?.relativePath || f0?.file || f0?.path || inp?.path || "file");
        const shortFile = rawPath.split("/").pop() || rawPath;
        const adds = typeof f0?.additions === "number" ? f0.additions : 1;
        const dels = typeof f0?.deletions === "number" ? f0.deletions : 1;
        let diffText = String(f0?.patch || f0?.diff || part.state?.metadata?.patch || part.state?.metadata?.diff || "").trim();
        if (!diffText && inp && (typeof inp.oldString === "string" || typeof inp.newString === "string")) {
          const oldLines = String(inp.oldString ?? "").split("\n").map((l) => `- ${l}`).join("\n");
          const newLines = String(inp.newString ?? "").split("\n").map((l) => `+ ${l}`).join("\n");
          diffText = `${oldLines}\n${newLines}`.trim();
        }
        tools.push({
          label: `${name}${status}${out}`,
          editSummary: `Edited ${shortFile} (+${adds} -${dels})`,
          diffText,
        });
      } else if (name === "shell" || name === "bash") {
        const cmd = typeof inp?.command === "string" ? inp.command : "";
        const detailLines: string[] = [];
        if (cmd) detailLines.push(`$ ${cmd}`);
        if (outStr.trim()) detailLines.push(outStr.trim());
        tools.push({
          label: `${name}${status}${out}`,
          editSummary: `Ran 1 command — Shell${status}`,
          diffText: detailLines.join("\n"),
        });
      } else {
        tools.push({ label: `${name}${status}${out}` });
      }
    }
  }
  return { role, texts, tools };
}

function renderMessages(items: SessionMessage[]): void {
  lastMessages = items;
  const container = document.getElementById("messages");
  if (!container) return;
  container.innerHTML = "";
  const liveDelta = activeSessionID ? (streamingTextBySession[activeSessionID] || "") : "";
  if (!items.length && !liveDelta) {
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
      if (t.editSummary) {
        const det = document.createElement("details");
        det.className = "tool-card tool-edit-card";
        det.open = true;
        const sum = document.createElement("summary");
        sum.className = "tool-edit-summary";
        sum.textContent = t.editSummary;
        det.appendChild(sum);
        if (t.diffText) {
          const pre = document.createElement("pre");
          pre.className = "tool-diff";
          pre.textContent = t.diffText;
          det.appendChild(pre);
        }
        card.appendChild(det);
      } else {
        const tc = document.createElement("div");
        tc.className = "tool-card";
        tc.textContent = t.label;
        card.appendChild(tc);
      }
    }
    container.appendChild(card);
  }
  if (liveDelta) {
    const card = document.createElement("div");
    card.className = "msg assistant streaming";
    const roleEl = document.createElement("div");
    roleEl.className = "msg-role";
    roleEl.textContent = "assistant";
    card.appendChild(roleEl);
    const body = document.createElement("div");
    body.className = "msg-text";
    body.textContent = liveDelta;
    card.appendChild(body);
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
  const fromUrl = !activeSessionID ? sessionIdFromUrl() : null;
  let earlyMsgs: Promise<void> | null = null;
  if (fromUrl) {
    activeSessionID = fromUrl;
    earlyMsgs = loadMessages(fromUrl);
  }
  const resp = await api<{ data?: SessionInfo[] }>("/api/session");
  sessions = Array.isArray(resp?.data) ? resp.data : [];
  if (fromUrl && !sessions.some((s) => s.id === fromUrl) && !autoSelect) {
    activeSessionID = null;
  }
  renderSessions();
  if (earlyMsgs) {
    await earlyMsgs;
  } else if (activeSessionID) {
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

let agentSelectBound = false;
let modelSelectBound = false;

async function loadAgents(): Promise<void> {
  const sel = document.getElementById("agent-select") as HTMLSelectElement | null;
  if (!sel) return;
  const items: Array<{ id: string; name: string }> = [];
  try {
    const resp = await api<{ data?: Array<{ id?: string; name?: string; mode?: string; hidden?: boolean }> }>("/api/agent");
    for (const a of Array.isArray(resp?.data) ? resp.data : []) {
      if (a.hidden || a.mode === "subagent") continue;
      const id = a.id || a.name || "";
      if (!id) continue;
      items.push({ id, name: a.name || id });
    }
  } catch {
    // Agent list optional
  }
  if (!items.length) {
    items.push({ id: "build", name: "Build" }, { id: "plan", name: "Plan" });
  }
  const prev = selectedAgent || sel.value;
  sel.innerHTML = "";
  for (const a of items) {
    const opt = document.createElement("option");
    opt.value = a.id;
    opt.textContent = a.name;
    sel.appendChild(opt);
  }
  if (prev && items.some((a) => a.id === prev)) {
    sel.value = prev;
  } else {
    sel.value = items[0].id;
  }
  selectedAgent = sel.value;
  if (!agentSelectBound) {
    agentSelectBound = true;
    sel.addEventListener("change", () => {
      selectedAgent = sel.value;
      if (activeSessionID && selectedAgent) {
        void api(`/api/session/${encodeURIComponent(activeSessionID)}/agent`, {
          method: "POST",
          body: JSON.stringify({ agent: selectedAgent }),
        }).catch(() => {});
      }
    });
  }
}

async function loadModels(): Promise<void> {
  const sel = document.getElementById("model-select") as HTMLSelectElement | null;
  if (!sel) return;
  let configuredKey = "";
  const seen = new Set<string>();
  const options: Array<{ providerID: string; id: string; label: string }> = [];
  const addOpt = (providerID: string, id: string, displayName?: string): void => {
    if (!providerID || !id) return;
    const key = `${providerID}::${id}`;
    if (seen.has(key)) return;
    seen.add(key);
    options.push({
      providerID,
      id,
      label: displayName && displayName.trim() ? displayName.trim() : `${providerID}/${id}`,
    });
  };

  try {
    const cfgRaw = await api<ConfigDoc[] | { data?: { model?: string }; model?: string }>("/api/config");
    if (Array.isArray(cfgRaw)) {
      for (const doc of cfgRaw) {
        const info = doc?.info;
        if (!info) continue;
        if (typeof info.model === "string" && info.model.includes("/")) {
          const [p, m] = info.model.split("/", 2);
          configuredKey = `${p}::${m}`;
        } else if (info.model && typeof info.model === "object" && info.model.providerID && info.model.model) {
          configuredKey = `${info.model.providerID}::${info.model.model}`;
        }
        if (info.providers && typeof info.providers === "object") {
          for (const [pid, pcfg] of Object.entries(info.providers)) {
            if (pcfg?.models && typeof pcfg.models === "object") {
              for (const [mid, mcfg] of Object.entries(pcfg.models)) {
                addOpt(pid, mid, mcfg?.name);
              }
            }
          }
        }
      }
    } else if (cfgRaw && typeof cfgRaw === "object") {
      const m = cfgRaw.data?.model || cfgRaw.model || "";
      if (m.includes("/")) {
        const [p, id] = m.split("/", 2);
        configuredKey = `${p}::${id}`;
      }
    }
  } catch {
    // Config read optional
  }

  try {
    const defResp = await api<{ data?: ModelEntry | null }>("/api/model/default");
    const d = defResp?.data;
    if (!configuredKey && d?.providerID && (d.modelID || d.id)) {
      configuredKey = `${d.providerID}::${d.modelID || d.id}`;
    }
  } catch {
    // Default model endpoint optional
  }

  try {
    const resp = await api<{ data?: ModelEntry[] }>("/api/model");
    for (const m of Array.isArray(resp?.data) ? resp.data : []) {
      const id = m.modelID || m.id || "";
      const pid = m.providerID || "";
      if (pid && id) addOpt(pid, id, m.name);
    }
  } catch {
    // Model list optional
  }

  const prev = selectedModel ? `${selectedModel.providerID}::${selectedModel.id}` : sel.value;
  sel.innerHTML = "";
  for (const item of options) {
    const opt = document.createElement("option");
    opt.value = `${item.providerID}::${item.id}`;
    opt.textContent = item.label;
    sel.appendChild(opt);
  }
  const preferred =
    (prev && options.find((o) => `${o.providerID}::${o.id}` === prev)) ||
    (configuredKey && options.find((o) => `${o.providerID}::${o.id}` === configuredKey)) ||
    options.find((o) => o.providerID === "mock") ||
    options[0];
  if (preferred) {
    sel.value = `${preferred.providerID}::${preferred.id}`;
  }
  if (!modelSelectBound) {
    modelSelectBound = true;
    sel.addEventListener("change", () => {
      const [providerID, id] = sel.value.split("::");
      if (providerID && id) {
        void switchModel(providerID, id);
      }
    });
  }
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
  setActiveSession(resp.data.id);
  await refreshSessions(false);
  void loadAgents();
  void loadModels();
  return resp.data.id;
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

function handleSseEvent(raw: string): void {
  try {
    const ev = JSON.parse(raw) as { type?: string; data?: Record<string, unknown> };
    const et = ev?.type || "";
    const data = ev?.data || {};
    const sid = typeof data.sessionID === "string" ? data.sessionID : "";
    if (et === "session.text.delta" && typeof data.delta === "string" && sid) {
      streamingTextBySession[sid] = (streamingTextBySession[sid] || "") + data.delta;
      if (sid === activeSessionID) {
        renderMessages(lastMessages);
      }
      return;
    }
    if (et === "session.text.ended" || et === "session.idle" || et === "session.status") {
      if (sid && et !== "session.status") {
        delete streamingTextBySession[sid];
      }
      if (activeSessionID) void loadMessages(activeSessionID);
      void refreshPermissions();
      void refreshSessions(false);
      return;
    }
  } catch {
    // Ignore non-JSON keepalives
  }
  void refreshPermissions();
  if (activeSessionID) void loadMessages(activeSessionID);
}

function connectEvents(): void {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (basicAuthHeader) headers["Authorization"] = basicAuthHeader;
  void (async () => {
    try {
      const res = await fetch(`${API_ORIGIN}/api/event`, { credentials: "include", headers });
      if (!res.ok || !res.body) {
        setTimeout(connectEvents, 1500);
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let dataLines: string[] = [];
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let nl = buf.indexOf("\n");
        while (nl !== -1) {
          const line = buf.slice(0, nl).replace(/\r$/, "");
          buf = buf.slice(nl + 1);
          if (line === "") {
            if (dataLines.length > 0) {
              handleSseEvent(dataLines.join("\n"));
              dataLines = [];
            }
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
          }
          nl = buf.indexOf("\n");
        }
      }
    } catch {
      // Reconnect on transient drop
    }
    setTimeout(connectEvents, 1500);
  })();
}

let workspaceStarted = false;

async function probeAuth(): Promise<{ ok: boolean; version?: string }> {
  const headers: Record<string, string> = {};
  if (basicAuthHeader) headers["Authorization"] = basicAuthHeader;
  const res = await fetch(`${API_ORIGIN}/api/info`, { credentials: "include", headers });
  if (res.status === 401 || res.status === 403) return { ok: false };
  if (!res.ok) return { ok: false };
  try {
    const info = (await res.json()) as { version?: string };
    return { ok: true, version: info?.version };
  } catch {
    return { ok: true };
  }
}

function showAuthGate(errorMsg?: string): void {
  document.getElementById("root")?.classList.add("hidden");
  document.getElementById("auth-gate")?.classList.remove("hidden");
  const errEl = document.getElementById("auth-error");
  if (errEl) {
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
  }
  const pwInput = document.getElementById("auth-password") as HTMLInputElement | null;
  pwInput?.focus();
}

async function bootWorkspace(version?: string): Promise<void> {
  if (workspaceStarted) return;
  workspaceStarted = true;
  document.getElementById("auth-gate")?.classList.add("hidden");
  document.getElementById("root")?.classList.remove("hidden");

  const badge = document.getElementById("version-badge");
  if (badge && version) badge.textContent = `v${version}`;

  const sessionsReady = refreshSessions(true);
  const permsReady = refreshPermissions();
  const agentsReady = loadAgents();
  const modelsReady = loadModels();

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
  document.getElementById("messages")?.addEventListener("click", () => {
    if (!window.getSelection()?.toString()) input?.focus();
  });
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

  connectEvents();
  input?.focus();
  await Promise.all([sessionsReady, permsReady, agentsReady, modelsReady]);
  if (activeSessionID) {
    await syncActiveSessionFromServer(activeSessionID);
  }
  setInterval(() => {
    if (activeSessionID) void loadMessages(activeSessionID);
    void refreshPermissions();
    if (isBusy) void refreshSessions(false);
  }, 1500);
}

export async function startApp(): Promise<void> {
  const authForm = document.getElementById("auth-form");
  const pwInput = document.getElementById("auth-password") as HTMLInputElement | null;
  authForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    const entered = pwInput?.value ?? "";
    basicAuthHeader = `Basic ${btoa(`opencode:${entered}`)}`;
    void (async () => {
      const check = await probeAuth();
      if (check.ok) {
        try {
          sessionStorage.setItem("opencode_basic_auth", basicAuthHeader!);
        } catch {
          // Ignore unavailable sessionStorage
        }
        await bootWorkspace(check.version);
      } else {
        basicAuthHeader = null;
        try {
          sessionStorage.removeItem("opencode_basic_auth");
        } catch {
          // Ignore
        }
        showAuthGate("Invalid password — unauthorized.");
      }
    })();
  });

  const initial = await probeAuth();
  if (!initial.ok) {
    basicAuthHeader = null;
    showAuthGate();
    return;
  }
  await bootWorkspace(initial.version);
}
