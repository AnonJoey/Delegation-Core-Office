// delegation-core Agnostic Orchestrator Frontend
// Pure Vanilla JS (Strict CSP) - connects to local dashboard_api.py sidecar.

let apiBase = null;
let apiToken = "";
let currentNotePath = null;
let currentRawMode = false;
let currentNoteContent = "";
// Hash the open note had when it was read (GET /api/vault/note). Sent back on save as expected_hash, so the
// server refuses (HTTP 409) to write over a note that an agent or another window changed in the meantime.
let currentNoteHash = "";
let noteChangedSinceOpened = false;
let isServerActive = true;

// A porta e o token so se sabem depois do main() perguntar ao Tauri (ou ler ?port= e ?token=). Ate 15/12/2026 o
// setupProcesses() buscava antes disso: o pedido saia para "null/api/processes", voltava 401 e a aba Tasks ficava em
// "Error loading tasks" com o token certo (medido no painel_e2e contra um daemon do test-drive). Todo pedido espera
// esta promessa; o main() a resolve com a porta, ou a rejeita quando nao acha a API.
let _resolverApi, _rejeitarApi;
const apiPronta = new Promise((resolve, reject) => { _resolverApi = resolve; _rejeitarApi = reject; });
apiPronta.catch(() => {});

// ── API Helpers ───────────────────────────────────────────────────────────────

// The API rejects every request without the daemon's bearer token.
function authHeaders(extra = {}) {
  return apiToken ? { ...extra, Authorization: `Bearer ${apiToken}` } : extra;
}

// Corpo JSON, ou o erro HTTP legivel: um 502 em HTML virava "JSON.parse: unexpected character" na tela.
async function lerResposta(res, path) {
  if (res.status === 401) avisarTokenRecusado();
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  if (!res.ok) {
    const erro = new Error(body?.error || `${path}: HTTP ${res.status}`);
    erro.status = res.status;
    throw erro;
  }
  if (body === null) throw new Error(`${path}: empty or non-JSON response`);
  return body;
}

async function apiGet(path) {
  await apiPronta;
  const res = await fetch(`${apiBase}${path}`, { headers: authHeaders() });
  return lerResposta(res, path);
}

async function apiPost(path, payload) {
  await apiPronta;
  const res = await fetch(`${apiBase}${path}`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  return lerResposta(res, path);
}

// Com o token errado todas as abas ficavam vazias sem dizer por que (medido em 15/12/2026 com o painel_e2e e um
// token trocado: 401 em todo pedido, nenhuma mensagem na tela). Um aviso so, no topo, enquanto durar.
function avisarTokenRecusado() {
  if (document.getElementById("aviso-api")) return;
  const aviso = document.createElement("div");
  aviso.id = "aviso-api";
  aviso.className = "aviso-api";
  aviso.setAttribute("role", "alert");
  aviso.textContent = "The Delegation Core API refused this window's token (HTTP 401), so the panels stay empty. "
    + "Restart the app; in a browser, open the panel with ?token=<server_token from config.json>.";
  document.body.prepend(aviso);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function paneState(title, hint = "", icon = "") {
  return `<div class="pane-state">
    ${icon ? `<div class="pane-state-icon">${icon}</div>` : ""}
    <div class="pane-state-title">${escapeHtml(title)}</div>
    ${hint ? `<div class="pane-state-hint">${escapeHtml(hint)}</div>` : ""}
  </div>`;
}

// A janela do Tauri aplica style-src 'self' sem 'unsafe-inline' (tauri.conf.json): atributo style no HTML que o
// innerHTML monta nao vale la. Medida e cor que dependem do dado vao num data-* e esta funcao as aplica pelo CSSOM
// (el.style.width = ...), que a CSP permite. Chamar logo depois do innerHTML.
function aplicarEstiloDosDados(raiz) {
  raiz.querySelectorAll("[data-largura], [data-esquerda], [data-cor]").forEach((el) => {
    if (el.dataset.largura) el.style.width = el.dataset.largura;
    if (el.dataset.esquerda) el.style.left = el.dataset.esquerda;
    if (el.dataset.cor) el.style.background = el.dataset.cor;
  });
}

function timeAgo(seconds) {
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
}

// ── Native Window & Server Controls ──────────────────────────────────────────

function setupWindowControls() {
  const minBtn = document.getElementById("win-minimize-btn");
  const maxBtn = document.getElementById("win-maximize-btn");
  const closeBtn = document.getElementById("win-close-btn");

  const invokeFn = window.__TAURI_INTERNALS__?.invoke || window.__TAURI__?.core?.invoke;

  if (minBtn) {
    minBtn.addEventListener("click", async () => {
      if (invokeFn) {
        try { await invokeFn("minimize_window"); } catch (e) { console.error(e); }
      }
    });
  }

  if (maxBtn) {
    maxBtn.addEventListener("click", async () => {
      if (invokeFn) {
        try { await invokeFn("toggle_maximize_window"); } catch (e) { console.error(e); }
      } else {
        if (!document.fullscreenElement) {
          document.documentElement.requestFullscreen().catch(() => {});
        } else {
          document.exitFullscreen().catch(() => {});
        }
      }
    });
  }

  if (closeBtn) {
    closeBtn.addEventListener("click", async () => {
      if (invokeFn) {
        try { await invokeFn("close_window"); } catch (e) { console.error(e); }
      } else {
        window.close();
      }
    });
  }
}

// ── Grimstone v3 Dark / Light Theme (synced with Observatory) ───────────────────

const THEME_STORAGE_KEY = "dc.observatorio.tema";

function temaAtual() {
  try {
    return localStorage.getItem(THEME_STORAGE_KEY) === "claro" ? "claro" : "escuro";
  } catch {
    return "escuro";
  }
}

function aplicarTema(tema) {
  const claro = tema === "claro";
  if (claro) {
    document.documentElement.dataset.tema = "claro";
  } else {
    delete document.documentElement.dataset.tema;
  }
  const btn = document.getElementById("btn-toggle-theme");
  if (btn) {
    btn.setAttribute("aria-pressed", claro ? "true" : "false");
    btn.title = claro ? "Switch to dark theme (Grimstone v3)" : "Switch to light theme (Grimstone v3)";
  }
  try { localStorage.setItem(THEME_STORAGE_KEY, claro ? "claro" : "escuro"); } catch { /* ignore */ }
  const canvas = document.getElementById("graph-canvas");
  if (canvas?.__graph) canvas.__graph._schedule();
}

function setupThemeToggle() {
  aplicarTema(temaAtual());
  const btn = document.getElementById("btn-toggle-theme");
  if (!btn) return;
  btn.addEventListener("click", () => {
    aplicarTema(document.documentElement.dataset.tema === "claro" ? "escuro" : "claro");
  });
}

function setupServerControls() {
  const powerBtn = document.getElementById("server-power-btn");
  const restartBtn = document.getElementById("server-restart-btn");

  if (powerBtn) {
    powerBtn.addEventListener("click", () => {
      isServerActive = !isServerActive;
      const sbStatus = document.getElementById("sb-status-val");
      const sbDot = document.getElementById("sb-status-dot");
      if (isServerActive) {
        powerBtn.classList.add("is-on");
        powerBtn.classList.remove("is-off");
        powerBtn.querySelector(".btn-text").textContent = "Server ON";
        if (sbStatus) sbStatus.textContent = "Online";
        if (sbDot) { sbDot.classList.add("online"); sbDot.classList.remove("offline"); }
        refreshStatus();
        refreshClients();
      } else {
        powerBtn.classList.remove("is-on");
        powerBtn.classList.add("is-off");
        powerBtn.querySelector(".btn-text").textContent = "Server OFF";
        if (sbStatus) sbStatus.textContent = "Paused";
        if (sbDot) { sbDot.classList.remove("online"); sbDot.classList.add("offline"); }
        document.getElementById("status-fields").innerHTML = `<span class="muted">Server Paused</span>`;
      }
    });
  }

  if (restartBtn) {
    restartBtn.addEventListener("click", async () => {
      const icon = restartBtn.querySelector("svg");
      if (icon) icon.style.animation = "spin 0.8s linear infinite";
      restartBtn.disabled = true;
      try {
        try { await apiPost("/api/llama/stop", {}); } catch (e) {}
        await new Promise((r) => setTimeout(r, 800));
        await refreshStatus();
        await refreshClients();
        await loadNotesBrowser();
        await initVaultGraph();
      } catch (e) {
        console.error("Restart error:", e);
      } finally {
        if (icon) icon.style.animation = "";
        restartBtn.disabled = false;
      }
    });
  }
}

// ── Modal dialogs ────────────────────────────────────────────────────────────
// The two dialogs (new process, settings) were shown by clearing [hidden] and nothing else: the focus
// stayed on the page behind, Tab walked out of the dialog, Escape did nothing and closing left the focus
// on the page body. openModal and closeModal give them the behaviour that role="dialog" declares.
let modalReturnFocus = null;

function modalFocusables(modal) {
  return [...modal.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
    .filter((e) => !e.disabled && e.getClientRects().length > 0);
}

// `opener` is the control the focus goes back to. It is passed in because a webview that does not
// focus a button on a mouse click (WKWebView follows that macOS convention) leaves the body as the
// active element.
function openModal(modal, first = null, opener = null) {
  modalReturnFocus = opener || document.activeElement;
  modal.hidden = false;
  (first || modalFocusables(modal)[0])?.focus();
}

// What holds the keyboard: an open dialog, or the first-open screen. While there is one, the page
// behind does not answer its own shortcuts (Ctrl+1..9, Ctrl+Tab, Ctrl+\).
function keyboardHolder() {
  return [...document.querySelectorAll(".modal-backdrop")].find((m) => !m.hidden)
    || document.querySelector(".primeira-abertura:not([hidden])");
}

function closeModal(modal) {
  if (modal.hidden) return;
  modal.hidden = true;
  if (modalReturnFocus?.isConnected) modalReturnFocus.focus();
  modalReturnFocus = null;
}

function setupModalKeys() {
  document.addEventListener("keydown", (ev) => {
    const dialog = [...document.querySelectorAll(".modal-backdrop")].find((m) => !m.hidden);
    // The first-open screen covers the whole page and is not something to dismiss: it keeps Tab, as
    // a dialog does, and ignores Escape. Behind it sit the ribbon and the window buttons, hidden but
    // still in the tab order (27 of the 29 stops on the page, measured on a computer with no vault).
    const modal = dialog || document.querySelector(".primeira-abertura:not([hidden])");
    if (!modal) return;
    if (ev.key === "Escape") {
      if (!dialog) return;
      ev.preventDefault();
      closeModal(modal);
      return;
    }
    if (ev.key !== "Tab" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const stops = modalFocusables(modal);
    if (!stops.length) {
      ev.preventDefault();
      return;
    }
    const first = stops[0];
    const last = stops[stops.length - 1];
    const inside = modal.contains(document.activeElement);
    if (!inside || (!ev.shiftKey && document.activeElement === last)) {
      ev.preventDefault();
      first.focus();
    } else if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault();
      last.focus();
    }
  });
}

// ── System Status & Telemetry ────────────────────────────────────────────────

// Filled when it is up, hollow when it is missing, hollow and thin when this mode does not use it:
// the shape carries the state, because the two hues sit 1.29:1 apart on the dark theme.
function dot(ok, unused = false) {
  return `<span class="dot ${ok ? "ok" : unused ? "off" : "bad"}"></span>`;
}

function stat(label, valueHtml, hint = "") {
  const title = hint ? ` title="${escapeHtml(hint)}"` : "";
  return `<span class="stat"${title}><span class="stat-label">${label}</span>${valueHtml}</span>`;
}

let llamaTogglePending = false;

function updateLlamaButton(llamaState) {
  const btn = document.getElementById("llama-toggle-btn");
  if (llamaTogglePending) return;
  btn.disabled = false;
  const isOnline = llamaState === "online" || llamaState === "unhealthy";
  btn.dataset.action = isOnline ? "stop" : "start";
  btn.querySelector(".btn-text").textContent = isOnline ? "Stop llama.cpp" : "Start llama.cpp";
}

async function refreshStatus() {
  if (!isServerActive) return;
  const el = document.getElementById("status-fields");
  try {
    const s = await apiGet("/api/status");
    // Agent mode runs with no local model (Settings says so), so a missing binary, model or server is
    // the expected state there: it is shown as a fact, without the fault mark.
    const semLlama = s.engine_mode === "agent";
    const dica = semLlama ? "Not used in agent mode: synthesis is delegated to the calling agent." : "";
    el.innerHTML = [
      stat("Vault", `${dot(s.vault_ok)}${s.vault_ok ? "ok" : "missing"}`),
      stat("Binary", `${dot(s.binary_ok, semLlama)}${s.binary_ok ? "ok" : "missing"}`, dica),
      stat("Model", `${dot(s.model_ok, semLlama)}${s.model_ok ? "ok" : "missing"}`, dica),
      stat("llama.cpp", `${dot(s.llama_state === "online", semLlama)}${escapeHtml(s.llama_state)}`, dica),
      stat("Indexed", escapeHtml(s.indexed_notes ?? s.chroma_indexed_notes ?? "not reported"),
        "Notes in the search index. The vault can hold more than this until a reindex runs."),
      stat("Mode", escapeHtml(s.engine_mode)),
      stat("Synth", s.synthesis_enabled ? "on" : "off"),
    ].join("");

    try {
      const cs = await apiGet("/api/cores/status");
      if (cs && cs.cores_active) {
        el.innerHTML += stat("Cores", `${dot(true)}${cs.cores_active.length}`);
        if (cs.skills?.total_indexed) {
          el.innerHTML += stat("Skills", `${cs.skills.total_indexed}`);
        }
      }
    } catch { /* ignore */ }

    const badge = document.getElementById("brand-badge");
    if (badge && s.version) badge.textContent = `Office v${s.version}`;

    // Sync bottom statusbar with real values from /api/status.
    const sbVault = document.getElementById("sb-vault-val");
    if (sbVault) {
      const vaultName = s.vault_path ? s.vault_path.split(/[\\/]/).filter(Boolean).pop() : "--";
      sbVault.textContent = vaultName || "--";
    }
    const sbNotes = document.getElementById("sb-notes-val");
    const nIndexed = s.indexed_notes ?? s.chroma_indexed_notes;
    if (sbNotes && nIndexed != null) sbNotes.textContent = `${nIndexed} indexed`;
    const sbModel = document.getElementById("sb-model-val");
    if (sbModel && s.bge_model) sbModel.textContent = s.bge_model;
    const sbEngine = document.getElementById("sb-engine-val");
    if (sbEngine && s.engine_mode) sbEngine.textContent = s.engine_mode;
    const sbStatus = document.getElementById("sb-status-val");
    if (sbStatus) sbStatus.textContent = "Online";
    const sbDot = document.getElementById("sb-status-dot");
    if (sbDot) { sbDot.classList.add("online"); sbDot.classList.remove("offline"); }

    updateLlamaButton(s.llama_state);
  } catch (e) {
    el.innerHTML = `<span class="muted">status unavailable, retrying</span>`;
    const sbStatus = document.getElementById("sb-status-val");
    if (sbStatus) sbStatus.textContent = "Offline";
    const sbDot = document.getElementById("sb-status-dot");
    if (sbDot) { sbDot.classList.remove("online"); sbDot.classList.add("offline"); }
  }
}

async function toggleLlama() {
  const btn = document.getElementById("llama-toggle-btn");
  const action = btn.dataset.action;
  llamaTogglePending = true;
  btn.disabled = true;
  btn.querySelector(".btn-text").textContent = action === "start" ? "Starting…" : "Stopping…";
  try {
    await apiPost(`/api/llama/${action}`, {});
  } catch (e) {
    alert(`Could not ${action} llama.cpp: ${e.message}`);
  }
  llamaTogglePending = false;
  setTimeout(refreshStatus, action === "start" ? 3000 : 1500);
}

// ── Connected MCP Clients ────────────────────────────────────────────────────

async function refreshClients() {
  if (!isServerActive) return;
  const el = document.getElementById("clients-list");
  const fleetGrid = document.getElementById("fleet-grid");

  try {
    const { clients } = await apiGet("/api/clients");
    if (!clients.length) {
      el.innerHTML = `<span class="muted">no clients connected</span>`;
      if (fleetGrid) {
        fleetGrid.innerHTML = paneState("No Connected MCP Clients", "No active MCP client sessions detected.", "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M12 2a10 10 0 0 1 10 10'></path><path d='M12 8a6 6 0 0 1 6 6'></path><circle cx='6' cy='18' r='3'></circle></svg>");
      }
      return;
    }

    el.innerHTML = clients
      .map(
        (c) => `
      <span class="client-chip">
        <span class="client-name">${escapeHtml(c.client_name ?? "unknown")}</span>
        <span class="client-meta">v${escapeHtml(c.client_version ?? "?")} · ${c.tool_calls} calls · ${timeAgo(c.seconds_since_active)}</span>
      </span>`
      )
      .join("");

    if (fleetGrid) {
      fleetGrid.innerHTML = clients
        .map(
          (c) => `
        <div class="fleet-card">
          <div class="fleet-card-header">
            <span class="dot ok"></span>
            <span class="fleet-client-name">${escapeHtml(c.client_name ?? "Unknown Client")}</span>
            <span class="count">v${escapeHtml(c.client_version ?? "1.0")}</span>
          </div>
          <div class="fleet-card-meta">
            PID: <code>${c.pid}</code> · Active: ${timeAgo(c.seconds_since_active)}
          </div>
          <div class="fleet-card-uso">
            <strong>${c.tool_calls}</strong> MCP tool invocations recorded this session.
          </div>
        </div>`
        )
        .join("");
    }
  } catch (e) {
    el.innerHTML = `<span class="muted">clients unavailable, retrying</span>`;
  }
}

// ── Tab Navigation ───────────────────────────────────────────────────────────

const TAB_STORAGE_KEY = "dc.activeTab";

function tabButtons() {
  return Array.from(document.querySelectorAll(".ribbon .ribbon-btn[data-tab]"));
}

/** Slide the marker to sit alongside the active ribbon button. */
function moveTabIndicator(btn) {
  const indicator = document.getElementById("tab-indicator");
  if (!indicator || !btn) return;
  indicator.style.height = `${btn.offsetHeight}px`;
  indicator.style.transform = `translateY(${btn.offsetTop}px)`;
}

const DOCK_TITLES = {
  notes: "Vault",
  tasks: "Processes",
  search: "Search",
  fleet: "MCP Connections",
  skills: "Skills Studio",
  multimodal: "Documents",
  telemetry: "Host Telemetry",
  vigia: "Vigia",
  instancia: "Instance",
  logs: "Logs",
};

const MAIN_FOR = {
  notes: "notes",
  search: "notes",
  tasks: "tasks",
  fleet: "fleet",
  skills: "skills",
  multimodal: "multimodal",
  telemetry: "telemetry",
  vigia: "vigia",
  instancia: "instancia",
  logs: "logs",
};

function activateTab(name, { persist = true, load = true } = {}) {
  const btn = tabButtons().find((b) => b.dataset.tab === name);
  const panel = document.getElementById(`tab-${MAIN_FOR[name] || name}`);
  if (!btn || !panel) return false;

  document.querySelectorAll(".dock-panel").forEach((d) => d.classList.remove("active"));
  const dock = document.getElementById(`dock-${name}`) || buildDockIndex(panel);
  if (dock) dock.classList.add("active");
  // A tab with nothing to put in the dock gives the column back to its content.
  document.getElementById("left-dock")?.classList.toggle("sem-conteudo", !dock);
  const dockTitle = document.getElementById("dock-title");
  if (dockTitle) dockTitle.textContent = DOCK_TITLES[name] || name;
  if (load) {
    if (name === "fleet") refreshMcpConnections();
    if (name === "vigia") { refreshVigia(); carregarAprovacoes(); carregarChamadas(); }
    if (name === "instancia") refreshInstancia();
    if (name === "logs") refreshLogs();
    if (name === "skills") refreshSkillsStudio();
    if (name === "multimodal") refreshMultimodalStudio();
    if (name === "telemetry") refreshTelemetryStudio();
  }

  tabButtons().forEach((b) => {
    const on = b === btn;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.tabIndex = on ? 0 : -1;
  });
  document.querySelectorAll(".tab-content").forEach((c) => c.classList.remove("active"));
  panel.classList.add("active");

  moveTabIndicator(btn);
  if (persist) {
    try { localStorage.setItem(TAB_STORAGE_KEY, name); } catch { /* private mode */ }
  }
  return true;
}

// Vigia, Instance and Logs are one scrolling page each and never had a dock panel, so the 260px column
// stood empty beside them. A page with two or more cards gets an index of its sections there; a page
// with fewer (Logs) returns null and activateTab hides the column.
const dockIndexWatched = new WeakSet();

function buildDockIndex(panel) {
  const dock = document.getElementById("dock-indice");
  const list = document.getElementById("dock-indice-lista");
  if (!dock || !list) return null;
  const cards = [...panel.querySelectorAll(".vigia-card")].filter((c) => c.querySelector("h3"));
  if (cards.length < 2) return null;
  list.innerHTML = cards.map((c, i) =>
    `<button type="button" class="dock-indice-item" data-secao="${i}">${escapeHtml(c.querySelector("h3").textContent.trim())}</button>`).join("");
  const items = [...list.querySelectorAll(".dock-indice-item")];
  const mark = (i) => items.forEach((b, j) => {
    if (j === i) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
  });
  // A click names its section outright. The page cannot always bring that card to the top (the last
  // ones never get there, and "Last tool calls" ended marked as "Schedule"), so the mark stays where
  // the click put it until the reader scrolls by hand.
  let held = null;
  items.forEach((b, i) => b.addEventListener("click", () => {
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    held = i;
    mark(i);
    cards[i].scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
  }));
  const scroller = panel.querySelector(".fleet-inspector") || panel;
  const follow = () => {
    if (!dock.classList.contains("active") || list.firstChild !== items[0]) return;
    if (held != null) { mark(held); return; }
    // The current section is the last card whose top has passed the top of the scrolling page; at the
    // end of the page it is the last card, which cannot pass it.
    const line = scroller.getBoundingClientRect().top + 24;
    const tops = cards.map((c) => c.getBoundingClientRect().top);
    let current = 0;
    tops.forEach((t, i) => { if (t <= line) current = i; });
    const atEnd = scroller.scrollTop > 0 && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2;
    if (atEnd) current = cards.length - 1;
    // Cards side by side share a top: the section is the first of that row.
    while (current > 0 && Math.abs(tops[current - 1] - tops[current]) < 2) current -= 1;
    mark(current);
  };
  if (!dockIndexWatched.has(scroller)) {
    dockIndexWatched.add(scroller);
    scroller.addEventListener("scroll", () => scroller.dockIndexFollow?.(), { passive: true });
    for (const gesture of ["wheel", "touchmove", "keydown", "mousedown"]) {
      scroller.addEventListener(gesture, () => scroller.dockIndexRelease?.(), { passive: true });
    }
  }
  scroller.dockIndexFollow = follow;
  scroller.dockIndexRelease = () => { held = null; };
  // The page keeps its scroll position between visits, so the mark is read from it, once the tab
  // is on screen, instead of going back to the first section.
  mark(0);
  requestAnimationFrame(follow);
  return dock;
}

function cycleTab(step) {
  const btns = tabButtons();
  const i = btns.findIndex((b) => b.classList.contains("active"));
  if (i === -1) return;
  // wrap in both directions, so Ctrl+Shift+Tab from the first lands on the last
  const next = btns[(i + step + btns.length) % btns.length];
  activateTab(next.dataset.tab);
}

// Collapsing the graph pane, as Obsidian collapses a dock. The state persists,
// because a pane you deliberately hid should stay hidden across restarts.
const GRAPH_PANE_KEY = "dc.graphPaneCollapsed";

// Under this width the three columns do not fit: the ribbon (48 px), the navigator (260), the two
// handles (10), the 480 px the content keeps (styles.css, .main) and the graph at its 220 px minimum
// add up to 1018. In a narrow window the graph starts closed whatever was saved; opened by hand, it
// takes the navigator's place until it is closed or the window widens. Neither touches the saved
// choice, which is about the wide window.
const NARROW_WINDOW_QUERY = "(max-width: 1017px)";
let narrowWindow = null;
let graphPaneCollapsedChoice = false;
let graphPaneOpenWhileNarrow = false;

function applyGraphPane() {
  const pane = document.getElementById("graph-pane");
  const btn = document.getElementById("btn-toggle-graph-pane");
  if (!pane) return;
  const narrow = Boolean(narrowWindow?.matches);
  const collapsed = narrow ? !graphPaneOpenWhileNarrow : graphPaneCollapsedChoice;
  pane.classList.toggle("collapsed", collapsed);
  document.getElementById("left-dock")?.classList.toggle("cede-ao-grafo", narrow && !collapsed);
  if (btn) {
    btn.classList.toggle("collapsed", collapsed);
    btn.setAttribute("aria-pressed", collapsed ? "true" : "false");
  }
  // No manual canvas resize here: ForceGraph already observes its own parent, and
  // going from display:none back to visible fires that observer on its own.
}

function setGraphPaneCollapsed(collapsed) {
  if (narrowWindow?.matches) {
    graphPaneOpenWhileNarrow = !collapsed;
  } else {
    graphPaneCollapsedChoice = collapsed;
    try { localStorage.setItem(GRAPH_PANE_KEY, collapsed ? "1" : "0"); } catch { /* ignore */ }
  }
  applyGraphPane();
}

function setupGraphPaneToggle() {
  const btn = document.getElementById("btn-toggle-graph-pane");
  if (!btn) return;
  try { graphPaneCollapsedChoice = localStorage.getItem(GRAPH_PANE_KEY) === "1"; } catch { /* ignore */ }
  narrowWindow = window.matchMedia(NARROW_WINDOW_QUERY);
  narrowWindow.addEventListener("change", () => {
    graphPaneOpenWhileNarrow = false;
    applyGraphPane();
  });
  applyGraphPane();

  btn.addEventListener("click", () => {
    setGraphPaneCollapsed(!document.getElementById("graph-pane").classList.contains("collapsed"));
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
      if (keyboardHolder()) return;
      e.preventDefault();
      setGraphPaneCollapsed(!document.getElementById("graph-pane").classList.contains("collapsed"));
    }
  });
}

function setupNavigation() {
  tabButtons().forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.dataset.tab));
  });

  document.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || keyboardHolder()) return;
    if (e.key === "Tab") {
      e.preventDefault();
      cycleTab(e.shiftKey ? -1 : 1);
      return;
    }
    // Ctrl+1..9 jumps straight to a tab, as in Obsidian and every browser
    const n = Number(e.key);
    if (Number.isInteger(n) && n >= 1 && n <= 9) {
      const btn = tabButtons()[n - 1];
      if (btn) {
        e.preventDefault();
        activateTab(btn.dataset.tab);
      }
    }
  });

  // Restore the tab from last run; fall back to whichever is marked active in the
  // markup if the stored one no longer exists.
  let restored = false;
  try {
    const saved = localStorage.getItem(TAB_STORAGE_KEY);
    if (saved) restored = activateTab(saved, { persist: false, load: false });
  } catch { /* ignore */ }
  if (!restored) {
    const current = tabButtons().find((b) => b.classList.contains("active")) || tabButtons()[0];
    if (current) activateTab(current.dataset.tab, { persist: false, load: false });
  }

  // The indicator is positioned from measured geometry, so it has to be
  // recomputed whenever that geometry can change.
  const nav = document.querySelector(".ribbon");
  if (nav && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => {
      const active = tabButtons().find((b) => b.classList.contains("active"));
      moveTabIndicator(active);
    }).observe(nav);
  }

  setupGraphPaneToggle();

  document.getElementById("btn-toggle-vault-graph").addEventListener("click", () => switchGraphMode("vault"));
  document.getElementById("btn-toggle-code-graph").addEventListener("click", () => switchGraphMode("code"));
}

function switchGraphMode(mode) {
  const btnVault = document.getElementById("btn-toggle-vault-graph");
  const btnCode = document.getElementById("btn-toggle-code-graph");
  const vaultView = document.getElementById("vault-graph-view");
  const codeView = document.getElementById("code-graph-view");
  const indicator = document.getElementById("graph-type-indicator");

  if (mode === "vault") {
    btnVault.classList.add("active");
    btnCode.classList.remove("active");
    vaultView.hidden = false;
    codeView.hidden = true;
    indicator.textContent = "Wikilinks Network";
  } else {
    btnCode.classList.add("active");
    btnVault.classList.remove("active");
    codeView.hidden = false;
    vaultView.hidden = true;
    indicator.textContent = "Code AST (Graphify)";
    loadCodeGraphs();
  }
}

// ── Knowledge Vault Browser & Markdown Reader ────────────────────────────────

let vaultDirs = null;          // [{path, name, depth, count}], 25 entries here
let collapsedDirs = new Set();  // dir paths the user folded shut
let currentListing = null;      // {dir, total, offset, notes, has_more}
const notesByDir = new Map();   // dir -> listing, filled lazily as folders open
let findResults = null;         // literal-search results, when the filter is active
let selectedFolder = null;
const NOTES_PAGE = 200;

// ── Vault explorer ───────────────────────────────────────────────────────────
// One tree, folders and notes together, the way Obsidian does it: a note lives
// inside the folder that holds it rather than in a second list that only shows
// whichever folder is selected. Two lists meant the answer to "what is in here"
// was split across two panes, and only one directory could ever be open.
//
// The server hands back a flat, pre-ordered directory list with depth already
// computed. Rendering nests it: a folder's subfolders are drawn before its
// notes, so opening a folder reads top-down as folders-then-files.
//
// Notes are fetched per directory the first time it opens and cached. Loading
// every note up front is not an option here — this vault has 3600 notes across
// 25 directories, most of them generated articles nobody expands.

function buildDirTree(dirs) {
  const byPath = new Map(dirs.map((d) => [d.path, { ...d, children: [] }]));
  const roots = [];
  for (const d of dirs) {
    const node = byPath.get(d.path);
    const parent = nearestListedAncestor(byPath, d.path);
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}

// The immediate parent is not guaranteed to be in the list: this vault has
// `Projects/FITapp/audits` at depth 2 with no `Projects/FITapp` entry, because a
// directory holding only subdirectories and no notes of its own is not listed.
// Looking up the literal parent leaves such a folder orphaned, and an orphan
// becomes a root — which silently moved `audits` out from under `Projects` and
// down to the bottom of the tree. Climb to the nearest ancestor that does exist.
// Indentation still uses the server's depth, so the missing level reads as a gap
// rather than pretending the folder sits one level up.
function nearestListedAncestor(byPath, path) {
  const parts = path.split("/");
  for (let i = parts.length - 1; i >= 1; i--) {
    const found = byPath.get(parts.slice(0, i).join("/"));
    if (found) return found;
  }
  return null;
}

// Indentation is a class, not a style attribute. This app ships a CSP of
// `style-src 'self'` with no 'unsafe-inline', and WebKit drops inline style
// attributes outright under it — which is why the folder tree has never actually
// been indented: the original renderer set padding-left inline and the browser
// discarded it silently, with no console error and no visual clue beyond a flat
// list. Loosening the CSP to buy back one padding value would be the wrong
// trade, so depth ships as a class with the values in the stylesheet.
//
// Depth is clamped because the classes are enumerated there; a vault nested
// deeper than this keeps rendering, it just stops indenting further.
const MAX_INDENT_DEPTH = 8;

function indentClass(depth) {
  return `indent-${Math.min(depth, MAX_INDENT_DEPTH)}`;
}

function explorerRows(nodes, out) {
  for (const n of nodes) {
    const expanded = !collapsedDirs.has(n.path);
    const expandable = n.children.length > 0 || n.count > 0;
    const caret = expandable ? (expanded ? "▾" : "▸") : "&nbsp;";
    out.push(`<div class="list-item dir-row ${indentClass(n.depth)} ${n.path === selectedFolder ? "active" : ""}"
      data-folder="${escapeHtml(n.path)}" tabindex="-1"
      role="treeitem"${expandable ? ` aria-expanded="${expanded}"` : ""}>
      <span class="dir-caret">${caret}</span>
      ${escapeHtml(n.name)} <span class="count">${n.count}</span>
    </div>`);

    if (!expanded) continue;
    explorerRows(n.children, out);

    const listing = notesByDir.get(n.path);
    if (!listing) {
      // Only claim to be loading when there is something to load; a directory
      // whose count is 0 is a container for subfolders and never fetches.
      if (n.count > 0) {
        out.push(`<div class="explorer-hint ${indentClass(n.depth + 1)}">Loading…</div>`);
      }
      continue;
    }
    for (const note of listing.notes) {
      out.push(`<div class="list-item note-row ${indentClass(n.depth + 1)} ${note.path === currentNotePath ? "active" : ""}"
        data-path="${escapeHtml(note.path)}" tabindex="-1"
        role="treeitem">${escapeHtml(note.title)}</div>`);
    }
    if (listing.error) {
      out.push(`<div class="list-item ${indentClass(n.depth + 1)}">Could not load: ${escapeHtml(listing.error)}</div>`);
    }
    if (listing.has_more) {
      const shown = listing.offset + listing.notes.length;
      out.push(`<button class="list-more ${indentClass(n.depth + 1)}" data-more="${escapeHtml(n.path)}"
        data-shown="${shown}">Load more (${shown} of ${listing.total})</button>`);
    }
  }
}

// ── Explorer keyboard ────────────────────────────────────────────────────────
// role="tree" promises one tab stop and arrow keys. Every row used to be a tab stop of its own (33 of
// them with one folder open on a 66-note vault), the arrows did nothing, and opening a folder with
// Enter dropped the focus to the page, because the rows are rebuilt on every change.
function explorerRowList(el) {
  return [...el.querySelectorAll(".list-item, .list-more")];
}

function explorerRowKey(row) {
  const d = row?.dataset;
  if (!d) return null;
  if (d.folder != null) return `d:${d.folder}`;
  if (d.path != null) return `n:${d.path}`;
  if (d.more != null) return `m:${d.more}`;
  return null;
}

function setExplorerTabStop(el, row) {
  explorerRowList(el).forEach((r) => { r.tabIndex = r === row ? 0 : -1; });
}

// The folder a row sits in, read from its path. The indent class would not do: it stops at depth 8,
// so a note nine folders deep would jump to its grandparent. The climb is the one of
// nearestListedAncestor: a folder with no notes of its own has no row.
function explorerParentRow(rows, row) {
  const d = row.dataset;
  const parts = (d.more != null ? `${d.more}/` : d.folder ?? d.path ?? "").split("/");
  for (let i = parts.length - 1; i >= 1; i--) {
    const dir = parts.slice(0, i).join("/");
    const found = rows.find((r) => r.dataset.folder === dir);
    if (found) return found;
  }
  return undefined;
}

function onExplorerKeydown(ev) {
  if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
  const el = ev.currentTarget;
  const row = ev.target.closest?.(".list-item, .list-more");
  if (!row || !el.contains(row)) return;
  const rows = explorerRowList(el);
  const i = rows.indexOf(row);
  const go = (r) => { if (r) { setExplorerTabStop(el, r); r.focus(); } };
  const isDir = row.classList.contains("dir-row");
  const state = row.getAttribute("aria-expanded");
  if (ev.key === "ArrowDown") go(rows[i + 1]);
  else if (ev.key === "ArrowUp") go(rows[i - 1]);
  else if (ev.key === "Home") go(rows[0]);
  else if (ev.key === "End") go(rows[rows.length - 1]);
  else if (ev.key === "ArrowRight" && isDir && state === "false") toggleFolder(row.dataset.folder);
  else if (ev.key === "ArrowRight" && isDir && state === "true") go(rows[i + 1]);
  else if (ev.key === "ArrowLeft" && isDir && state === "true") toggleFolder(row.dataset.folder);
  else if (ev.key === "ArrowLeft") go(explorerParentRow(rows, row));
  else if (ev.key === " " && !row.matches("button")) row.click();
  else return;
  ev.preventDefault();
}

function renderExplorer() {
  const el = document.getElementById("explorer");
  if (!el || !vaultDirs) return;
  // Every render replaces the rows, so the one that had keyboard focus is found again by what it stands
  // for (a folder, a note, a "load more") and focused once the new rows are in.
  const focusKey = el.contains(document.activeElement) ? explorerRowKey(document.activeElement) : null;
  const focusIndex = focusKey ? explorerRowList(el).indexOf(document.activeElement) : -1;

  // The filter searches the whole vault server-side, so its hits are a flat list
  // that belongs to no one directory — the tree is set aside while it is active
  // rather than trying to graft unrelated paths into it.
  if (findResults) {
    el.innerHTML = findResults.results.length
      ? findResults.results.map((n) => `<div class="list-item note-row" data-path="${escapeHtml(n.path)}" tabindex="-1" role="treeitem">
          ${escapeHtml(n.title)}<span class="note-dir">${escapeHtml(n.path.split("/").slice(0, -1).join("/"))}</span>
        </div>`).join("")
      : paneState("No matches", "No note title or path contains that text.");
  } else if (!vaultDirs.length) {
    el.innerHTML = paneState("No folders", "The vault has no notes yet.");
  } else {
    const rows = [];
    explorerRows(buildDirTree(vaultDirs), rows);
    el.innerHTML = rows.join("");
  }

  el.querySelectorAll(".dir-row").forEach((row) => {
    const open = () => toggleFolder(row.dataset.folder);
    row.addEventListener("click", open);
    row.addEventListener("keydown", (ev) => { if (ev.key === "Enter") open(); });
  });
  el.querySelectorAll(".note-row").forEach((row) => {
    const open = () => selectNote(row.dataset.path, row);
    row.addEventListener("click", open);
    row.addEventListener("keydown", (ev) => { if (ev.key === "Enter") open(); });
  });
  el.querySelectorAll("[data-more]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      loadNotes(btn.dataset.more, Number(btn.dataset.shown), true);
    });
  });

  // One tab stop for the whole tree (roving tabindex); the arrow keys move inside it.
  const rows = explorerRowList(el);
  let kept = null;
  if (focusKey) {
    const same = rows.find((r) => explorerRowKey(r) === focusKey);
    const atPlace = rows[Math.min(focusIndex, rows.length - 1)] || null;
    // "Load more" gives way to the notes it loaded: the focus goes to the first of them, the row now
    // at the button's place, not to the next button 200 rows below. A row that is gone hands the
    // focus to the one at its place.
    kept = focusKey.startsWith("m:") && same !== atPlace ? atPlace : (same || atPlace);
  }
  const stop = kept || el.querySelector(".note-row.active") || el.querySelector(".dir-row.active") || rows[0];
  if (stop) setExplorerTabStop(el, stop);
  // Without scrolling: the reader is already looking at this row, and a redraw is no reason to move
  // the list (with the focus on "Load more" it jumped 6567 px on a folder of 463 notes).
  if (focusKey && stop) stop.focus({ preventScroll: true });
  if (!el.dataset.keys) {
    el.dataset.keys = "1";
    el.addEventListener("keydown", onExplorerKeydown);
    el.addEventListener("focusin", (ev) => {
      const row = ev.target.closest?.(".list-item, .list-more");
      if (row) setExplorerTabStop(el, row);
    });
  }
}

// Kept as the name the rest of the file calls; both lists are one tree now.
function renderNoteList() { renderExplorer(); }

function toggleFolder(dir) {
  selectedFolder = dir;
  if (collapsedDirs.has(dir)) collapsedDirs.delete(dir);
  else collapsedDirs.add(dir);
  renderExplorer();
  // Fetch on first open only; the cache is what makes reopening instant.
  if (!collapsedDirs.has(dir) && (!notesByDir.has(dir) || notesByDir.get(dir).failed)) loadNotes(dir);
}

async function loadNotesBrowser() {
  const explorer = document.getElementById("explorer");
  try {
    const data = await apiGet("/api/vault/tree");
    vaultDirs = data.directories || [];
  } catch (e) {
    if (explorer) explorer.innerHTML = paneState("Vault unavailable", "Could not load the directory tree.");
    return;
  }
  // Everything starts folded except the directory opened below. The tree now
  // carries notes, and expanding a directory fetches them — unfolding the whole
  // vault on load would be 25 requests for lists nobody has asked to see.
  // Generated code-graph articles are the extreme case: thousands of articles
  // under <folder>/graphs/<name>/.
  vaultDirs.forEach((d) => collapsedDirs.add(d.path));
  renderExplorer();
  if (vaultDirs.length) selectFolder(vaultDirs[0].path);
}

async function loadNotes(dir, offset = 0, append = false) {
  try {
    const data = await apiGet(`/api/vault/notes?dir=${encodeURIComponent(dir)}&offset=${offset}&limit=${NOTES_PAGE}`);
    if (data.error) throw new Error(data.error);
    const prev = notesByDir.get(dir);
    const listing = append && prev
      ? { ...data, notes: prev.notes.concat(data.notes), offset: 0 }
      : data;
    notesByDir.set(dir, listing);
    currentListing = listing;
  } catch (e) {
    // A failed "Load more" keeps the notes already listed. The failure of the
    // first page is kept too, marked, so a re-render does not ask again;
    // reopening the folder does.
    const prev = append && notesByDir.get(dir);
    const listing = {
      ...(prev || { dir, total: 0, offset: 0, notes: [], has_more: false }),
      failed: !prev, error: String(e.message || e),
    };
    notesByDir.set(dir, listing);
    currentListing = listing;
  }
  renderExplorer();
}

function selectFolder(dir) {
  // Reveal the directory rather than merely marking it: an ancestor left folded
  // would otherwise "select" a row that is not on screen.
  selectedFolder = dir;
  const parts = dir.split("/");
  for (let i = 1; i <= parts.length; i++) collapsedDirs.delete(parts.slice(0, i).join("/"));
  renderExplorer();
  if (!notesByDir.has(dir) || notesByDir.get(dir).failed) loadNotes(dir);
}

function setupNotesFilter() {
  const input = document.getElementById("notes-filter");
  let timer = null;
  let pedido = 0;   // a resposta que chega depois de o campo mudar nao troca a lista
  input.addEventListener("input", () => {
    const q = input.value.trim();
    const meu = ++pedido;
    clearTimeout(timer);
    // Debounced because this is a server round-trip now, not a local filter.
    timer = setTimeout(async () => {
      if (!q) {
        findResults = null;
        renderNoteList();
        return;
      }
      let achado;
      try {
        achado = await apiGet(`/api/vault/find?q=${encodeURIComponent(q)}&limit=100`);
      } catch (e) {
        achado = { results: [], count: 0 };
      }
      if (meu !== pedido) return;
      findResults = achado;
      renderNoteList();
    }, 180);
  });
}

async function selectNoteByTitle(target) {
  // Literal lookup: the semantic endpoint cannot be trusted to return an exact
  // title — one written minutes earlier did not make its own top 3.
  try {
    // The whole target first: an old file name can carry a `#`. Then `[[note#section]]` opens the note.
    for (const title of new Set([target, target.split("#")[0].trim()])) {
      const data = title ? await apiGet(`/api/vault/find?q=${encodeURIComponent(title)}&limit=1`) : {};
      if (data.results && data.results.length) return selectNote(data.results[0].path, null);
    }
  } catch (e) {
    /* nothing to open */
  }
}

// Backlinks were always computed server-side (linker.inject_backlinks writes
// them into note bodies on every write) but never shown as a relation, so a
// reader saw only whatever text happened to be in the note. Half the
// hand-written notes here have inbound links, so this is not a corner feature.
async function renderNoteLinks(path) {
  const el = document.getElementById("note-links");
  if (!el) return;
  el.hidden = true;
  el.innerHTML = "";
  let data;
  try {
    data = await apiGet(`/api/vault/backlinks?path=${encodeURIComponent(path)}`);
  } catch (e) {
    if (currentNotePath === path) {
      el.textContent = `Could not load the links: ${e.message || e}`;
      el.hidden = false;
    }
    return;
  }
  if (data.error) return;
  // The note may have been switched while this request was in flight.
  if (currentNotePath !== path) return;
  if (!data.inbound.length && !data.outbound.length) return;

  const section = (title, rows) =>
    rows.length
      ? `<div class="note-links-group"><h4>${title}</h4>${rows.join("")}</div>`
      : "";

  const inbound = data.inbound.map(
    (n) => `<a class="note-link-row" data-path="${escapeHtml(n.path)}">${escapeHtml(n.title)}</a>`
  );
  // Broken targets are shown, not dropped: a note pointing at something that no
  // longer exists would otherwise look well-connected.
  const outbound = data.outbound.map((o) =>
    o.broken
      ? `<span class="note-link-row broken" title="No note with this name">${escapeHtml(o.target)} (missing)</span>`
      : `<a class="note-link-row" data-path="${escapeHtml(o.path)}">${escapeHtml(o.target)}</a>`
  );

  el.innerHTML =
    section(`Linked from (${data.inbound_count})`, inbound) +
    section(`Links to (${data.outbound.length})`, outbound);
  el.hidden = false;
  el.querySelectorAll("a.note-link-row").forEach((a) => {
    a.addEventListener("click", () => selectNote(a.dataset.path, null));
  });
}

async function selectNote(path, el) {
  // Leaving edit mode on switch: otherwise the editor keeps the previous note's
  // text while the header shows the new one, and Save would overwrite the wrong
  // file with it.
  if (editing) keepDraft();
  const hist = document.getElementById("note-history");
  if (hist) hist.hidden = true;
  currentNotePath = path;
  document.querySelectorAll("#explorer .note-row").forEach((e) => e.classList.remove("active"));
  if (el) el.classList.add("active");

  const header = document.getElementById("note-view-header");
  const state = document.getElementById("note-state");
  const wrapper = document.getElementById("note-body-wrapper");
  const titleEl = document.getElementById("note-view-title");
  const folderEl = document.getElementById("note-folder-badge");
  const renderedEl = document.getElementById("note-rendered");
  const rawEl = document.getElementById("note-content");
  const frontmatterEl = document.getElementById("note-frontmatter");

  wrapper.hidden = true;
  header.hidden = true;
  state.hidden = false;
  state.innerHTML = paneState("Loading note…", "", "loading");

  try {
    const note = await apiGet(`/api/vault/note?path=${encodeURIComponent(path)}`);
    // Another note was opened while this one was loading: showing it would leave
    // one note on screen and the other as the target of Rename and Save.
    if (currentNotePath !== path) return;
    currentNoteContent = note.content;
    currentNoteHash = note.hash || "";
    noteChangedSinceOpened = false;

    titleEl.textContent = note.title;
    titleEl.title = note.title;
    folderEl.textContent = path.split("/")[0] || "Vault";
    header.hidden = false;

    let content = note.content;
    frontmatterEl.hidden = true;
    if (content.startsWith("---\n")) {
      const endIdx = content.indexOf("\n---\n", 4);
      if (endIdx !== -1) {
        const fmText = content.substring(4, endIdx);
        content = content.substring(endIdx + 5);
        frontmatterEl.innerHTML = parseFrontmatterHTML(fmText);
        frontmatterEl.hidden = false;
      }
    }

    renderedEl.innerHTML = renderMarkdown(content);
    rawEl.textContent = note.content;

    renderedEl.querySelectorAll(".wikilink-badge").forEach((link) => {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        const target = link.dataset.target;
        selectNoteByTitle(target);
      });
    });

    renderNoteLinks(path);

    state.hidden = true;
    wrapper.hidden = false;
    activateTab("notes");
  } catch (e) {
    if (currentNotePath !== path) return;
    state.innerHTML = paneState("Could not load note", "The file may have been moved or deleted.");
  }
}

function parseFrontmatterHTML(fmText) {
  const lines = fmText.split("\n");
  return lines
    .map((line) => {
      const parts = line.split(":");
      if (parts.length < 2) return "";
      const key = parts[0].trim();
      const val = parts.slice(1).join(":").trim();
      return `<div class="frontmatter-tag"><span class="stat-label">${escapeHtml(key)}:</span> <span class="frontmatter-val">${escapeHtml(val)}</span></div>`;
    })
    .join("");
}

function renderMarkdown(text) {
  let html = escapeHtml(text);

  html = html.replace(/^### (.*$)/gim, "<h3>$1</h3>");
  html = html.replace(/^## (.*$)/gim, "<h2>$1</h2>");
  html = html.replace(/^# (.*$)/gim, "<h1>$1</h1>");

  html = html.replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*(.*?)\*/g, "<em>$1</em>");
  html = html.replace(/```([\s\S]*?)```/g, "<pre><code>$1</code></pre>");

  // `html` ja vem escapado do comeco: escapar o alvo de novo fazia `[[R&D]]` procurar por `R&amp;D`.
  html = html.replace(/\[\[([^\]\|]+)(?:\|([^\]]+))?\]\]/g, (match, target, display) => {
    const label = display || target;
    return `<a class="wikilink-badge" data-target="${target.trim()}"><svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7'></path><path d='M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7'></path></svg> ${label.trim()}</a>`;
  });

  html = html.replace(/\n\n/g, "</p><p>");
  return `<p>${html}</p>`;
}

function setupNoteActions() {
  document.getElementById("btn-toggle-raw").addEventListener("click", () => {
    currentRawMode = !currentRawMode;
    const btn = document.getElementById("btn-toggle-raw");
    const rendered = document.getElementById("note-rendered");
    const raw = document.getElementById("note-content");
    btn.textContent = currentRawMode ? "Formatted" : "Raw";
    rendered.hidden = currentRawMode;
    raw.hidden = !currentRawMode;
  });

  document.getElementById("btn-copy-path").addEventListener("click", () => {
    if (currentNotePath) {
      navigator.clipboard.writeText(currentNotePath);
      const btn = document.getElementById("btn-copy-path");
      btn.textContent = "Copied!";
      setTimeout(() => (btn.textContent = "Copy Path"), 1500);
    }
  });

  document.getElementById("btn-edit-note").addEventListener("click", () => enterEditMode());
  document.getElementById("btn-cancel-edit").addEventListener("click", () => cancelEdit());
  document.getElementById("btn-save-note").addEventListener("click", () => saveCurrentNote());
  document.getElementById("btn-new-note").addEventListener("click", () => createNoteHere());
  document.getElementById("btn-rename-note").addEventListener("click", () => renameCurrentNote());
}

// ── Editing ───────────────────────────────────────────────────────────────────
// Writes go through the server (POST /api/vault/note/*), which owns indexing.
// Writing straight to disk from Tauri would be faster and would leave the note
// unindexed until something else noticed — a second write path free to drift
// from the one the MCP tools use.

let editing = false;
let editorOpenedWith = "";

window.addEventListener("beforeunload", (ev) => {
  if (noteDrafts.size || (editing && document.getElementById("note-editor").value !== editorOpenedWith)) ev.preventDefault();
});

function setEditChrome(on) {
  editing = on;
  document.getElementById("btn-edit-note").hidden = on;
  document.getElementById("btn-save-note").hidden = !on;
  document.getElementById("btn-cancel-edit").hidden = !on;
  document.getElementById("note-editor").hidden = !on;
  document.getElementById("note-rendered").hidden = on || currentRawMode;
  document.getElementById("note-content").hidden = on || !currentRawMode;
  document.getElementById("note-links").hidden = on;
}

function editorStatus(text, isError) {
  const el = document.getElementById("note-editor-status");
  el.textContent = text;
  el.classList.toggle("error", Boolean(isError));
  el.hidden = !text;
}

function enterEditMode() {
  if (!currentNotePath) return;
  // The raw pane already holds the exact file text, frontmatter included —
  // which is what save writes back, so the editor starts from it verbatim.
  document.getElementById("note-editor").value =
    document.getElementById("note-content").textContent;
  editorOpenedWith = document.getElementById("note-editor").value;
  setEditChrome(true);
  editorStatus("");
  const draft = noteDrafts.get(currentNotePath);
  if (!draft) return;
  document.getElementById("note-editor").value = draft.text;
  // The hash the draft was written over: if the note changed since then, Save answers with the conflict.
  if (draft.hash !== currentNoteHash) noteChangedSinceOpened = true;
  currentNoteHash = draft.hash;
  editorStatus("Your unsaved text is back in the editor. Press Cancel to drop it.");
}

// Unsaved text by note path. Leaving a note keeps it, and Edit on that note brings it back; only Cancel and Save
// drop it. No question is asked: `window.confirm` does not work in the desktop app.
const noteDrafts = new Map();

function keepDraft() {
  if (!editing) return;
  const text = document.getElementById("note-editor").value;
  if (text !== editorOpenedWith) noteDrafts.set(currentNotePath, { text, hash: currentNoteHash });
  else noteDrafts.delete(currentNotePath);
  exitEditMode();
}

function exitEditMode() {
  setEditChrome(false);
  editorStatus("");
}

async function cancelEdit() {
  noteDrafts.delete(currentNotePath);
  exitEditMode();
  // After a refused save the panes still show the text from before the change: load the note as it is now.
  if (noteChangedSinceOpened && currentNotePath) await selectNote(currentNotePath, null);
}

async function saveCurrentNote() {
  const button = document.getElementById("btn-save-note");
  if (!currentNotePath || button.disabled) return;
  button.disabled = true; // a second Save before the answer would carry the old hash and be refused as a conflict
  try {
    await sendCurrentNote();
  } finally {
    button.disabled = false;
  }
}

async function sendCurrentNote() {
  const content = document.getElementById("note-editor").value;
  const path = currentNotePath; // another note can be opened before the answer comes
  editorStatus("Saving…");
  try {
    const payload = { path, content };
    if (currentNoteHash) payload.expected_hash = currentNoteHash;
    const res = await apiPost("/api/vault/note/save", payload);
    if (res.error) throw new Error(res.error);
    const here = currentNotePath === path;
    const typed = here && editing ? document.getElementById("note-editor").value : content;
    const draft = noteDrafts.get(path);
    if (draft && draft.text !== content && typed === content) draft.hash = res.hash || draft.hash;
    else noteDrafts.delete(path);
    if (!here) return;
    if (typed !== content) {
      // Typed while the save was on its way: it stays in the editor, over the version that was just saved.
      editorOpenedWith = content;
      currentNoteHash = res.hash || currentNoteHash;
      document.getElementById("note-content").textContent = content; // Edit opens from here
      noteChangedSinceOpened = true; // Cancel loads the note again: the panes still show the text from before the save
      editorStatus("Saved. What you typed after pressing Save is not saved yet.");
      return;
    }
    exitEditMode();
    await selectNote(path, null);   // re-read from disk, re-render, refresh links
  } catch (e) {
    if (currentNotePath !== path) {
      editorStatus(`${path} was not saved: ${e.message}. Its text is kept: open the note and press Edit.`, true);
      return;
    }
    if (e.status === 409) {
      // The note changed after it was opened. Nothing was written; the text typed here stays in the editor.
      noteChangedSinceOpened = true;
      editorStatus("Not saved: this note was changed after you opened it (by an agent or another window). "
        + "Your text is still in the editor. Copy it, then press Cancel to load the note as it is now.", true);
      return;
    }
    editorStatus(`Save failed: ${e.message}`, true);
  }
}

async function renameCurrentNote() {
  if (!currentNotePath) return;
  keepDraft();
  const path = currentNotePath;
  if (noteDrafts.has(path)) {
    // Renaming also rewrites the title in the file, and the unsaved text could no longer be saved over it.
    editorStatus("This note has text that was not saved. Press Edit, then Save or Cancel, before you rename it.", true);
    return;
  }
  const current = currentNotePath.split("/").pop().replace(/\.md$/, "");
  const title = prompt("Rename note to:", current);
  if (!title || !title.trim() || title.trim() === current) return;
  editorStatus("Renaming…");
  try {
    const res = await apiPost("/api/vault/note/rename", {
      path,
      new_title: title.trim(),
    });
    if (res.error) throw new Error(res.error);
    // The server repoints every [[wikilink]] aimed at the old stem; say how
    // many, since that is the part a user cannot verify by looking.
    editorStatus(`Renamed: ${res.links_rewritten} note(s) repointed`);
    await loadNotes(selectedFolder);
    if (currentNotePath === path) await selectNote(res.path, null);
  } catch (e) {
    editorStatus(`Rename failed: ${e.message}`, true);
  }
}

async function createNoteHere() {
  const folder = (selectedFolder || "").split("/")[0];
  if (!folder) return;
  keepDraft();
  const title = prompt(`New note in ${folder}:`);
  if (!title || !title.trim()) return;
  try {
    const res = await apiPost("/api/vault/note/create", {
      folder,
      title: title.trim(),
      content: "## Summary\n\n",
    });
    if (res.error) throw new Error(res.error);
    await loadNotes(selectedFolder);
    await selectNote(res.path, null);
  } catch (e) {
    editorStatus(`Create failed: ${e.message}`, true);
  }
}

// ── Vector Semantic Search Studio ──────────────────────────────────────────────

function setupVectorSearch() {
  const input = document.getElementById("vector-search-input");
  const btn = document.getElementById("vector-search-btn");
  const resultsPane = document.getElementById("vector-search-results");

  let pedido = 0;   // Search e Ask dividem o painel: so a resposta do ultimo pedido entra
  async function executeSearch() {
    const query = input.value.trim();
    if (!query) return;
    const meu = ++pedido;

    resultsPane.innerHTML = paneState("Searching vector space…", "", "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><circle cx='11' cy='11' r='8'></circle><line x1='21' y1='21' x2='16.65' y2='16.65'></line></svg>");
    try {
      const data = await apiGet(`/api/vault/search?q=${encodeURIComponent(query)}&limit=8`);
      if (meu !== pedido) return;
      if (!data.results || !data.results.length) {
        resultsPane.innerHTML = paneState("No Vector Matches", "No notes exceeded similarity threshold.");
        return;
      }

      resultsPane.innerHTML = data.results
        .map((r) => {
          // found by its words only: no similarity, and "0% match" would read as a bad result
          const badge = r.similarity ? `${Math.round(r.similarity * 100)}% match` : "word match";
          return `
          <div class="search-result-card" data-path="${escapeHtml(r.path)}">
            <div class="search-card-header">
              <span class="search-card-title">${escapeHtml(r.title)}</span>
              <span class="similarity-badge">${badge}</span>
            </div>
            <div class="search-card-caminho"><svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z'></path></svg> ${escapeHtml(r.path)}</div>
            <div class="search-card-trecho">${escapeHtml(r.snippet || "Click to view note...")}</div>
          </div>`;
        })
        .join("");

      resultsPane.querySelectorAll(".search-result-card").forEach((card) => {
        card.addEventListener("click", () => {
          selectNote(card.dataset.path, null);
        });
      });
    } catch (e) {
      if (meu !== pedido) return;
      resultsPane.innerHTML = paneState("Search Error", e.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
    }
  }

  btn.addEventListener("click", executeSearch);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") executeSearch();
  });

  // Ask: ask_vault pelo painel (painel_resposta.py). So volta afirmacao com
  // citacao que existe na nota; cada uma abre a nota de onde veio.
  const askBtn = document.getElementById("vector-ask-btn");
  if (askBtn) askBtn.addEventListener("click", async () => {
    const question = input.value.trim();
    if (!question) return;
    const meu = ++pedido;
    resultsPane.innerHTML = paneState("Asking the local model…", "Takes about 10 seconds.");
    try {
      const resposta = await apiPost("/api/ask", { question });
      if (meu !== pedido) return;
      resultsPane.innerHTML = renderAnswer(resposta);
      resultsPane.querySelectorAll(".answer-claim").forEach((c) =>
        c.addEventListener("click", () => selectNote(c.dataset.path, null)));
    } catch (e) {
      if (meu !== pedido) return;
      resultsPane.innerHTML = paneState("Ask Error", e.message);
    }
  });
}

function renderAnswer(r) {
  if (!r || !r.found) {
    return paneState("Not in the vault", "Nothing the notes could prove came back. Try Search to read the closest notes.");
  }
  const claims = (r.claims || []).map((c) => `
    <div class="search-result-card answer-claim" data-path="${escapeHtml(c.source || "")}">
      <div class="search-card-header"><span class="search-card-title">${escapeHtml(c.text || "")}</span></div>
      <div class="search-card-trecho">“${escapeHtml(c.quote || "")}”</div>
      <div class="search-card-fonte">${escapeHtml(c.source || "")}${
        c.source_superseded_by ? ` · superseded by ${escapeHtml(c.source_superseded_by.join(", "))}` : ""}</div>
    </div>`).join("");
  const dropped = r.dropped_unverified ? `<p class="muted">${r.dropped_unverified} claim(s) dropped: quote not found in the note.</p>` : "";
  return `<p class="muted">Answered in ${escapeHtml(String(r.seconds))} s.</p>` + claims + dropped;
}

// ── Code AST Graphs (Graphify Integration) ──────────────────────────────────

async function loadCodeGraphs() {
  const select = document.getElementById("code-graph-select");
  const details = document.getElementById("code-graph-details");

  try {
    const data = await apiGet("/api/graphs");
    const graphs = data.graphs || {};
    const keys = Object.keys(graphs);

    if (!keys.length) {
      select.innerHTML = `<option value="">No code graphs registered</option>`;
      details.innerHTML = paneState("No AST Graphs", "Run `delegation-core graph build <path>` to build a code knowledge graph.", "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M5 3v4a7 7 0 0 0 14 0V3'></path><path d='M5 21v-4a7 7 0 0 1 14 0v4'></path><line x1='7' y1='9' x2='17' y2='9'></line><line x1='7' y1='15' x2='17' y2='15'></line></svg>");
      return;
    }

    select.innerHTML = `<option value="">Select registered graph (${keys.length})</option>` +
      keys.map((k) => `<option value="${escapeHtml(k)}">${escapeHtml(k)} (${graphs[k].node_count || 0} nodes)</option>`).join("");

    select.onchange = async () => {
      const val = select.value;
      if (!val) return;
      details.innerHTML = paneState("Loading graph report…", "", "⏳");
      try {
        const report = await apiGet(`/api/graphs/get?name=${encodeURIComponent(val)}`);
        if (select.value !== val) return;
        details.innerHTML = `
          <div class="relatorio-grafo">
            <h3 class="relatorio-grafo-titulo">${escapeHtml(val)} Code Graph</h3>
            <pre class="relatorio-grafo-texto">${escapeHtml(report.report)}</pre>
          </div>`;
      } catch (err) {
        if (select.value !== val) return;
        details.innerHTML = paneState("Could not load report", err.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
      }
    };
  } catch (e) {
    details.innerHTML = paneState("Graph Error", e.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
  }
}

// ── Process & Task Orchestrator ──────────────────────────────────────────────

let currentProcessStatusFilter = "active";
let selectedProcessId = null;

function setupProcesses() {
  const selectFilter = document.getElementById("tasks-status-filter");
  if (selectFilter) {
    selectFilter.addEventListener("change", () => {
      currentProcessStatusFilter = selectFilter.value;
      loadProcessList();
    });
  }

  const modal = document.getElementById("new-task-modal");
  document.getElementById("tasks-new-btn").addEventListener("click", (ev) => openModal(modal, document.getElementById("task-name"), ev.currentTarget));
  document.getElementById("modal-close-btn").addEventListener("click", () => closeModal(modal));
  document.getElementById("modal-cancel-btn").addEventListener("click", () => closeModal(modal));

  document.getElementById("new-task-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("task-name").value.trim();
    const description = document.getElementById("task-desc").value.trim();
    const stepsRaw = document.getElementById("task-steps").value;
    const steps = stepsRaw.split("\n").map((s) => s.trim()).filter(Boolean);

    try {
      const proc = await apiPost("/api/processes/create", { name, description, steps });
      closeModal(modal);
      document.getElementById("new-task-form").reset();
      loadProcessList();
      selectProcess(proc.id);
    } catch (err) {
      alert(`Could not create process: ${err.message}`);
    }
  });
}

async function loadProcessList() {
  const listEl = document.getElementById("task-list");
  const filtro = currentProcessStatusFilter;
  try {
    const data = await apiGet(`/api/processes?status=${filtro}`);
    if (filtro !== currentProcessStatusFilter) return;
    const procs = data.processes || [];

    if (!procs.length) {
      listEl.innerHTML = paneState("No processes", `No ${currentProcessStatusFilter} processes.`, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><rect x='8' y='2' width='8' height='4' rx='1'></rect><path d='M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2'></path></svg>");
      return;
    }

    listEl.innerHTML = procs
      .map((p) => {
        const total = p.steps ? p.steps.length : 0;
        const done = p.steps ? p.steps.filter((s) => s.done).length : 0;
        const pct = total ? Math.round((done / total) * 100) : 0;
        const isSel = p.id === selectedProcessId;

        return `
        <div class="task-card ${isSel ? "active" : ""}" data-id="${escapeHtml(p.id)}">
          <div class="task-card-title">${escapeHtml(p.name)}</div>
          <div class="task-card-meta">
            <span class="count">${escapeHtml(p.status)}</span>
            <span>${done}/${total} steps</span>
          </div>
          <div class="task-progress-bar">
            <div class="task-progress-fill" data-largura="${pct}%"></div>
          </div>
        </div>`;
      })
      .join("");
    aplicarEstiloDosDados(listEl);

    listEl.querySelectorAll(".task-card").forEach((card) => {
      card.addEventListener("click", () => selectProcess(card.dataset.id));
    });
  } catch (e) {
    listEl.innerHTML = paneState("Error loading tasks", e.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
  }
}

async function selectProcess(id) {
  selectedProcessId = id;
  loadProcessList();
  const detailEl = document.getElementById("task-detail");
  detailEl.innerHTML = paneState("Loading process…", "", "loading");

  try {
    const p = await apiGet(`/api/processes/get?id=${encodeURIComponent(id)}`);
    if (id !== selectedProcessId) return;   // outro foi aberto: os botoes agiriam sobre este
    const total = p.steps ? p.steps.length : 0;
    const doneCount = p.steps ? p.steps.filter((s) => s.done).length : 0;

    detailEl.innerHTML = `
      <div class="processo-topo">
        <div>
          <span class="note-folder-badge">${escapeHtml(p.status)}</span>
          <h2 class="processo-nome">${escapeHtml(p.name)}</h2>
          <span class="processo-id">ID: <code>${escapeHtml(p.id)}</code></span>
        </div>
        <div class="processo-acoes">
          ${p.status === "active" ? `<button class="btn-action-sm" data-status="paused">Pause</button>` : ""}
          ${p.status === "paused" ? `<button class="btn-action-sm" data-status="active">Resume</button>` : ""}
          ${p.status !== "done" ? `<button class="btn-action-sm" data-status="done">Complete</button>` : ""}
          ${p.status !== "cancelled" ? `<button class="btn-action-sm" data-status="cancelled">Cancel</button>` : ""}
        </div>
      </div>

      <p class="processo-descricao">${escapeHtml(p.description || "No description provided.")}</p>

      <h3 class="processo-passos-titulo">Execution Steps (${doneCount}/${total})</h3>
      <div class="processo-passos">
        ${(p.steps || []).map((s, idx) => `
          <label class="processo-passo">
            <input type="checkbox" ${s.done ? 'checked disabled title="Done steps stay done"' : ""} data-passo="${idx}" />
            <span class="processo-passo-nome${s.done ? " feito" : ""}">${escapeHtml(s.description)}</span>
          </label>
        `).join("")}
      </div>`;
    // O registro do tracker traz `id` e passos com `description` (tracker.create). Ate 15/12/2026 a tela lia
    // `process_id` e o campo `name` do passo, que nao existem: o cartao saia com data-id vazio e nenhum processo abria.
    // Manipulador de evento escrito como atributo no HTML nao roda na janela do Tauri: a CSP do app tem
    // script-src 'self' sem 'unsafe-inline'. O id do processo vai pelo fecho, nao pelo texto do HTML.
    detailEl.querySelectorAll("button[data-status]").forEach((b) =>
      b.addEventListener("click", () => updateProcessStatus(p.id, b.dataset.status)));
    detailEl.querySelectorAll("input[data-passo]").forEach((c) =>
      c.addEventListener("change", () => toggleStepDone(p.id, Number(c.dataset.passo))));
  } catch (e) {
    if (id !== selectedProcessId) return;
    detailEl.innerHTML = paneState("Process Error", e.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
  }
}

async function updateProcessStatus(id, newStatus) {
  try {
    await apiPost("/api/processes/update", { process_id: id, status: newStatus });
    selectProcess(id);
  } catch (e) {
    alert(`Could not update status: ${e.message}`);
  }
}

async function toggleStepDone(id, stepIdx) {
  try {
    await apiPost("/api/processes/update", { process_id: id, step_done: stepIdx });
    selectProcess(id);
  } catch (e) {
    alert(`Could not toggle step: ${e.message}`);
  }
}

// ── Custom Force-Directed Vault Graph Canvas ─────────────────────────────────

// Cores das pastas no grafo do vault, na paleta da identidade v3 (as mesmas --graph-* de styles.css):
// laranja, branco, laranja brilho, cinza, vermelho apagado, laranja claro. Sete posicoes, como a paleta
// anterior, e a ultima, cinza escuro, continua sendo a da nota cuja pasta nao tem indice.
const PALETA_DO_GRAFO = ["#e86828", "#ffffff", "#ff9b5e", "#a3a3a3", "#e58b7a", "#ff7838", "#5c5c5c"];

class ForceGraph {
  constructor(canvas, data, opts = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.folderIndex = opts.folderIndex || {};
    this.onNodeClick = opts.onNodeClick || null;

    this._resizeCanvas();
    this._setupResizeObserver();
    this.nodes = data.nodes.map((n) => ({
      ...n,
      x: Math.random() * (this.width || 380),
      y: Math.random() * (this.height || 400),
      vx: 0,
      vy: 0,
      radius: 4,
    }));

    const nodeById = new Map(this.nodes.map((n) => [n.id, n]));
    this.edges = data.edges
      .map((e) => ({
        source: nodeById.get(e.source),
        target: nodeById.get(e.target),
      }))
      .filter((e) => e.source && e.target);

    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.hoveredNode = null;
    this.draggedNode = null;

    // Back-reference for introspection: lets the view state (pan, zoom) be read
    // from outside without threading a handle through every caller. Used by the
    // UI tests to assert that dragging actually moved the view.
    this.canvas.__graph = this;

    this._setupInteraction();
    this._startSimulation();
  }

  _resizeCanvas() {
    this.dpr = window.devicePixelRatio || 1;
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const rect = parent.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    this.width = rect.width;
    this.height = rect.height;
    this.canvas.width = Math.floor(this.width * this.dpr);
    this.canvas.height = Math.floor(this.height * this.dpr);
    if (this.nodes) this._render();
  }

  _setupResizeObserver() {
    if (window.ResizeObserver && this.canvas.parentElement) {
      this._resizeObserver = new ResizeObserver(() => this._resizeCanvas());
      this._resizeObserver.observe(this.canvas.parentElement);
    }
    const dpr = window.devicePixelRatio || 1;
    this._dprQuery = window.matchMedia(`(resolution: ${dpr}dppx)`);
    this._onDprChange = () => this._resizeCanvas();
    if (this._dprQuery.addEventListener) {
      this._dprQuery.addEventListener("change", this._onDprChange);
    }
  }

  // Let go of everything that outlives the canvas. The Restart button re-runs
  // initVaultGraph() against the same <canvas>, so without this the previous
  // instance keeps its window listeners and ResizeObserver and goes on drawing
  // its own stale layout over the new one on every pointer move.
  destroy() {
    if (this._frame != null) cancelAnimationFrame(this._frame);
    this._frame = null;
    this._step = null;
    this._resizeObserver?.disconnect();
    this._dprQuery?.removeEventListener?.("change", this._onDprChange);
    window.removeEventListener("mousemove", this._onWindowMouseMove);
    window.removeEventListener("mouseup", this._onWindowMouseUp);
  }

  // Draw one frame, soon. Collapses any number of calls between two frames into
  // a single render, so an event burst (a mousemove stream, a resize drag) costs
  // one draw per frame rather than one per event.
  _schedule() {
    if (!this._step || this._frame != null) return;
    this._frame = requestAnimationFrame(this._step);
  }

  _startSimulation() {
    let alpha = 1;
    const step = () => {
      this._frame = null;
      if (alpha > 0.01) {
        alpha *= 0.98;

        for (let i = 0; i < this.nodes.length; i++) {
          for (let j = i + 1; j < this.nodes.length; j++) {
            const n1 = this.nodes[i];
            const n2 = this.nodes[j];
            const dx = n2.x - n1.x;
            const dy = n2.y - n1.y;
            const distSq = dx * dx + dy * dy || 1;
            if (distSq < 25000) {
              const force = (300 / distSq) * alpha;
              const fx = dx * force;
              const fy = dy * force;
              n1.vx -= fx;
              n1.vy -= fy;
              n2.vx += fx;
              n2.vy += fy;
            }
          }
        }

        for (const e of this.edges) {
          const dx = e.target.x - e.source.x;
          const dy = e.target.y - e.source.y;
          const dist = Math.sqrt(dx * dx + dy * dy) || 1;
          const force = (dist - 40) * 0.05 * alpha;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          e.source.vx += fx;
          e.source.vy += fy;
          e.target.vx -= fx;
          e.target.vy -= fy;
        }

        const cx = this.width / 2;
        const cy = this.height / 2;
        for (const n of this.nodes) {
          if (n === this.draggedNode) continue;
          n.vx += (cx - n.x) * 0.001 * alpha;
          n.vy += (cy - n.y) * 0.001 * alpha;
          n.vx *= 0.85;
          n.vy *= 0.85;
          n.x += n.vx;
          n.y += n.vy;
        }
      }

      this._render();
      // Keep animating only while there is motion to animate. alpha decays 2% a
      // frame, so the layout is settled after ~230 frames (~4s) and every frame
      // after that redrew an identical picture — 2962 edges and 239 nodes,
      // 60 times a second, for as long as the window stayed open. Measured at a
      // steady 15% of a core on an idle dashboard. Interaction re-arms the loop
      // through _schedule(), so pan, zoom, hover and drag are unchanged.
      if (alpha > 0.01) this._schedule();
    };
    this._step = step;
    this._schedule();
  }

  _render() {
    const { ctx, width, height, dpr } = this;
    const cs = getComputedStyle(document.documentElement);
    const cssVar = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    ctx.translate(width / 2 + this.panX, height / 2 + this.panY);
    ctx.scale(this.zoom, this.zoom);
    ctx.translate(-width / 2, -height / 2);

    ctx.strokeStyle = cssVar("--sumido", "#5c5c5c");
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const e of this.edges) {
      if (this.hoveredNode && (e.source === this.hoveredNode || e.target === this.hoveredNode)) {
        continue;
      }
      ctx.moveTo(e.source.x, e.source.y);
      ctx.lineTo(e.target.x, e.target.y);
    }
    ctx.stroke();

    if (this.hoveredNode) {
      ctx.strokeStyle = cssVar("--laranja", "#e86828");
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      for (const e of this.edges) {
        if (e.source === this.hoveredNode || e.target === this.hoveredNode) {
          ctx.moveTo(e.source.x, e.source.y);
          ctx.lineTo(e.target.x, e.target.y);
        }
      }
      ctx.stroke();
    }

    const palette = [
      cssVar("--graph-1", PALETA_DO_GRAFO[0]),
      cssVar("--graph-2", PALETA_DO_GRAFO[1]),
      cssVar("--graph-3", PALETA_DO_GRAFO[2]),
      cssVar("--graph-4", PALETA_DO_GRAFO[3]),
      cssVar("--graph-5", PALETA_DO_GRAFO[4]),
      cssVar("--graph-6", PALETA_DO_GRAFO[5]),
      cssVar("--graph-other", PALETA_DO_GRAFO[6]),
    ];
    if (!this._deg) {
      this._deg = new Map();
      for (const e of this.edges) {
        this._deg.set(e.source, (this._deg.get(e.source) || 0) + 1);
        this._deg.set(e.target, (this._deg.get(e.target) || 0) + 1);
      }
    }
    for (const n of this.nodes) {
      const slot = this.folderIndex[n.folder] ?? 6;
      ctx.fillStyle = palette[slot % palette.length];
      const deg = this._deg.get(n) || 0;
      const baseR = Math.min(7.5, 3.5 + Math.sqrt(deg) * 0.65);
      ctx.beginPath();
      ctx.arc(n.x, n.y, n === this.hoveredNode ? Math.max(7, baseR + 2) : baseR, 0, Math.PI * 2);
      ctx.fill();
    }

    if (this.hoveredNode) {
      ctx.fillStyle = cssVar("--tinta", "#fafafa");
      ctx.font = "11px 'IBM Plex Mono', monospace";
      ctx.fillText(this.hoveredNode.title, this.hoveredNode.x + 8, this.hoveredNode.y + 4);
    }

    ctx.restore();
  }

  _setupInteraction() {
    const getPos = (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const clientX = e.clientX - rect.left;
      const clientY = e.clientY - rect.top;
      // Pan is applied before scale in _draw, so it lives in screen pixels while
      // node coordinates live in world space — hence the divide here, and the
      // absence of one when panning below.
      const x = (clientX - (this.width / 2 + this.panX)) / this.zoom + this.width / 2;
      const y = (clientY - (this.height / 2 + this.panY)) / this.zoom + this.height / 2;
      return { x, y, clientX, clientY };
    };

    const nodeAt = (p) =>
      this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < 10) || null;

    // Panning state. Kept separate from node dragging: grabbing empty space moves
    // the view, grabbing a node moves that node — the distinction Obsidian makes.
    let panning = false;
    let panStart = null;     // {clientX, clientY, panX, panY}
    let travelled = 0;       // pointer distance since mousedown, in screen px

    const setCursor = () => {
      this.canvas.style.cursor = panning
        ? "grabbing"
        : this.draggedNode
          ? "grabbing"
          : this.hoveredNode
            ? "pointer"
            : "grab";
    };

    this.canvas.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      const p = getPos(e);
      travelled = 0;
      const hit = nodeAt(p);
      if (hit) {
        this.draggedNode = hit;
      } else {
        panning = true;
        panStart = { clientX: e.clientX, clientY: e.clientY, panX: this.panX, panY: this.panY };
      }
      setCursor();
    });

    // Move and release are bound to the window, not the canvas: a drag that leaves
    // the canvas should keep working until the button is released, rather than
    // freezing at the edge. Kept on `this` so destroy() can unbind them — window
    // outlives the canvas, so an anonymous listener here is permanent.
    this._onWindowMouseMove = (e) => {
      if (panning && panStart) {
        const dx = e.clientX - panStart.clientX;
        const dy = e.clientY - panStart.clientY;
        travelled = Math.max(travelled, Math.hypot(dx, dy));
        this.panX = panStart.panX + dx;   // screen-space: no zoom divide
        this.panY = panStart.panY + dy;
        this._schedule();
        return;
      }
      if (this.draggedNode) {
        const p = getPos(e);
        travelled = Math.max(travelled, 1e9);   // any node drag suppresses the click
        this.draggedNode.x = p.x;
        this.draggedNode.y = p.y;
        this._schedule();
        return;
      }
      const p = getPos(e);
      const inside =
        p.clientX >= 0 && p.clientY >= 0 &&
        p.clientX <= this.canvas.clientWidth && p.clientY <= this.canvas.clientHeight;
      const wasHovered = this.hoveredNode;
      this.hoveredNode = inside ? nodeAt(p) : null;
      // The hover ring and its label are painted, so a change of hovered node is
      // a reason to repaint — but only a change. Plain pointer travel over empty
      // canvas leaves the picture identical and must not schedule anything.
      if (this.hoveredNode !== wasHovered) this._schedule();
      setCursor();
    };
    window.addEventListener("mousemove", this._onWindowMouseMove);

    this._onWindowMouseUp = () => {
      panning = false;
      panStart = null;
      this.draggedNode = null;
      setCursor();
    };
    window.addEventListener("mouseup", this._onWindowMouseUp);

    this.canvas.addEventListener("click", (e) => {
      // A pan that ends over a node must not also open it. Five pixels is enough
      // to tell a click from a drag without making deliberate clicks feel picky.
      if (travelled > 5) return;
      const clicked = nodeAt(getPos(e));
      if (clicked && this.onNodeClick) this.onNodeClick(clicked.path);
    });

    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const p = getPos(e);
      const next = Math.max(0.2, Math.min(5, this.zoom * (e.deltaY < 0 ? 1.1 : 0.9)));
      // Anchor the zoom on the pointer, so the point under the cursor stays put.
      // Zooming about the centre instead makes panning and zooming fight each
      // other — you zoom in, lose what you were looking at, and pan to find it.
      this.panX = p.clientX - this.width / 2 - (p.x - this.width / 2) * next;
      this.panY = p.clientY - this.height / 2 - (p.y - this.height / 2) * next;
      this.zoom = next;
      this._schedule();
    }, { passive: false });

    this.canvas.style.cursor = "grab";
  }
}

// This pane is the knowledge graph; code-graph articles belong to the Code view
// next to it. The API states its own bounds so a capped or filtered answer is
// never rendered as if it were the whole vault.
function renderGraphScope(data) {
  const wrap = document.getElementById("graph-scope");
  const note = document.getElementById("graph-scope-note");
  if (!wrap || !note) return;
  wrap.hidden = false;
  const parts = [
    data.truncated
      ? `showing the ${data.nodes.length} most recent of ${data.total_nodes} notes`
      : `${data.nodes.length} notes`,
  ];
  if (data.generated_excluded) {
    parts.push(`${data.generated_excluded} code-graph articles are under Code`);
  }
  note.textContent = parts.join(" · ");
}

async function initVaultGraph() {
  const canvas = document.getElementById("graph-canvas");
  const stateEl = document.getElementById("graph-state");
  const legendEl = document.getElementById("graph-legend");

  try {
    const data = await apiGet("/api/vault/graph");
    stateEl.hidden = true;
    renderGraphScope(data);

    const folders = Array.from(new Set(data.nodes.map((n) => n.folder))).sort();
    const folderIndex = {};
    folders.forEach((f, idx) => (folderIndex[f] = idx));

    legendEl.hidden = false;
    legendEl.innerHTML = folders
      .map(
        (f, idx) => `
      <span class="legend-item">
        <span class="legend-swatch swatch-${idx % 7}"></span>
        ${escapeHtml(f)}
      </span>`
      )
      .join("");

    canvas.__graph?.destroy();
    const graph = new ForceGraph(canvas, data, {
      folderIndex,
      onNodeClick: (path) => selectNote(path, null),
    });

    // Each of these mutates view state and then has to ask for a frame. They
    // used to rely on the simulation's never-ending loop to notice, which is
    // why they need the explicit _schedule() now that it ends.
    document.getElementById("graph-zoom-in").onclick = () => {
      graph.zoom *= 1.2;
      graph._schedule();
    };
    document.getElementById("graph-zoom-out").onclick = () => {
      graph.zoom *= 0.8;
      graph._schedule();
    };
    document.getElementById("graph-reset").onclick = () => {
      graph.zoom = 1;
      graph.panX = 0;
      graph.panY = 0;
      graph._schedule();
    };
  } catch (e) {
    stateEl.innerHTML = paneState("Graph unavailable", e.message, "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'></path><line x1='12' y1='9' x2='12' y2='13'></line><line x1='12' y1='17' x2='12.01' y2='17'></line></svg>");
  }
}

// ── Obsidian-Style Settings Modal & Orchestration Configuration ────────────────

let currentSettingsData = null;
let ajustesCarregados = null;   // o que a tela mostrava ao carregar: Save manda so o que mudou desde entao

/** Os ajustes como estao nos campos. O numero que nao se le sai como null. */
function lerAjustes() {
  const texto = (id) => document.getElementById(id).value.trim();
  const numero = (id) => {
    const n = texto(id) === "" ? NaN : Number(texto(id));
    return Number.isFinite(n) ? n : null;
  };
  return {
    engine_mode: selectedEngineMode,
    budget_mode: texto("cfg-budget-mode"),
    synthesis_enabled: document.getElementById("cfg-synthesis-enabled").checked,
    synthesis_lang: texto("cfg-synthesis-lang"),
    web_search_enabled: document.getElementById("cfg-web-search").checked,
    llama_model: texto("cfg-llama-model"),
    llama_binary: texto("cfg-llama-binary"),
    llama_ctx: numero("cfg-llama-ctx"),
    llama_ngl: numero("cfg-llama-ngl"),
    bge_model: texto("cfg-bge-model"),
    search_threshold: numero("cfg-search-threshold"),
    merge_threshold: numero("cfg-merge-threshold"),
    max_tokens: numero("cfg-max-tokens"),
  };
}
let selectedEngineMode = "local";

function setupSettingsModal() {
  const modal = document.getElementById("settings-modal");
  const triggerBtn = document.getElementById("btn-settings-trigger");
  const closeBtn = document.getElementById("settings-close-btn");
  const cancelBtn = document.getElementById("settings-cancel-btn");
  const saveBtn = document.getElementById("settings-save-btn");
  const toast = document.getElementById("settings-toast");

  if (!modal || !triggerBtn) return;

  triggerBtn.addEventListener("click", () => {
    openModal(modal, modal.querySelector(".settings-nav-item.active"), triggerBtn);
    loadSettings();
  });

  closeBtn.addEventListener("click", () => closeModal(modal));
  cancelBtn.addEventListener("click", () => closeModal(modal));

  document.querySelectorAll(".settings-nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".settings-nav-item").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".settings-sec").forEach((s) => s.classList.remove("active"));
      btn.classList.add("active");
      const secId = btn.dataset.sec;
      document.getElementById(secId).classList.add("active");
    });
  });

  document.querySelectorAll(".mode-card").forEach((card) => {
    card.addEventListener("click", () => {
      document.querySelectorAll(".mode-card").forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      selectedEngineMode = card.dataset.mode;
    });
  });

  const searchSlider = document.getElementById("cfg-search-threshold");
  const searchVal = document.getElementById("search-thresh-val");
  if (searchSlider && searchVal) {
    searchSlider.addEventListener("input", () => (searchVal.textContent = searchSlider.value));
  }

  const mergeSlider = document.getElementById("cfg-merge-threshold");
  const mergeVal = document.getElementById("merge-thresh-val");
  if (mergeSlider && mergeVal) {
    mergeSlider.addEventListener("input", () => (mergeVal.textContent = mergeSlider.value));
  }

  const modelSelect = document.getElementById("cfg-model-select");
  const modelPathInput = document.getElementById("cfg-llama-model");
  if (modelSelect && modelPathInput) {
    modelSelect.addEventListener("change", () => {
      if (modelSelect.value) modelPathInput.value = modelSelect.value;
    });
  }

  saveBtn.addEventListener("click", async () => {
    // Sem a carga, os campos tem os valores do HTML: salvar gravava por cima da configuracao inteira.
    if (!ajustesCarregados) return;
    const agora = lerAjustes();
    const payload = Object.fromEntries(Object.entries(agora).filter(([k, v]) => v !== ajustesCarregados[k]));
    const invalidos = Object.keys(payload).filter((k) => payload[k] === null);
    if (invalidos.length) {
      alert(`Not a number: ${invalidos.join(", ")}`);
      return;
    }
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";

    try {
      if (Object.keys(payload).length) await apiPost("/api/config/update", payload);
      ajustesCarregados = agora;
      toast.hidden = false;
      setTimeout(() => (toast.hidden = true), 2500);
      refreshStatus();
    } catch (err) {
      alert(`Could not save config: ${err.message}`);
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save Settings";
    }
  });
}

let pedidoDeAjustes = 0;

async function loadSettings() {
  const saveBtn = document.getElementById("settings-save-btn");
  const meu = ++pedidoDeAjustes;   // aberta duas vezes seguidas, a carga atrasada apagava o que ja se digitou
  ajustesCarregados = null;
  saveBtn.disabled = true;
  try {
    const data = await apiGet("/api/config");
    if (meu !== pedidoDeAjustes) return;
    currentSettingsData = data;
    const cfg = data.config || {};

    selectedEngineMode = cfg.engine_mode || "local";
    document.querySelectorAll(".mode-card").forEach((card) => {
      card.classList.toggle("active", card.dataset.mode === selectedEngineMode);
    });

    document.getElementById("cfg-budget-mode").value = cfg.budget_mode || "normal";
    document.getElementById("cfg-synthesis-enabled").checked = !!cfg.synthesis_enabled;
    document.getElementById("cfg-synthesis-lang").value = cfg.synthesis_lang || "en";
    document.getElementById("cfg-web-search").checked = !!cfg.web_search_enabled;

    document.getElementById("cfg-llama-model").value = cfg.llama_model || "";
    document.getElementById("cfg-llama-binary").value = cfg.llama_binary || "";
    document.getElementById("cfg-llama-ctx").value = cfg.llama_ctx ?? 4096;
    document.getElementById("cfg-llama-ngl").value = cfg.llama_ngl ?? 999;

    document.getElementById("cfg-bge-model").value = cfg.bge_model || "BAAI/bge-base-en-v1.5";
    document.getElementById("cfg-search-threshold").value = cfg.search_threshold ?? 0.55;
    document.getElementById("search-thresh-val").textContent = cfg.search_threshold ?? 0.55;

    document.getElementById("cfg-merge-threshold").value = cfg.merge_threshold ?? 0.88;
    document.getElementById("merge-thresh-val").textContent = cfg.merge_threshold ?? 0.88;

    document.getElementById("cfg-max-tokens").value = cfg.max_tokens ?? 2048;

    document.getElementById("cfg-vault-path").value = cfg.vault_path || "";

    const modelSelect = document.getElementById("cfg-model-select");
    const avail = data.available_models || [];
    if (avail.length) {
      modelSelect.innerHTML = `<option value="">Select detected GGUF model (${avail.length})</option>` +
        avail.map((m) => `<option value="${escapeHtml(m)}" ${m === cfg.llama_model ? "selected" : ""}>${escapeHtml(m)}</option>`).join("");
    } else {
      modelSelect.innerHTML = `<option value="">No GGUF models in ~/.delegation_core/models</option>`;
    }

    const folderChips = document.getElementById("cfg-vault-folders-chips");
    const folders = cfg.vault_folders || [];
    folderChips.innerHTML = folders
      .map((f) => `<span class="count chip-pasta"><svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z'></path></svg> ${escapeHtml(f)}</span>`)
      .join("");
    ajustesCarregados = lerAjustes();
    saveBtn.disabled = false;
  } catch (e) {
    if (meu !== pedidoDeAjustes) return;
    console.error("Could not load settings:", e);
    alert(`Could not load the settings: ${e.message}. Save stays off until they load.`);
  }
}

async function purgeOrphans() {
  const btn = document.getElementById("purge-orphans-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Purging…";
  }
  try {
    const res = await apiPost("/api/system/purge_orphans", {});
    alert(res.message || "Purged dead sessions and orphaned processes.");
    refreshClients();
  } catch (e) {
    alert(`Could not purge orphans: ${e.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Purge Orphans";
    }
  }
}

function setupPaneResizer() {
  // One handler for both docks. The distinction matters: a left dock's width is the
  // pointer's distance from the left edge, a right dock's is its distance from the
  // right. Reusing the left formula on the right — which is what the single-pane
  // version did — makes the pane grow when you drag it smaller.
  const docks = [
    { resizer: "left-resizer",  pane: "left-dock",  side: "left",  min: 180, max: 480 },
    { resizer: "right-resizer", pane: "graph-pane", side: "right", min: 220, max: 700 },
  ];

  for (const { resizer: rid, pane: pid, side, min, max } of docks) {
    const resizer = document.getElementById(rid);
    const pane = document.getElementById(pid);
    if (!resizer || !pane) continue;

    let dragging = false;

    const setWidth = (raw) => {
      const width = Math.round(Math.max(min, Math.min(max, raw)));
      pane.style.width = `${width}px`;
      // What the separator reports is the width the dock got, which the content column's floor can
      // hold under the width that was asked for.
      const got = Math.round(pane.getBoundingClientRect().width);
      resizer.setAttribute("aria-valuenow", String(got || width));
    };
    const saveWidth = () => {
      try { localStorage.setItem(`dc.${pid}.width`, pane.style.width); } catch { /* ignore */ }
    };

    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      // Measured from the dock's own far edge, not from the window's: the navigator starts after the
      // ribbon, and taking the pointer's x as its width put the handle 48 px ahead of the pointer.
      const box = pane.getBoundingClientRect();
      setWidth(side === "left" ? e.clientX - box.left : box.right - e.clientX);
    });

    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("resizing");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      saveWidth();
    });

    // The handle is a separator with a value: the arrows move it 16 px (64 with Shift), Home and End
    // go to the limits. The arrow says where the handle goes, so on the right dock Left widens it.
    resizer.addEventListener("keydown", (e) => {
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const step = e.shiftKey ? 64 : 16;
      const outward = side === "left" ? 1 : -1;
      const now = pane.getBoundingClientRect().width;
      let next = null;
      if (e.key === "ArrowRight") next = now + outward * step;
      else if (e.key === "ArrowLeft") next = now - outward * step;
      else if (e.key === "Home") next = min;
      else if (e.key === "End") next = max;
      if (next == null) return;
      e.preventDefault();
      setWidth(next);
      saveWidth();
    });

    resizer.addEventListener("mousedown", () => {
      dragging = true;
      resizer.classList.add("resizing");
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    });

    try {
      const saved = localStorage.getItem(`dc.${pid}.width`);
      if (saved) {
        pane.style.width = saved;
        if (Number.isFinite(parseInt(saved, 10))) resizer.setAttribute("aria-valuenow", String(parseInt(saved, 10)));
      }
    } catch { /* ignore */ }
  }
}

// ── MCP connections ──────────────────────────────────────────────────────────

async function refreshMcpConnections() {
  const el = document.getElementById("mcp-conn-list");
  if (!el || !apiBase) return;
  try {
    // The MCP servers Claude has mounted — not the client surfaces attached to
    // delegation-core. Both are "MCP connections" but they point opposite ways,
    // and this panel is about what the LLM can reach.
    const { windows } = await apiGet("/api/mcp/windows");
    if (!windows || !windows.length) {
      el.innerHTML = paneState("No MCP servers configured", "Nothing is mounted for the provider.");
      return;
    }
    el.innerHTML = windows.map((w) => `
      <div class="mcp-conn ${w.mounted ? "is-mounted" : "is-dormant"}">
        <div class="mcp-conn-head">
          <span class="dot ${w.mounted ? "ok" : "bad"}"></span>
          <span class="mcp-conn-name">${escapeHtml(w.name)}</span>
        </div>
        <div class="mcp-conn-meta">${w.mounted ? "mounted" : "registered, not mounted"}${
          w.managed ? "" : " · always on"}</div>
      </div>`).join("");
  } catch (e) {
    el.innerHTML = paneState("Connections unavailable", "The sidecar did not answer.");
  }
}

// ── Engine mode ──────────────────────────────────────────────────────────────

const ENGINE_MODES = ["local", "hybrid", "agent"];
let engineMode = null;

function renderEngineSelect() {
  const sel = document.getElementById("engine-mode-select");
  if (!sel) return;
  sel.value = engineMode || "";
  sel.dataset.mode = engineMode || "unknown";
  sel.title = `Engine mode: ${engineMode || "unknown"}`;
}

async function setEngineMode(next) {
  if (!apiBase || !ENGINE_MODES.includes(next)) return;
  const previous = engineMode;
  engineMode = next;
  renderEngineSelect();
  try {
    await apiPost("/api/config/update", { engine_mode: next });
    refreshStatus();
  } catch (e) {
    engineMode = previous;   // a control that lies about the saved state is worse
    renderEngineSelect();    // than one that visibly refuses
    alert(`Could not switch engine mode: ${e.message}`);
  }
}

async function loadEngineMode() {
  try {
    const res = await apiGet("/api/config");
    // /api/config nests everything under a "config" key; the fallback keeps this
    // working if that ever flattens.
    const cfg = res.config || res;
    engineMode = cfg.engine_mode || null;
  } catch { engineMode = null; }
  renderEngineSelect();
}

// ── Startup & Initialization ──────────────────────────────────────────────────

// Fora do Tauri o painel e servido por um HTTP qualquer e nao tem como ler o
// `~/.delegation_core/config.json`, entao o numero precisa estar aqui. Ele tem
// que ser o MESMO tres vezes: `Config.dashboard_port` no `config.py`, o
// `unwrap_or` do `lib.rs`, e esta constante.
//
// Estava 8182 e a API responde na 8788. Medido em 25/09/2026 com o daemon no
// ar: `curl 127.0.0.1:8788/api/config` devolve 200 e a 8182 nao responde nada.
// O sintoma nao era erro, era o painel inteiro abrir com "status unavailable",
// "Vault unavailable" e "Graph unavailable" enquanto a API funcionava do lado.
// `tests/test_porta_do_painel.py` falha se os tres voltarem a divergir.
const PORTA_PADRAO_DO_PAINEL = 8788;

async function getApiPort() {
  if (window.__TAURI_INTERNALS__) {
    const { invoke } = window.__TAURI_INTERNALS__;
    return await invoke("get_api_port");
  }
  // `?port=` existe para quem roda o painel fora do Tauri contra um daemon em
  // porta trocada, que e exatamente como esta janela e verificada.
  const pedido = new URLSearchParams(window.location.search).get("port");
  const porta = Number.parseInt(pedido ?? "", 10);
  return Number.isInteger(porta) && porta > 0 && porta < 65536
    ? porta
    : PORTA_PADRAO_DO_PAINEL;
}

// Aberto pela propria porta do painel (ou pela porta unica do MCP, de outra maquina), a API esta na mesma origem. Ate
// 29/12/2026 o painel aberto em http://servidor:8700/ chamava 127.0.0.1 de quem abria, e todas as abas ficavam vazias.
// Servido de outro lugar, vale o ?port=.
function origemDoPainel() {
  if (window.__TAURI_INTERNALS__ || !/^https?:$/.test(window.location.protocol)) return null;
  if (new URLSearchParams(window.location.search).has("port")) return null;
  return ["/", "/index.html"].includes(window.location.pathname) ? window.location.origin : null;
}

async function getApiToken() {
  if (window.__TAURI_INTERNALS__) {
    const { invoke } = window.__TAURI_INTERNALS__;
    return await invoke("get_api_token");
  }
  const tokenParam = new URLSearchParams(window.location.search).get("token");
  if (tokenParam) return tokenParam;
  return "";
}

function mostrarPrimeiraAbertura(estado) {
  const tela = document.getElementById("primeira-abertura");
  const campo = document.getElementById("primeira-abertura-pasta");
  const botao = document.getElementById("primeira-abertura-usar");
  const saida = document.getElementById("primeira-abertura-saida");
  campo.value = estado.vault_path || estado.suggested_vault || "";
  if (estado.config_unreadable) {
    saida.className = "primeira-abertura-saida recusado";
    saida.textContent = "config.json exists but could not be read. Fix or move it, then open the app again.";
    botao.disabled = true;
  } else if (estado.restart_required) {
    campo.disabled = true;
    botao.disabled = true;
    saida.className = "primeira-abertura-saida pronto";
    saida.textContent = `Vault ready at ${estado.vault_path}. Close the app and open it again: it starts the instance with this vault.`;
  }
  tela.hidden = false;
  if (!campo.disabled) campo.focus();
  botao.addEventListener("click", async () => {
    botao.disabled = true;
    saida.className = "primeira-abertura-saida";
    saida.textContent = "Setting up the vault...";
    try {
      const r = await apiPost("/api/first-run", { vault_path: campo.value });
      campo.disabled = true;
      saida.className = "primeira-abertura-saida pronto";
      saida.textContent = `Vault ready at ${r.vault_path} (${r.created ? "new folder" : "existing folder"}; `
        + `folders: ${r.folders.join(", ")}). ${r.next}`;
    } catch (e) {
      saida.className = "primeira-abertura-saida recusado";
      saida.textContent = `Not saved: ${e.message}`;
      botao.disabled = false;
    }
  });
  // There is no form around the field and the button, so Enter in the field did nothing.
  campo.addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter" || botao.disabled) return;
    ev.preventDefault();
    botao.click();
  });
}

async function main() {
  // The UI is wired up before the sidecar is contacted, and unconditionally.
  // Previously a failed port lookup returned here, which left the whole window
  // inert — no ribbon, no navigation, not even the per-panel error states that
  // exist precisely for this situation. Setup touches no network, so there is no
  // reason for it to depend on the network succeeding.
  setupWindowControls();
  setupThemeToggle();
  setupServerControls();
  setupSettingsModal();
  setupModalKeys();
  setupPaneResizer();
  setupNavigation();
  setupNotesFilter();
  setupNoteActions();
  setupVectorSearch();
  setupProcesses();

  document.getElementById("llama-toggle-btn").addEventListener("click", toggleLlama);
  const engineSel = document.getElementById("engine-mode-select");
  if (engineSel) engineSel.addEventListener("change", (e) => setEngineMode(e.target.value));

  // Only now reach for the sidecar. If it cannot be found the app stays usable and
  // says so, instead of presenting a frozen shell with no explanation.
  try {
    const port = await getApiPort();
    apiToken = await getApiToken();
    apiBase = `http://127.0.0.1:${port}`;
    apiBase = origemDoPainel() || apiBase;
    _resolverApi();
  } catch (e) {
    _rejeitarApi(e);
    console.error("Could not determine sidecar port", e);
    const status = document.getElementById("status-fields");
    if (status) {
      status.innerHTML = `<span class="muted">sidecar unreachable: panels will stay empty</span>`;
    }
    return;   // navigation, ribbon and panel states are already live
  }

  // Primeira abertura (primeira_abertura.py): sem vault, o processo do painel so responde a /api/first-run, e
  // as outras rotas dao 503. A tela cobre o painel e nada mais e pedido. Daemon antigo sem a rota: segue.
  let primeira = null;
  try { primeira = await apiGet("/api/first-run"); } catch { primeira = null; }
  if (primeira && (!primeira.configured || primeira.restart_required)) {
    mostrarPrimeiraAbertura(primeira);
    return;
  }

  // O Observatorio e outra pagina: sem o endereco e o token desta, ele recebia 401 e dizia que o daemon nao respondia.
  const observatorio = document.querySelector('a[href="grimstone/index.html"]');
  if (observatorio) observatorio.setAttribute("href", `grimstone/index.html${window.location.search}`);

  const fleetRefreshBtn = document.getElementById("fleet-refresh-btn");
  if (fleetRefreshBtn) fleetRefreshBtn.addEventListener("click", refreshClients);

  const purgeBtn = document.getElementById("purge-orphans-btn");
  if (purgeBtn) purgeBtn.addEventListener("click", purgeOrphans);

  loadEngineMode();
  refreshStatus();
  refreshClients();
  loadNotesBrowser();
  loadProcessList();
  initVaultGraph();
  const activeTabBtn = tabButtons().find((b) => b.classList.contains("active"));
  if (activeTabBtn) activateTab(activeTabBtn.dataset.tab, { persist: false });

  setInterval(refreshStatus, 5000);
  setInterval(refreshClients, 5000);
  setInterval(() => {
    if (document.getElementById("dock-fleet")?.classList.contains("active")) refreshMcpConnections();
  }, 5000);
}

document.addEventListener("DOMContentLoaded", main);


// ── Vigia: alertas, agenda, recordacao e uso (painel_vigia.py) ──────────────

function vigiaQuando(iso) {
  if (!iso) return "never";
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  return isNaN(d) ? String(iso) : d.toLocaleString();
}

function vigiaTabela(cabecalho, linhas) {
  if (!linhas.length) return '<p class="muted">Nothing here yet.</p>';
  const th = cabecalho.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
  const tr = linhas.map((l) => `<tr>${l.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  return `<table class="vigia-table"><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table>`;
}

async function refreshVigia() {
  const alvo = (id) => document.getElementById(id);
  // A aba e restaurada do localStorage durante o setup, ANTES de main() saber a
  // porta do sidecar. Sem esta guarda o fetch ia para "null/api/vigia", caia no
  // servidor de arquivos e a aba mostrava "JSON.parse: unexpected character"
  // (visto na captura headless de 27/09). main() chama de novo quando a porta chega.
  if (!apiBase) {
    alvo("vigia-alertas").innerHTML = '<p class="muted">Waiting for the daemon…</p>';
    return;
  }
  let dados;
  try {
    dados = await apiGet("/api/vigia");
  } catch (err) {
    alvo("vigia-alertas").innerHTML = `<p class="muted">Could not load: ${escapeHtml(String(err))}</p>`;
    return;
  }
  const al = dados.alertas || {};
  const abertos = (al.abertos || []).map((a) => [
    `<span class="vigia-sev vigia-sev-${escapeHtml(a.severidade || "")}">${escapeHtml(a.severidade || "")}</span>`,
    escapeHtml(a.mensagem || ""), escapeHtml(vigiaQuando(a.desde))]);
  const eventos = (al.eventos || []).slice(0, 8).map((e) => [
    escapeHtml(e.tipo), escapeHtml(e.mensagem || `${e.regra} ${e.sujeito}`), escapeHtml(vigiaQuando(e.em))]);
  const at = dados.atencao || {};
  const tipos = { alert: "Alert", superseded: "Superseded note", divergent_fact: "Notes disagree", dead_paths: "Dead paths", code_gone: "Code gone", knowledge_gap: "Knowledge gap", code_changed: "Code changed" };
  const itensAt = (at.itens || []).map((i) => [escapeHtml(tipos[i.tipo] || i.tipo || ""),
    escapeHtml(i.texto || ""),
    i.tipo === "superseded" && i.old && i.new
      ? `<button class="btn-secondary-sm achado-btn" data-acao="apply" data-old="${escapeHtml(i.old)}" data-new="${escapeHtml(i.new)}" title="Write a callout into the older note (undo with History)">Apply</button> ` +
        `<button class="btn-secondary-sm achado-btn" data-acao="dismiss" data-old="${escapeHtml(i.old)}" data-new="${escapeHtml(i.new)}" title="The finding is wrong: stop flagging it">Dismiss</button>`
      : `<code>${escapeHtml(i.dica || "")}</code>`]);
  alvo("vigia-atencao").innerHTML = at.gerado_em
    ? `<p class="muted">Composed: ${escapeHtml(vigiaQuando(at.gerado_em))}</p>` +
      (itensAt.length ? vigiaTabela(["Kind", "What", "Look with"], itensAt) : '<p class="muted">Nothing needs attention.</p>')
    : '<p class="muted">Not composed yet (the alerts task writes it every 10 minutes).</p>';
  alvo("vigia-atencao").querySelectorAll(".achado-btn").forEach((btn) => btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      const r = await apiPost("/api/dream", { old: btn.dataset.old, new: btn.dataset.new, action: btn.dataset.acao });
      btn.closest("td").textContent = r.applied ? "Applied" : r.already ? "Already applied" : r.dismissed ? "Dismissed" : (r.error || "Done");
    } catch (e) {
      btn.closest("td").textContent = `Failed: ${e.message}`;
    }
  }));
  alvo("vigia-alertas").innerHTML =
    `<p class="muted">Last evaluated: ${escapeHtml(vigiaQuando(al.avaliado_em))}</p>` +
    vigiaTabela(["", "Open alert", "Since"], abertos) +
    `<h4>Recent events</h4>` + vigiaTabela(["", "Event", "When"], eventos);

  const ag = dados.agenda || {};
  const tarefas = (ag.tarefas || []).map((t) => [
    escapeHtml(t.nome), `<code>${escapeHtml(t.cron || "")}</code>`, escapeHtml(t.proxima || ""),
    // o horario da ultima execucao, e nao so o status: sem ele um "Run now" nao
    // deixava rastro visivel na linha (visto clicando pelo Playwright em 27/09)
    escapeHtml(t.ultimo_status || "never") + (t.ultima_execucao ? ` at ${escapeHtml(t.ultima_execucao.slice(11, 19))}` : "")
      + (t.falhas_seguidas ? ` (${t.falhas_seguidas} failures)` : ""),
    ag.ao_vivo ? `<button class="btn-secondary-sm vigia-run" data-name="${escapeHtml(t.nome)}">Run now</button>` : ""]);
  alvo("vigia-agenda").innerHTML = vigiaTabela(["Task", "Cron", "Next", "Last", ""], tarefas);
  alvo("vigia-agenda").querySelectorAll(".vigia-run").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true; b.textContent = "Running…";
    try { await apiPost("/api/vigia/run", { name: b.dataset.name }); } catch { /* shown on refresh */ }
    refreshVigia();
  }));

  const rc = dados.recordacao || {};
  if (rc.erro || !rc.totais) {
    alvo("vigia-recordacao").innerHTML = `<p class="muted">${escapeHtml(rc.erro || "Recall log is off.")}</p>`;
  } else {
    const tot = rc.totais;
    const lembradas = (rc.mais_lembradas || []).map((m) => [escapeHtml(m.caminho.split("/").pop()), String(m.consultas_unicas)]);
    const lacunas = (rc.lacunas || []).map((l) => [escapeHtml(l.consulta), String(l.vezes)]);
    const pos = (rc.abertas_por_posicao || []).map((p) => [String(p.posicao), String(p.devolvidas), String(p.abertas),
      p.taxa == null ? "" : `${Math.round(p.taxa * 100)}%`]);
    alvo("vigia-recordacao").innerHTML =
      `<p class="muted">${tot.consultas} searches, ${tot.consultas_unicas} distinct, ${tot.notas_ja_devolvidas} notes ever returned (last ${dados.dias} days below).</p>` +
      `<h4>Most recalled</h4>` + vigiaTabela(["Note", "Distinct queries"], lembradas) +
      `<h4>Knowledge gaps</h4>` + vigiaTabela(["Repeated question with no good answer", "Times"], lacunas) +
      `<h4>Opened by rank</h4>` + vigiaTabela(["Rank", "Returned", "Opened", "Rate"], pos);
  }

  const uso = dados.uso || {};
  if (uso.erro || !uso.ferramentas) {
    alvo("vigia-uso").innerHTML = `<p class="muted">${escapeHtml(uso.erro || "Usage ledger is off.")}</p>`;
  } else {
    const linhas = uso.ferramentas.map((f) => [escapeHtml(f.ferramenta), String(f.chamadas), String(f.erros),
      `${f.segundos_p50}s`, `${f.segundos_p95}s`]);
    // O que o Delegation Core entregou a cada cliente MCP (livro: relatorio()["por_cliente"]). Ate 15/12/2026 a aba
    // so somava por ferramenta: /api/vigia nao mandava a soma por cliente que o livro ja fazia.
    const clientes = Object.entries(uso.por_cliente || {}).sort((a, b) => b[1].chamadas - a[1].chamadas)
      .map(([nome, gasto]) => [escapeHtml(nome), String(gasto.chamadas), String(gasto.chars_entrada),
        String(gasto.chars_saida), `~${gasto.tokens_entregues_estimados}`]);
    alvo("vigia-uso").innerHTML =
      `<p class="muted">${uso.chamadas} calls; ~${uso.tokens_entregues_estimados} tokens delivered; notes pointed to add up to ~${uso.tokens_apontados_teto} tokens (upper bound of what would be read without the tool).</p>` +
      vigiaTabela(["Tool", "Calls", "Errors", "p50", "p95"], linhas) +
      `<h4>By client</h4><p class="muted">The client is the name the MCP handshake sent. Tokens are characters / 4; the model each agent runs is not in the call, so its own spend is not here.</p>` +
      vigiaTabela(["Client", "Calls", "Chars in", "Chars out", "Tokens delivered"], clientes);
  }
}

// Instance (instancia.py, GET /api/instancia; 15/12/2026). Ate esta tela, nada dizia se a janela falava com o daemon
// (MCP, agenda e servicos no mesmo processo) ou com o processo que so serve o painel.
const DONO_TEXTO = {
  app: "this app started it; closing the window stops it",
  "app-panel-only": "this app started the panel-only process; closing the window stops it",
  external: "it was already running when the app opened; the app never stops it",
  servico: "a systemd service",
  externo: "started outside the app (a terminal or another program)",
};
let instanciaAtual = null;

async function donoNoApp() {
  const invoke = window.__TAURI_INTERNALS__?.invoke || window.__TAURI__?.core?.invoke;
  if (!invoke) return null;
  try { return await invoke("get_instance_owner"); } catch { return null; }
}

function instanciaCampos(id, pares) {
  const el = document.getElementById(id);
  if (!el) return;
  el.innerHTML = pares.map(([k, v]) => {
    const vazio = v === null || v === undefined || v === "";
    return `<dt>${escapeHtml(k)}</dt><dd>${vazio ? "--" : escapeHtml(String(v))}</dd>`;
  }).join("");
}

function instanciaDuracao(s) {
  if (s === null || s === undefined) return null;
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}

// Atividade do vault (GET /api/vault/activity): versoes por dia nas ultimas 26 semanas, de agentes e de outras maos.
// Uma coluna por semana, segunda no alto. O mapa de calor por dia e a ideia do gitea, sem codigo dele.
async function carregarAtividade() {
  const alvo = document.getElementById("instancia-atividade");
  if (!alvo) return;
  try {
    const r = await apiGet("/api/vault/activity?weeks=26");
    if (r.error_type === "disabled") {
      alvo.innerHTML = '<p class="muted">Note history is off (historico_enabled=false), so there is no activity to show.</p>';
      return;
    }
    const total = (d) => d.agentes + d.outras;
    const maior = Math.max(1, ...r.dias.map(total));
    const nivel = (n) => (n === 0 ? 0 : Math.min(4, 1 + Math.floor((3 * n) / maior)));
    const celulas = r.dias.map((d) => {
      const n = total(d);
      const dica = `${d.dia}: ${n} versions (${d.agentes} by agents, ${d.outras} by other hands)`;
      return `<span class="atividade-dia nivel-${nivel(n)}" title="${escapeHtml(dica)}"></span>`;
    }).join("");
    const fora = r.fora_da_conta || {};
    alvo.innerHTML = `<div class="atividade-grade" role="img" aria-label="Vault versions per day, ${r.semanas} weeks">${celulas}</div>`
      + `<p class="muted">${r.total.agentes + r.total.outras} versions since ${escapeHtml(r.inicio)}: ${r.total.agentes} by agents, `
      + `${r.total.outras} by other hands (the hourly scan, this panel, the schedule). Not counted: ${fora.primeira_varredura ?? 0} notes `
      + `the first scan photographed and ${fora.antes ?? 0} copies kept before an edit or restore.`
      + (r.historico_desde ? ` History since ${escapeHtml(r.historico_desde)}.` : " The history is empty.") + "</p>";
  } catch (err) {
    alvo.innerHTML = `<p class="muted">Could not read the vault activity: ${escapeHtml(err.message)}</p>`;
  }
}

async function refreshInstancia() {
  carregarAtividade();
  const sub = document.getElementById("instancia-sub");
  try {
    const [d, st, noApp] = await Promise.all([
      apiGet("/api/instancia"), apiGet("/api/status").catch(() => null), donoNoApp(),
    ]);
    instanciaAtual = d;
    const dono = noApp || d.dono;
    instanciaCampos("instancia-processo", [
      ["Mode", d.modo === "daemon" ? "daemon: MCP and schedule in this process" : "panel only: no MCP in this process"],
      ["Owner", DONO_TEXTO[dono] || dono],
      ["systemd unit", d.unidade_systemd],
      ["PID", d.pid], ["Version", d.versao], ["Python", d.python],
      ["Up since (UTC)", d.desde], ["Uptime", instanciaDuracao(d.ha_s)],
      ["Config folder", d.pasta_config],
    ]);
    instanciaCampos("instancia-conexao", [
      ["MCP URL", d.mcp_url], ["MCP port", d.porta_mcp], ["Panel port", d.porta_painel],
      ["Clients seen", d.clientes],
    ]);
    const pre = document.getElementById("instancia-entrada");
    if (pre) pre.textContent = d.entrada_claude_code
      ? JSON.stringify({ "delegation-core": d.entrada_claude_code }, null, 2)
      : "The panel-only process serves no MCP. Start the daemon (delegation-core run, or the service) to connect a client.";
    const copiar = document.getElementById("instancia-copiar-mcp");
    if (copiar) copiar.disabled = !d.entrada_claude_code;
    instanciaCampos("instancia-vault", [
      ["Vault", d.vault_path], ["Indexed notes", st?.indexed_notes], ["Budget mode", d.modo_orcamento],
      ["Local model", st?.llama_state], ["Model file", st?.llama_model],
    ]);
    if (sub) sub.textContent = "This Delegation Core Office instance: who started it, where clients connect, and what it runs.";
  } catch (err) {
    if (sub) sub.textContent = `Could not read the instance: ${err.message}`;
  }
}

// Logs (GET /api/logs; 15/12/2026). Explorador de log com fonte, nivel e filtro: a ideia do grafana, sem codigo dele.
function logsClasse(linha) {
  if (/\b(ERROR|CRITICAL)\b/.test(linha)) return "nivel-erro";
  if (/\bWARNING\b/.test(linha)) return "nivel-aviso";
  return "";
}

async function refreshLogs() {
  const valor = (id) => document.getElementById(id)?.value || "";
  const meta = document.getElementById("logs-meta");
  const saida = document.getElementById("logs-saida");
  const q = new URLSearchParams({
    source: valor("logs-fonte") || "server", lines: valor("logs-linhas") || "200", grep: valor("logs-grep"),
    level: valor("logs-nivel"), noise: document.getElementById("logs-ruido")?.checked ? "1" : "0",
  });
  try {
    const r = await apiGet(`/api/logs?${q}`);
    if (!r.existe) {
      if (meta) meta.textContent = `This instance has not written ${r.fonte} yet.`;
      if (saida) saida.innerHTML = "";
      return;
    }
    // segredos_cobertos e {tipo: quantos} (registros.redigir), nao um numero.
    const cobertos = Object.values(r.segredos_cobertos || {}).reduce((a, b) => a + b, 0);
    if (meta) meta.textContent = `${r.linhas.length} lines shown, from the last ${r.lidas_do_fim} lines of the file `
      + `(${(r.tamanho_arquivo / 1024).toFixed(0)} KiB); ${cobertos} secrets covered.`;
    if (saida) {
      saida.innerHTML = r.linhas.map((l) => `<span class="${logsClasse(l)}">${escapeHtml(l)}</span>`).join("\n");
      saida.scrollTop = saida.scrollHeight;
    }
  } catch (err) {
    if (meta) meta.textContent = `Could not read the log: ${err.message}`;
  }
}

// So segue com a aba aberta: um intervalo por janela, nao um por clique.
setInterval(() => {
  const seguir = document.getElementById("logs-seguir")?.checked;
  if (seguir && document.getElementById("tab-logs")?.classList.contains("active")) refreshLogs();
}, 5000);

// As ultimas chamadas MCP numa cascata (GET /api/calls): uma linha por chamada, a barra do comeco ao fim numa regua
// comum, a que falhou na cor de erro. A cascata de spans por tempo e a ideia do langwatch, sem codigo dele.
async function carregarChamadas() {
  const alvo = document.getElementById("vigia-chamadas");
  if (!alvo) return;
  try {
    const r = await apiGet("/api/calls?minutes=30&limit=80");
    if (r.error_type === "disabled") {
      alvo.innerHTML = '<p class="muted">The usage ledger is off (livro_enabled=false), so calls are not recorded.</p>';
      return;
    }
    if (!r.chamadas.length) {
      alvo.innerHTML = `<p class="muted">No tool call in the last ${r.minutos} minutes.</p>`;
      return;
    }
    const janela = Math.max(r.janela_s, 0.001);
    const pct = (ha) => (100 * (janela - ha)) / janela;
    const linhas = r.chamadas.map((c) => {
      const esq = pct(c.inicio_ha_s);
      const larg = Math.max(0.4, pct(c.fim_ha_s) - esq);
      const dica = `${c.ferramenta} from ${c.cliente}: ${c.segundos} s, ${c.chars_saida} chars back`
        + (c.espera_s != null ? `, ${c.espera_s} s waiting for the local model` : "") + (c.erro ? `, error ${c.erro}` : "");
      return `<div class="cascata-linha${c.erro ? " falha" : ""}" title="${escapeHtml(dica)}">`
        + `<span class="cascata-nome">${escapeHtml(c.ferramenta)}</span>`
        + `<span class="cascata-trilho"><span class="cascata-barra" data-esquerda="${esq.toFixed(2)}%" data-largura="${larg.toFixed(2)}%"></span></span>`
        + `<span class="cascata-tempo">${c.segundos} s</span></div>`;
    }).join("");
    const de = r.cortado ? `the last ${r.chamadas.length} calls` : `${r.chamadas.length} calls in the last ${r.minutos} minutes`;
    alvo.innerHTML = `<p class="muted">${de}, ${r.com_erro} with an error. The ruler runs from ${Math.round(janela)} s ago to now.</p>`
      + `<div class="cascata">${linhas}</div>`;
    aplicarEstiloDosDados(alvo);
  } catch (err) {
    alvo.innerHTML = `<p class="muted">Could not read the calls: ${escapeHtml(err.message)}</p>`;
  }
}

// Aprovacoes esperando (GET /api/approvals), so para ler: aprovar e na linha de comando, porque a API do painel
// aceita o mesmo token dos clientes MCP. A lista de pedidos com o comando ao lado e a ideia do paperclip.
async function carregarAprovacoes() {
  const alvo = document.getElementById("vigia-aprovacoes");
  if (!alvo) return;
  try {
    const r = await apiGet("/api/approvals?status=pending");
    if (!r.count) {
      alvo.innerHTML = '<p class="muted">No tool call is waiting for approval.</p>';
      return;
    }
    // args_preview e um objeto (governanca.aprovacoes.previa), nao um texto: sem o JSON a celula dizia
    // "[object Object]" (visto na captura de 15/12/2026).
    const argumentos = (x) => (x == null ? "" : typeof x === "string" ? x : JSON.stringify(x));
    const linhas = r.requests.map((p) => [
      `<code>${escapeHtml(p.id)}</code>`, escapeHtml(p.tool), escapeHtml(p.client || "--"),
      escapeHtml((p.created || "--").replace("T", " ").slice(0, 16)), `<code>${escapeHtml(argumentos(p.args_preview))}</code>`,
    ]);
    alvo.innerHTML = `<p class="muted">Approve or deny in a terminal, not here: <code>delegation-core approvals approve &lt;id&gt;</code> or <code>deny &lt;id&gt;</code>. This panel uses the same token as the MCP clients, so an agent must not be able to approve its own request.</p>`
      + vigiaTabela(["Id", "Tool", "Client", "Asked", "Arguments"], linhas);
  } catch (err) {
    alvo.innerHTML = `<p class="muted">Could not read the approvals: ${escapeHtml(err.message)}</p>`;
  }
}

// A entrada vem com um marcador no lugar do token (a API nao devolve o token); a janela ja tem o token e troca aqui.
async function copiarEntradaMcp() {
  const aviso = document.getElementById("instancia-copiado");
  const d = instanciaAtual;
  if (!d?.entrada_claude_code) return;
  const texto = JSON.stringify({ "delegation-core": d.entrada_claude_code }, null, 2)
    .replaceAll(d.marcador_token, apiToken);
  try {
    await navigator.clipboard.writeText(texto);
    if (aviso) aviso.textContent = "Copied, with this instance's token. Paste it under mcpServers in ~/.claude.json.";
  } catch (err) {
    if (aviso) aviso.textContent = `Copy failed (${err.message}). Copy the text above and put the server_token from config.json in place of ${d.marcador_token}.`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const lr = document.getElementById("logs-refresh-btn");
  if (lr) lr.addEventListener("click", refreshLogs);
  for (const id of ["logs-fonte", "logs-nivel", "logs-linhas", "logs-ruido"]) {
    document.getElementById(id)?.addEventListener("change", refreshLogs);
  }
  document.getElementById("logs-grep")?.addEventListener("keydown", (e) => { if (e.key === "Enter") refreshLogs(); });
  const ir = document.getElementById("instancia-refresh-btn");
  if (ir) ir.addEventListener("click", refreshInstancia);
  const ic = document.getElementById("instancia-copiar-mcp");
  if (ic) ic.addEventListener("click", copiarEntradaMcp);
});

document.addEventListener("DOMContentLoaded", () => {
  const b = document.getElementById("vigia-refresh-btn");
  if (b) b.addEventListener("click", () => { refreshVigia(); carregarAprovacoes(); carregarChamadas(); });
  const fb = document.getElementById("fatos-buscar");
  const fd = document.getElementById("fatos-divergentes");
  const fq = document.getElementById("fatos-q");
  if (fb) fb.addEventListener("click", () => carregarFatos(fq.value.trim(), false));
  if (fd) fd.addEventListener("click", () => carregarFatos("", true));
  if (fq) fq.addEventListener("keydown", (e) => { if (e.key === "Enter") carregarFatos(fq.value.trim(), false); });
});

// Fatos duraveis (painel_resposta.fatos): valor atual e de qual nota veio, e
// onde as notas discordam. O mesmo armazem que o vault_facts do agente le.
async function carregarFatos(q, divergentes) {
  const alvo = document.getElementById("vigia-fatos");
  alvo.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const d = await apiGet(`/api/facts?q=${encodeURIComponent(q)}&divergent=${divergentes ? 1 : 0}`);
    alvo.innerHTML = renderFatos(d, divergentes);
  } catch (e) {
    alvo.innerHTML = `<p class="muted">Could not load: ${escapeHtml(String(e.message || e))}</p>`;
  }
}

function renderFatos(d, divergentes) {
  const st = d.stats || {};
  const cab = `<p class="muted">${st.facts ?? 0} facts from ${st.notes ?? 0} notes.</p>`;
  const grupos = d.groups || [];
  if (!grupos.length) return cab + `<p class="muted">${divergentes ? "No disagreements." : "No fact matches."}</p>`;
  const linhas = grupos.map((g) => {
    const outros = divergentes && g.conflict
      ? `\`${escapeHtml(g.conflict[0].value)}\` (${escapeHtml(g.conflict[0].note)}) vs \`${escapeHtml(g.conflict[1].value)}\` (${escapeHtml(g.conflict[1].note)})`
      : `${escapeHtml(g.current)}`;
    return [escapeHtml(g.subject), escapeHtml(g.attribute), outros, escapeHtml(g.current_from || ""), String((g.values || []).length)];
  });
  return cab + vigiaTabela(["Subject", "Attribute", divergentes ? "Disagreement" : "Current value", "From", "Values"], linhas);
}


// ── Historico da nota (painel_historico.py) ─────────────────────────────────

function historicoRenderDiff(texto) {
  return texto.split("\n").map((l) => {
    const cls = l.startsWith("+") && !l.startsWith("+++") ? "hist-mais"
      : l.startsWith("-") && !l.startsWith("---") ? "hist-menos" : "";
    return `<span class="${cls}">${escapeHtml(l)}</span>`;
  }).join("\n");
}

async function toggleNoteHistory() {
  const el = document.getElementById("note-history");
  if (!el || !currentNotePath) return;
  if (!el.hidden) { el.hidden = true; return; }
  el.hidden = false;
  el.innerHTML = '<p class="muted">Loading versions…</p>';
  let dados;
  try {
    dados = await apiGet(`/api/vault/note/history?path=${encodeURIComponent(currentNotePath)}`);
  } catch (err) {
    el.innerHTML = `<p class="muted">${escapeHtml(String(err))}</p>`;
    return;
  }
  const vs = dados.versions || [];
  if (!vs.length) {
    el.innerHTML = '<p class="muted">No saved versions yet. Versions are captured before and after relink, maintenance, rename, dashboard edits, and every hour.</p>';
    return;
  }
  const linhas = vs.map((v) => `<tr>
      <td>v${v.n}</td><td>${escapeHtml(new Date(v.registrado_em * 1000).toLocaleString())}</td>
      <td>${escapeHtml(v.origem || "")}</td><td>${v.tamanho} B</td>
      <td>${v.n > 1 ? `<button class="btn-secondary-sm hist-diff" data-n="${v.n}">Diff vs current</button>
        <button class="btn-secondary-sm hist-restore" data-id="${v.id}">Restore</button>` : "current"}</td></tr>`).join("");
  el.innerHTML = `<h4>Versions</h4><table class="vigia-table">${linhas}</table><pre class="hist-diff-out" hidden></pre>`;
  const saida = el.querySelector(".hist-diff-out");
  el.querySelectorAll(".hist-diff").forEach((b) => b.addEventListener("click", async () => {
    try {
      const d = await apiGet(`/api/vault/note/diff?path=${encodeURIComponent(currentNotePath)}&from=${b.dataset.n}&to=1`);
      saida.hidden = false;
      saida.innerHTML = d.diff ? historicoRenderDiff(d.diff) : escapeHtml(d.error || "no difference");
    } catch (err) { saida.hidden = false; saida.textContent = String(err); }
  }));
  el.querySelectorAll(".hist-restore").forEach((b) => b.addEventListener("click", async () => {
    keepDraft();
    b.disabled = true; b.textContent = "Restoring…";
    try {
      await apiPost("/api/vault/note/restore", { path: currentNotePath, version_id: Number(b.dataset.id) });
      el.hidden = true;
      selectNote(currentNotePath, null);
    } catch (err) { b.textContent = "Failed"; }
  }));
}

document.addEventListener("DOMContentLoaded", () => {
  const b = document.getElementById("btn-note-history");
  if (b) b.addEventListener("click", toggleNoteHistory);
});

// ── Revolutionary Omni-Hub Studios (v0.12.0) ─────────────────────────────────

// 1. Skills & Prompt Sanitizer Studio
let skillsLoaded = false;
let currentSkills = [];

async function refreshSkillsStudio() {
  if (!skillsLoaded) {
    skillsLoaded = true;
    await searchSkills("");
  }
}

async function searchSkills(query) {
  const listEl = document.getElementById("skills-list");
  if (!listEl) return;
  listEl.innerHTML = '<div class="pane-state"><div class="spinner"></div><div class="pane-state-title">Searching skills…</div></div>';
  try {
    const data = await apiGet(`/api/cores/skills?q=${encodeURIComponent(query)}&limit=40`);
    currentSkills = data.results || [];
    const countBadge = document.getElementById("skills-count-badge");
    const studioBadge = document.getElementById("skills-studio-count");
    if (countBadge) countBadge.textContent = `${data.count} Skills Found`;
    if (studioBadge) studioBadge.textContent = `${data.count} Listed`;

    if (!currentSkills.length) {
      listEl.innerHTML = '<div class="pane-state"><div class="pane-state-title">No skills match query</div><div class="pane-state-hint">Try searching for python, test, audit, git...</div></div>';
      return;
    }

    listEl.innerHTML = currentSkills.map((s, idx) => `
      <div class="dock-item-entry" data-idx="${idx}">
        <div class="dock-item-title">${escapeHtml(s.title || `Skill #${s.id}`)}</div>
        <div class="dock-item-sub">${escapeHtml(s.source_repo || "--")} • ${escapeHtml(skillTrecho(s).slice(0, 48))}…</div>
      </div>
    `).join("");

    listEl.querySelectorAll(".dock-item-entry").forEach((el) => {
      el.addEventListener("click", () => {
        listEl.querySelectorAll(".dock-item-entry").forEach((e) => e.classList.remove("active"));
        el.classList.add("active");
        const idx = Number(el.dataset.idx);
        renderSkillDetail(currentSkills[idx]);
      });
    });

    if (currentSkills.length > 0) {
      renderSkillDetail(currentSkills[0]);
    }
  } catch (err) {
    listEl.innerHTML = `<div class="pane-state"><div class="pane-state-title">Failed to load skills</div><div class="pane-state-hint">${escapeHtml(String(err))}</div></div>`;
  }
}

// A linha da busca (registry.search) traz as colunas do catalogo: id, source_repo, title, category, rel_path,
// char_count e snippet, este com as marcas <b> do FTS. Ate 15/12/2026 a tela lia source, description, type e
// instructions, que a busca nunca mandou: o selo dizia sempre "community", o tipo "agent-prompt", a descricao
// "No description provided." e o bloco de instrucoes mostrava a linha da busca em JSON. O texto inteiro so vem
// por /api/cores/skill?id=.
function skillTrecho(s) {
  return (s.snippet || "").replace(/<\/?b>/g, "");
}

async function renderSkillDetail(skill) {
  const card = document.getElementById("skill-inspector-card");
  if (!card || !skill) return;
  card.dataset.skillId = String(skill.id);
  card.innerHTML = `
    <div class="panel-header-row">
      <h3>${escapeHtml(skill.title || "Skill Inspector")}</h3>
      <span class="badge-accent">${escapeHtml(skill.source_repo || "--")}</span>
    </div>
    <div class="skill-resumo">
      <div class="card-detail-subtext skill-id">ID: <strong>${skill.id ?? "--"}</strong> | Category: <strong>${escapeHtml(skill.category || "--")}</strong></div>
      <p class="skill-descricao">${escapeHtml(skillTrecho(skill) || "No excerpt.")}</p>
    </div>
    <div class="block-header skill-bloco-titulo">EXECUTION INSTRUCTIONS & PROMPT</div>
    <pre class="skill-instrucoes">Loading…</pre>
  `;
  const pre = card.querySelector(".skill-instrucoes");
  let texto;
  try {
    const inteira = await apiGet(`/api/cores/skill?id=${encodeURIComponent(skill.id)}`);
    texto = inteira.content || "";
  } catch (err) {
    texto = `Could not load the skill: ${err.message}`;
  }
  // Outro clique pode ter trocado a skill enquanto o pedido voltava.
  if (card.dataset.skillId === String(skill.id)) pre.textContent = texto;
}

async function runPromptSanitizer() {
  const input = document.getElementById("sanitizer-input");
  const resultsBox = document.getElementById("sanitizer-results-box");
  const scoreBadge = document.getElementById("sanitizer-score-badge");
  const clichesChips = document.getElementById("sanitizer-cliches-chips");
  const humanizerChips = document.getElementById("sanitizer-humanizer-chips");
  const purifiedText = document.getElementById("sanitizer-purified-text");
  if (!input || !input.value.trim()) return;

  const btn = document.getElementById("btn-sanitize-prompt");
  if (btn) { btn.disabled = true; btn.textContent = "Auditing…"; }

  try {
    const res = await apiPost("/api/cores/sanitize", { text: input.value.trim() });
    if (resultsBox) resultsBox.hidden = false;
    const audit = res.audit || {};
    // O score vem de 0 a 1 (PromptSanitizer.audit: 1 menos 0,1 por violacao) e os cliches em `slop_detected`. Ate
    // 15/12/2026 a tela mostrava o score cru "de 100", com limiar 80 (todo texto vermelho, o limpo como "1/100"), e
    // lia `patterns_flagged` ou `cliches`, que a API nunca mandou: sempre "0 Cliches Flagged".
    const pct = Math.round((res.score ?? 1) * 100);
    const violacoes = audit.total_violations ?? 0;
    if (scoreBadge) {
      scoreBadge.textContent = `Quality Score: ${pct}/100, ${violacoes} ${violacoes === 1 ? "violation" : "violations"}`;
      scoreBadge.className = pct >= 80 ? "badge-status online" : "badge-status offline";
    }

    const cliches = audit.slop_detected || [];
    if (clichesChips) {
      if (cliches.length > 0) {
        clichesChips.innerHTML = cliches.map((c) => `<span class="chip-cliche">${escapeHtml(c)}</span>`).join("");
      } else {
        clichesChips.innerHTML = '<span class="badge-status online">✓ 0 Clichés Flagged</span>';
      }
    }

    // Os padroes do humanizer (sanitizer/humanizer.py) vem em `audit.humanizer`, uma entrada por secao e trecho, e
    // contam em total_violations. Ate 15/12/2026 a tela so mostrava `slop_detected`: "The report is ready. I hope this
    // helps!" saia com 90/100 e "0 Cliches Flagged", sem dizer o que tirou os 10 (medido no servidor de teste).
    const marcas = audit.humanizer || [];
    if (humanizerChips) {
      humanizerChips.innerHTML = marcas.length
        ? marcas.map((marca) => {
          const dica = `Section ${marca.secao} of the humanizer SKILL.md: ${marca.padrao}`
            + (marca.fraco_sozinho ? ". Weak alone: it only counts when the text has another sign." : "");
          return `<span class="chip-humanizer${marca.fraco_sozinho ? " fraco" : ""}" title="${escapeHtml(dica)}">`
            + `${escapeHtml(marca.trecho)}<span class="chip-humanizer-padrao">${escapeHtml(String(marca.secao))}. `
            + `${escapeHtml(marca.padrao)}${marca.fraco_sozinho ? ", weak alone" : ""}</span></span>`;
        }).join("")
        : '<span class="badge-subtle">No humanizer pattern</span>';
    }

    if (purifiedText) {
      purifiedText.textContent = res.purified || input.value;
    }
  } catch (err) {
    if (scoreBadge) scoreBadge.textContent = `Error: ${err.message}`;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Audit & Purify"; }
  }
}

// 2. Document Conversion Studio (MarkItDown + optional ocrmypdf CLI)
async function refreshMultimodalStudio() {
  // ready state
}

async function runMultimodalConvert() {
  const input = document.getElementById("mm-file-input");
  const preview = document.getElementById("mm-convert-preview");
  const btn = document.getElementById("btn-mm-convert");
  const path = input ? input.value.trim() : "";
  if (!path) return;

  if (btn) { btn.disabled = true; btn.textContent = "Converting…"; }
  if (preview) preview.innerHTML = '<div class="pane-state"><div class="spinner"></div><div class="pane-state-title">Converting via MarkItDown…</div></div>';

  try {
    const res = await apiPost("/api/cores/multimodal/convert", { file_path: path });
    // A forma muda com o arquivo (MultimodalPipeline.ingest_asset): documento manda `markdown`, audio manda
    // `transcription`, e arquivo que nao existe manda `status` "ERROR" com `error`, em HTTP 200.
    const texto = res.error || res.markdown || res.transcription || "";
    const ocr = res.ocr;
    const ocrmypdf = ocr?.ocrmypdf;
    const selo = (estado) => `<span class="badge-status ${estado === "SUCCESS" ? "online" : "offline"}">${escapeHtml(estado || "--")}</span>`;
    let linhasOcr = "";
    if (ocr) {
      linhasOcr += `<div class="mm-ocr"><span class="mm-ocr-rotulo">OCR</span>${selo(ocr.status)}`
        + `<span class="mm-ocr-detalhe">${escapeHtml(ocr.engine || "")}</span></div>`;
    }
    if (ocrmypdf) {
      const saida = ocrmypdf.exit_code != null ? ` (exit ${ocrmypdf.exit_code}, ${ocrmypdf.exit_name || "?"})` : "";
      linhasOcr += `<div class="mm-ocr" data-ocrmypdf="${escapeHtml(ocrmypdf.status || "")}">`
        + `<span class="mm-ocr-rotulo">ocrmypdf</span>${selo(ocrmypdf.status)}`
        + `<span class="mm-ocr-detalhe">${escapeHtml((ocrmypdf.message || "") + saida)}</span></div>`;
    }
    if (preview) {
      preview.innerHTML = `
        <div class="mm-resultado-topo">
          <span class="badge-status ${res.status === "SUCCESS" ? "online" : "offline"}">${escapeHtml(res.status || "--")}</span>
          <span class="badge-accent">${escapeHtml(res.pipeline || "--")}</span>
        </div>
        ${linhasOcr}
        <pre class="mm-resultado-texto">${escapeHtml(texto || "No text extracted.")}</pre>
      `;
    }
  } catch (err) {
    if (preview) {
      preview.innerHTML = `<div class="pane-state"><div class="pane-state-title">Conversion Failed</div><div class="pane-state-hint">${escapeHtml(String(err))}</div></div>`;
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Convert to Markdown"; }
  }
}

// 3. Host Telemetry, Context Pruning & Self-Hosted Reference Catalog
async function loadSelfHostedCatalog(domain = "") {
  const listEl = document.getElementById("selfhosted-catalog-list");
  const countBadge = document.getElementById("selfhosted-count-badge");
  const glanceSh = document.getElementById("glance-selfhosted");
  const filterSel = document.getElementById("selfhosted-domain-filter");
  try {
    const qs = domain ? `?category=${encodeURIComponent(domain)}` : "";
    const data = await apiGet(`/api/cores/selfhosted${qs}`);
    const services = Array.isArray(data?.services) ? data.services : (Array.isArray(data) ? data : []);
    const count = data?.count ?? services.length;

    if (filterSel && filterSel.options.length <= 1 && Array.isArray(data?.domains)) {
      filterSel.innerHTML = '<option value="">all domains</option>'
        + data.domains.map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join("");
      if (domain) filterSel.value = domain;
    }

    if (countBadge) countBadge.textContent = `${count} ${count === 1 ? "service" : "services"}`;
    if (glanceSh && (!domain || glanceSh.textContent.startsWith("--"))) {
      glanceSh.textContent = `${count} ${count === 1 ? "service" : "services"}`;
    }

    if (listEl) {
      if (!services.length) {
        listEl.innerHTML = '<p class="muted">No services match this domain.</p>';
      } else {
        const rows = services.map((s) => `
          <tr>
            <td><strong>${escapeHtml(s.name || "--")}</strong></td>
            <td><code>${escapeHtml(s.domain || "--")}</code></td>
            <td><code>${s.port ?? "--"}</code></td>
            <td>${escapeHtml(s.role || "--")}</td>
            <td><code>${escapeHtml(s.upstream_repo || "--")}</code></td>
          </tr>
        `).join("");
        listEl.innerHTML = `<table class="selfhosted-table">
          <thead><tr><th>Service</th><th>Domain</th><th>Port</th><th>Role</th><th>Upstream</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`;
      }
    }
  } catch (err) {
    if (listEl) listEl.innerHTML = `<p class="muted">Could not load catalog: ${escapeHtml(err.message)}</p>`;
  }
}

async function refreshTelemetryStudio() {
  const domain = document.getElementById("selfhosted-domain-filter")?.value || "";
  loadSelfHostedCatalog(domain);
  try {
    const data = await apiGet("/api/cores/hardware");
    const disk = data.disk_home || {};
    const ram = data.memory_ram;
    const load = data.system_load;

    const fill = document.getElementById("hw-btrfs-fill");
    const usedPct = document.getElementById("hw-btrfs-used-pct");
    const freeGb = document.getElementById("hw-btrfs-free-gb");
    const glanceNvme = document.getElementById("glance-nvme");

    const diskPct = disk.used_pct;
    if (fill) fill.style.width = diskPct != null ? `${Math.min(Math.max(diskPct, 0), 100)}%` : "0%";
    if (usedPct) usedPct.textContent = diskPct != null ? `${diskPct}% used` : "--% used";
    if (freeGb) freeGb.textContent = `${disk.free_gb ?? "--"} GB free of ${disk.total_gb ?? "--"} GB`;
    const diskPath = document.getElementById("hw-disk-path");
    if (diskPath) diskPath.textContent = disk.path || "--";
    const host = document.getElementById("hw-host");
    if (host) host.textContent = data.host || "--";
    if (glanceNvme) glanceNvme.textContent = disk.free_gb != null ? `${disk.free_gb} GB free (${diskPct ?? "--"}% used)` : "--";

    const ramFill = document.getElementById("hw-ram-fill");
    const ramPctEl = document.getElementById("hw-ram-used-pct");
    const ramFreeEl = document.getElementById("hw-ram-free-gb");
    const ramUsedEl = document.getElementById("hw-ram-used-gb");
    const glanceRam = document.getElementById("glance-ram");
    if (ram && typeof ram === "object") {
      const ramPct = ram.used_pct;
      if (ramFill) ramFill.style.width = ramPct != null ? `${Math.min(Math.max(ramPct, 0), 100)}%` : "0%";
      if (ramPctEl) ramPctEl.textContent = ramPct != null ? `${ramPct}% used` : "--% used";
      if (ramFreeEl) ramFreeEl.textContent = `${ram.available_gb ?? "--"} GB available of ${ram.total_gb ?? "--"} GB`;
      if (ramUsedEl) ramUsedEl.textContent = ram.used_gb != null ? `${ram.used_gb} GB` : "-- GB";
      if (glanceRam) glanceRam.textContent = `${ram.used_gb ?? "--"} / ${ram.total_gb ?? "--"} GB (${ramPct ?? "--"}%)`;
    } else {
      if (ramFill) ramFill.style.width = "0%";
      if (ramPctEl) ramPctEl.textContent = "n/a";
      if (ramFreeEl) ramFreeEl.textContent = "--";
      if (ramUsedEl) ramUsedEl.textContent = "--";
      if (glanceRam) glanceRam.textContent = "n/a";
    }

    const load1m = document.getElementById("hw-load-1m");
    const load5m = document.getElementById("hw-load-5m");
    const glanceLoad = document.getElementById("glance-load");
    if (load && load.load_1m != null && load.load_5m != null) {
      const l1 = Number(load.load_1m).toFixed(2);
      const l5 = Number(load.load_5m).toFixed(2);
      if (load1m) load1m.textContent = l1;
      if (load5m) load5m.textContent = l5;
      if (glanceLoad) glanceLoad.textContent = `${l1} / ${l5}`;
    } else {
      if (load1m) load1m.textContent = "n/a";
      if (load5m) load5m.textContent = "n/a";
      if (glanceLoad) glanceLoad.textContent = "n/a";
    }
  } catch { /* ignore */ }
}

async function runPruneBenchmark() {
  const input = document.getElementById("prune-test-input");
  const badge = document.getElementById("prune-stats-result");
  const preview = document.getElementById("prune-output-preview");
  const btn = document.getElementById("btn-test-prune");
  const text = input ? input.value.trim() : "";
  if (!text) return;

  if (btn) { btn.disabled = true; btn.textContent = "Compressing…"; }
  try {
    const res = await apiPost("/api/cores/prune", { text });
    if (badge) {
      badge.hidden = false;
      const ratio = typeof res.reduction_ratio === "string" ? res.reduction_ratio
        : (res.original_chars ? `${((1 - res.pruned_chars / res.original_chars) * 100).toFixed(1)}%` : "--");
      const saved = res.tokens_saved_estimate ?? "--";
      const ccr = res.ccr_hash ? ` | CCR ${res.ccr_hash}` : "";
      badge.textContent = `Reduction: ${ratio} | ${res.original_chars ?? "--"} to ${res.pruned_chars ?? "--"} chars, about ${saved} tokens (chars / 3.8)${ccr}`;
    }
    if (preview) {
      const pruned = res.pruned_text ?? res.reduced_text ?? "";
      preview.textContent = pruned;
      preview.hidden = !pruned;
    }
  } catch (err) {
    if (badge) { badge.hidden = false; badge.textContent = `Error: ${err.message}`; }
    if (preview) preview.hidden = true;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Run Pruning Benchmark"; }
  }
}

// ── DOM Listeners for Office Studios ─────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  // Skills
  const filterInput = document.getElementById("skills-filter");
  let filterTimer = null;
  if (filterInput) {
    filterInput.addEventListener("input", (e) => {
      clearTimeout(filterTimer);
      filterTimer = setTimeout(() => searchSkills(e.target.value.trim()), 250);
    });
  }
  const btnSanitize = document.getElementById("btn-sanitize-prompt");
  if (btnSanitize) btnSanitize.addEventListener("click", runPromptSanitizer);

  const btnCopyPurified = document.getElementById("btn-copy-purified");
  if (btnCopyPurified) {
    btnCopyPurified.addEventListener("click", () => {
      const text = document.getElementById("sanitizer-purified-text")?.textContent || "";
      if (text) {
        navigator.clipboard?.writeText(text);
        btnCopyPurified.textContent = "Copied!";
        setTimeout(() => { btnCopyPurified.textContent = "Copy"; }, 1500);
      }
    });
  }

  // Documents
  const btnConvert = document.getElementById("btn-mm-convert");
  if (btnConvert) btnConvert.addEventListener("click", runMultimodalConvert);
  const mmInput = document.getElementById("mm-file-input");
  if (mmInput) {
    mmInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") runMultimodalConvert();
    });
  }

  // Telemetry & Self-Hosted Catalog
  const btnTelemRefresh = document.getElementById("btn-telemetry-full-refresh");
  if (btnTelemRefresh) btnTelemRefresh.addEventListener("click", refreshTelemetryStudio);
  const btnGlanceRefresh = document.getElementById("btn-refresh-telemetry");
  if (btnGlanceRefresh) btnGlanceRefresh.addEventListener("click", refreshTelemetryStudio);
  const btnPrune = document.getElementById("btn-test-prune");
  if (btnPrune) btnPrune.addEventListener("click", runPruneBenchmark);
  const shFilter = document.getElementById("selfhosted-domain-filter");
  if (shFilter) {
    shFilter.addEventListener("change", (e) => loadSelfHostedCatalog(e.target.value));
  }
});
