// Observatorio do delegation-core: o vault como ceu, o codigo por repositorio de origem e o estado do servidor.
// JavaScript puro, sem dependencia e sem etapa de build, como o painel classico. So le: nada aqui grava no vault.
"use strict";

const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, ...filhos) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const f of filhos) if (f != null) n.append(f);
  return n;
};
const numero = (n) => new Intl.NumberFormat(idioma === "pt" ? "pt-BR" : "en-US").format(n ?? 0);
const guardar = (k, v) => { try { localStorage.setItem("dc.observatorio." + k, v); } catch { /* sem armazenamento */ } };
const lembrar = (k) => { try { return localStorage.getItem("dc.observatorio." + k); } catch { return null; } };

// ---------------------------------------------------------------- idiomas

const TEXTOS = {
  pt: {
    pular: "Pular para o conteúdo", produto: "Observatório do delegation-core", vista_ceu: "Céu", vista_codigo: "Código",
    vista_painel: "Painel", hud_daemon: "daemon", hud_indice: "notas no índice", hud_clientes: "clientes",
    hud_modelo: "modelo local", buscar: "buscar", tema: "tema", arquivo: "Arquivo", filtrar_pastas: "Filtrar pastas e notas",
    mais: "mais", enquadrar: "enquadrar", tocar: "tocar", parar: "parar", linha_do_tempo: "Linha do tempo do vault", lente: "Lente",
    lente_vazia: "Escolha uma estrela no céu, uma nota no arquivo, ou aperte Ctrl K.",
    apontam_para_ca: "Quem aponta para cá", para_onde_aponta: "Para onde aponta",
    codigo_titulo: "Todo o código, por repositório de origem", modulos: "Módulos", ferramentas: "Ferramentas MCP",
    filtrar_ferramentas: "Filtrar ferramentas", estante: "Estante de referência",
    estante_nota: "Repositórios de código aberto guardados como referência. A marca laranja indica os que já têm código aqui.",
    servidor: "Servidor", clientes_ligados: "Clientes ligados", atencao: "Pede atenção", processos: "Processos em andamento",
    vault_em_numeros: "O vault em números", atalho_vistas: "vistas", atalho_filtro: "filtrar", atalho_paleta: "ir para nota",
    atalho_fechar: "fechar", paleta_rotulo: "Ir para nota ou comando",
    paleta_dica: "Digite o nome de uma nota. Comece com ? para buscar por significado.",
    vivo: "no ar", fora: "fora do ar", ligado: "ligado", desligado: "desligado", nenhum: "nenhum", nada: "nada aqui",
    demo: "Dados de demonstração: o daemon não foi alcançado. Nada do que aparece aqui é o seu vault.",
    sem_daemon: "O daemon não respondeu. A visão do código funciona sem ele; o céu e o painel, não.",
    notas: "notas", ligacoes: "ligações", mostrando: "mostrando as {a} mais novas de {b}", geradas_fora: "{n} artigos gerados de fora",
    ate: "até", sem_data: "sem data no nome", de: "de", linhas: "linhas", autoral: "autoral", licenca: "licença",
    como_veio: "como veio", origem: "origem", onde_esta: "onde está", paridade: "paridade medida", todos: "todas as origens",
    resumo_codigo: "{l} linhas em {m} módulos e {a} arquivos · {f} ferramentas MCP · {t} testes em {ta} arquivos",
    leitura: "leitura", escrita: "escrita", destrutiva: "destrutiva", vendorizado: "copiado inteiro", copiado: "arquivos copiados",
    portado: "portado para Python", versao: "versão", vault: "vault", modo: "modo do motor", sintese: "síntese",
    orcamento: "orçamento", chamadas: "chamadas", ha: "há", agora: "agora", passos: "passos", quebrada: "sem destino",
    cmd_ceu: "Abrir o céu", cmd_codigo: "Abrir o código por repositório", cmd_painel: "Abrir o painel de estado",
    cmd_tema: "Trocar o tema claro e escuro", cmd_idioma: "Switch to English", comando: "comando", nota: "nota", achado: "achado",
    classico: "Painel clássico", data: "data", tamanho: "tamanho", pasta: "pasta", sem_processos: "nenhum processo ativo",
    sem_clientes: "nenhum cliente ligado", tudo_calmo: "nada pedindo atenção",
    escala_log: "barras em escala logarítmica; o número ao lado é o exato",
  },
  en: {
    pular: "Skip to content", produto: "delegation-core Observatory", vista_ceu: "Sky", vista_codigo: "Code",
    vista_painel: "Status", hud_daemon: "daemon", hud_indice: "indexed notes", hud_clientes: "clients",
    hud_modelo: "local model", buscar: "search", tema: "theme", arquivo: "Archive", filtrar_pastas: "Filter folders and notes",
    mais: "more", enquadrar: "fit", tocar: "play", parar: "stop", linha_do_tempo: "Vault timeline", lente: "Lens",
    lente_vazia: "Pick a star in the sky, a note in the archive, or press Ctrl K.",
    apontam_para_ca: "Links to this note", para_onde_aponta: "Links from this note",
    codigo_titulo: "All the code, by source repository", modulos: "Modules", ferramentas: "MCP tools",
    filtrar_ferramentas: "Filter tools", estante: "Reference shelf",
    estante_nota: "Open source repositories kept as reference. The orange mark shows the ones with code in here.",
    servidor: "Server", clientes_ligados: "Connected clients", atencao: "Needs attention", processos: "Processes in progress",
    vault_em_numeros: "The vault in numbers", atalho_vistas: "views", atalho_filtro: "filter", atalho_paleta: "go to note",
    atalho_fechar: "close", paleta_rotulo: "Go to note or command",
    paleta_dica: "Type a note name. Start with ? to search by meaning.",
    vivo: "up", fora: "down", ligado: "on", desligado: "off", nenhum: "none", nada: "nothing here",
    demo: "Demo data: the daemon could not be reached. Nothing shown here is your vault.",
    sem_daemon: "The daemon did not answer. The code view works without it; the sky and the status view do not.",
    notas: "notes", ligacoes: "links", mostrando: "showing the newest {a} of {b}", geradas_fora: "{n} generated articles left out",
    ate: "up to", sem_data: "no date in the name", de: "of", linhas: "lines", autoral: "original", licenca: "license",
    como_veio: "how it came", origem: "source", onde_esta: "where it lives", paridade: "measured parity", todos: "all sources",
    resumo_codigo: "{l} lines in {m} modules and {a} files · {f} MCP tools · {t} tests in {ta} files",
    leitura: "read", escrita: "write", destrutiva: "destructive", vendorizado: "vendored whole", copiado: "files copied",
    portado: "ported to Python", versao: "version", vault: "vault", modo: "engine mode", sintese: "synthesis",
    orcamento: "budget", chamadas: "calls", ha: "", agora: "now", passos: "steps", quebrada: "no target",
    cmd_ceu: "Open the sky", cmd_codigo: "Open the code by repository", cmd_painel: "Open the status view",
    cmd_tema: "Toggle light and dark theme", cmd_idioma: "Mudar para português", comando: "command", nota: "note", achado: "match",
    classico: "Classic dashboard", data: "date", tamanho: "size", pasta: "folder", sem_processos: "no active process",
    sem_clientes: "no client connected", tudo_calmo: "nothing needs attention",
    escala_log: "bars on a log scale; the number beside each is exact",
  },
};
let idioma = lembrar("idioma") || ((navigator.language || "pt").toLowerCase().startsWith("pt") ? "pt" : "en");
const t = (chave, vars = {}) => {
  let s = (TEXTOS[idioma] && TEXTOS[idioma][chave]) ?? TEXTOS.pt[chave] ?? chave;
  for (const [k, v] of Object.entries(vars)) s = s.replace("{" + k + "}", v);
  return s;
};
function aplicarIdioma() {
  document.documentElement.lang = idioma;
  for (const n of document.querySelectorAll("[data-t]")) n.textContent = t(n.dataset.t);
  $("trocar-idioma").textContent = idioma === "pt" ? "EN" : "PT";
  $("filtro-arquivo").placeholder = $("filtro-ferramentas").placeholder = t("atalho_filtro");
  document.querySelector(".marca").title = t("classico");
}

// ---------------------------------------------------------------- API

// A mesma porta do painel classico; `tests/test_painel_observatorio.py` falha se as duas divergirem.
const PORTA_PADRAO_DO_PAINEL = 8788;
let apiBase = null, apiToken = "", demo = null, semDaemon = false;

async function descobrirApi() {
  const q = new URLSearchParams(location.search);
  if (q.has("demo")) return false;
  if (window.__TAURI_INTERNALS__) {
    const { invoke } = window.__TAURI_INTERNALS__;
    apiBase = `http://127.0.0.1:${await invoke("get_api_port")}`;
    apiToken = await invoke("get_api_token");
    return true;
  }
  const porta = Number.parseInt(q.get("port") ?? "", 10);
  // Servido pelo proprio sidecar (http://127.0.0.1:<porta>/grimstone/), a API mora na mesma origem.
  apiBase = Number.isInteger(porta) && porta > 0 && porta < 65536 ? `http://127.0.0.1:${porta}`
    : location.protocol === "http:" && location.pathname.includes("/grimstone/") && !q.has("port") && location.port
      ? location.origin : `http://127.0.0.1:${PORTA_PADRAO_DO_PAINEL}`;
  apiToken = q.get("token") || "";
  return true;
}

async function api(caminho) {
  if (demo) return respostaDeDemo(caminho);
  if (semDaemon) throw new Error(t("sem_daemon"));
  const r = await fetch(apiBase + caminho, { headers: apiToken ? { Authorization: `Bearer ${apiToken}` } : {} });
  const corpo = await r.json();
  if (!r.ok) throw new Error(corpo.error || `${caminho}: HTTP ${r.status}`);
  return corpo;
}

function respostaDeDemo(caminho) {
  const u = new URL(caminho, "http://demo");
  const q = u.searchParams, d = demo;
  switch (u.pathname) {
    case "/api/status": return d.status;
    case "/api/clients": return { clients: d.clients };
    case "/api/vault/graph": return d.graph;
    case "/api/vault/tree": return { directories: d.directories };
    case "/api/processes": return { count: d.processes.length, processes: d.processes };
    case "/api/vigia": return d.vigia;
    case "/api/vault/notes": {
      const dir = q.get("dir"), ini = Number(q.get("offset") || 0), lim = Number(q.get("limit") || 200);
      const todas = d.graph.nodes.filter((n) => n.path.slice(0, n.path.lastIndexOf("/")) === dir)
        .map((n) => ({ title: n.title, path: n.path, date: n.path.split("/").pop().slice(0, 10), size_bytes: 1200 }));
      return { dir, total: todas.length, offset: ini, limit: lim, has_more: ini + lim < todas.length, notes: todas.slice(ini, ini + lim) };
    }
    case "/api/vault/note": {
      const n = d.graph.nodes.find((x) => x.path === q.get("path"));
      if (!n) throw new Error("not found");
      const saem = d.graph.edges.filter((e) => e.source === n.id).map((e) => d.graph.nodes.find((x) => x.id === e.target));
      const corpo = d.corpos[Ceu.hash(n.id) % d.corpos.length];
      return { path: n.path, content: `---\ntitle: "${n.title}"\ndate: ${n.path.split("/").pop().slice(0, 10)}\n---\n\n# ${n.title}\n\n${corpo}\n\n` +
        (saem.length ? "## Notas relacionadas\n\n" + saem.map((s) => `- [[${s.id}|${s.title}]]`).join("\n") + "\n" : "") };
    }
    case "/api/vault/backlinks": {
      const n = d.graph.nodes.find((x) => x.path === q.get("path"));
      const linha = (x) => ({ title: x.title, path: x.path, date: "", size_bytes: 0 });
      const por = (id) => d.graph.nodes.find((x) => x.id === id);
      const inbound = d.graph.edges.filter((e) => e.target === n.id).map((e) => linha(por(e.source)));
      const outbound = d.graph.edges.filter((e) => e.source === n.id).map((e) => ({ target: por(e.target).title, path: por(e.target).path, broken: false }));
      return { path: n.path, inbound, outbound, inbound_count: inbound.length, broken_count: 0 };
    }
    case "/api/vault/find":
    case "/api/vault/search": {
      const termo = (q.get("q") || "").toLowerCase();
      const results = d.graph.nodes.filter((n) => n.title.toLowerCase().includes(termo)).slice(0, 12)
        .map((n) => ({ title: n.title, path: n.path, similarity: 0.7 }));
      return { query: termo, count: results.length, results };
    }
    default: throw new Error("demo: " + u.pathname);
  }
}

function faixa(texto, erro = false) {
  const f = $("faixa");
  f.hidden = !texto;
  f.textContent = texto || "";
  f.classList.toggle("erro", erro);
}

// ---------------------------------------------------------------- vistas

let vistaAtual = "ceu", ceu = null, painelCarregado = false;

function abrirVista(nome) {
  if (!["ceu", "codigo", "painel"].includes(nome)) nome = "ceu";
  vistaAtual = nome;
  for (const b of document.querySelectorAll(".instrumento")) b.setAttribute("aria-pressed", String(b.dataset.vista === nome));
  for (const v of ["ceu", "codigo", "painel"]) $("vista-" + v).hidden = v !== nome;
  guardar("vista", nome);
  if (nome === "ceu" && ceu) { ceu.ajustarTamanho(); ceu.sujo = true; }
  if (nome === "painel") carregarPainel();
  if (nome === "codigo") carregarCodigo();
}

// ---------------------------------------------------------------- HUD

function luz(id, estado) {
  const i = $(id).querySelector(".luz");
  if (i) i.className = "luz" + (estado === true ? " viva" : estado === false ? " morta" : "");
}
function valor(id, texto) { $(id).querySelector("b").textContent = texto; }

let ultimoEstado = null;
async function atualizarHud() {
  try {
    const [s, c] = await Promise.all([api("/api/status"), api("/api/clients")]);
    ultimoEstado = s;
    $("versao").textContent = s.version ? "v" + s.version : "";
    luz("hud-daemon", true); valor("hud-daemon", t("vivo"));
    valor("hud-indice", numero(s.indexed_notes));
    valor("hud-clientes", numero((c.clients || []).length));
    luz("hud-modelo", s.llama_state === "online" ? true : null);
    valor("hud-modelo", s.llama_state === "online" ? t("ligado") : s.engine_mode === "agent" ? `${t("desligado")} (agent)` : t("desligado"));
    $("rodape-estado").textContent = `${s.engine_mode || ""} · ${new Date().toLocaleTimeString(idioma === "pt" ? "pt-BR" : "en-US")}`;
    return { s, c };
  } catch (e) {
    luz("hud-daemon", false); valor("hud-daemon", t("fora"));
    $("rodape-estado").textContent = String(e.message || e);
    return null;
  }
}

// ---------------------------------------------------------------- arquivo

let erroDasPastas = "";
let pastas = [], pastaAberta = null, proximaPagina = 0;

async function carregarArquivo() {
  try {
    pastas = (await api("/api/vault/tree")).directories || [];
    erroDasPastas = "";
  } catch (e) { pastas = []; erroDasPastas = String(e.message || e); }
  desenharPastas();
}

function desenharPastas() {
  const filtro = $("filtro-arquivo").value.trim().toLowerCase();
  const ul = $("pastas");
  ul.replaceChildren();
  const visiveis = pastas.filter((p) => !filtro || p.path.toLowerCase().includes(filtro));
  if (!visiveis.length) ul.append(el("li", { class: "vazio", text: erroDasPastas || t("nada") }));
  for (const p of visiveis) {
    ul.append(el("li", {}, el("button", {
      type: "button", class: `pasta nivel-${Math.min(3, p.depth || 0)}`, "aria-current": String(p.path === pastaAberta),
      onclick: () => abrirPasta(p.path),
    }, el("span", { class: "nome", text: p.name }), el("span", { class: "conta", text: numero(p.count) }))));
  }
}

async function abrirPasta(caminho, acrescentar = false) {
  if (!acrescentar) { pastaAberta = caminho; proximaPagina = 0; desenharPastas(); }
  const caixa = $("notas-da-pasta"), ul = $("lista-notas");
  caixa.hidden = false;
  $("titulo-da-pasta").textContent = caminho;
  if (!acrescentar) ul.replaceChildren();
  try {
    const r = await api(`/api/vault/notes?dir=${encodeURIComponent(caminho)}&offset=${proximaPagina}&limit=100`);
    if (pastaAberta !== caminho) return;  // outra pasta foi aberta durante o pedido
    for (const n of r.notes || []) {
      ul.append(el("li", {}, el("button", { type: "button", class: "item-nota", "data-caminho": n.path, onclick: () => abrirNota(n.path) },
        el("span", { class: "nome", text: n.title }))));
    }
    proximaPagina += (r.notes || []).length;
    $("mais-notas").hidden = !r.has_more;
    if (!ul.children.length) ul.append(el("li", { class: "vazio", text: t("nada") }));
  } catch (e) {
    if (pastaAberta !== caminho) return;
    const aviso = el("li", { class: "vazio", text: String(e.message || e) });
    if (acrescentar) ul.append(aviso); else ul.replaceChildren(aviso);
  }
}

// ---------------------------------------------------------------- lente (leitor de nota)

let notaAberta = null;

function separarCabecalho(texto) {
  const meta = {};
  if (texto.startsWith("---\n")) {
    const fim = texto.indexOf("\n---", 4);
    if (fim !== -1) {
      for (const linha of texto.slice(4, fim).split("\n")) {
        const m = /^([A-Za-z_][\w-]*):\s*(.*)$/.exec(linha);
        if (m && m[2]) meta[m[1]] = m[2].replace(/^["']|["']$/g, "");
      }
      texto = texto.slice(texto.indexOf("\n", fim + 1) + 1);
    }
  }
  return { meta, corpo: texto };
}

// Markdown para DOM, no por no: o texto da nota nunca e interpretado como HTML.
function emLinha(texto, destino) {
  const re = /(`[^`\n]+`)|\[\[([^\]\n|#]+)(?:#[^\]\n|]*)?(?:\|([^\]\n]+))?\]\]|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^*\n]+)\*\*|(?<![\w*])\*([^*\n]+)\*(?![\w*])/g;
  let pos = 0, m;
  while ((m = re.exec(texto))) {
    if (m.index > pos) destino.append(texto.slice(pos, m.index));
    if (m[1]) destino.append(el("code", { text: m[1].slice(1, -1) }));
    else if (m[2]) {
      const alvo = m[2].trim(), no = ceu && ceu.porId.get(alvo.toLowerCase());
      destino.append(el("button", { type: "button", class: "elo" + (no ? "" : " solto"), title: alvo, text: (m[3] || alvo).trim(),
        onclick: no ? () => abrirNota(no.caminho) : () => abrirPorNome(alvo) }));
    } else if (m[4]) destino.append(el("a", { href: m[5], target: "_blank", rel: "noopener noreferrer", text: m[4] }));
    else if (m[6]) destino.append(el("strong", { text: m[6] }));
    else if (m[7]) destino.append(el("em", { text: m[7] }));
    pos = re.lastIndex;
  }
  if (pos < texto.length) destino.append(texto.slice(pos));
  return destino;
}

function markdown(texto) {
  const raiz = document.createDocumentFragment();
  const linhas = texto.replace(/\r\n?/g, "\n").split("\n");
  let i = 0, paragrafo = [];
  const fecharParagrafo = () => { if (paragrafo.length) { raiz.append(emLinha(paragrafo.join(" "), el("p"))); paragrafo = []; } };
  while (i < linhas.length) {
    const linha = linhas[i];
    let m;
    if (/^```/.test(linha)) {
      fecharParagrafo();
      const codigo = [];
      for (i++; i < linhas.length && !/^```/.test(linhas[i]); i++) codigo.push(linhas[i]);
      i++;
      raiz.append(el("pre", {}, el("code", { text: codigo.join("\n") })));
    } else if ((m = /^(#{1,6})\s+(.*)$/.exec(linha))) {
      fecharParagrafo();
      raiz.append(emLinha(m[2], el("h" + Math.min(4, m[1].length))));
      i++;
    } else if (/^\s*([-*_])\1{2,}\s*$/.test(linha)) {
      fecharParagrafo(); raiz.append(el("hr")); i++;
    } else if (/^\s*>/.test(linha)) {
      fecharParagrafo();
      const cita = [];
      for (; i < linhas.length && /^\s*>/.test(linhas[i]); i++) cita.push(linhas[i].replace(/^\s*>\s?/, ""));
      raiz.append(el("blockquote", {}, emLinha(cita.join(" "), el("p"))));
    } else if (/^\s*(?:[-*+]|\d+[.)])\s+/.test(linha)) {
      fecharParagrafo();
      const ordenada = /^\s*\d+[.)]\s+/.test(linha);
      const lista = el(ordenada ? "ol" : "ul");
      for (; i < linhas.length && /^\s*(?:[-*+]|\d+[.)])\s+/.test(linhas[i]); i++) {
        lista.append(emLinha(linhas[i].replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ""), el("li")));
      }
      raiz.append(lista);
    } else if (!linha.trim()) {
      fecharParagrafo(); i++;
    } else { paragrafo.push(linha.trim()); i++; }
  }
  fecharParagrafo();
  return raiz;
}

async function abrirNota(caminho, { centrar = true } = {}) {
  if (!caminho) return;
  notaAberta = caminho;
  if (vistaAtual !== "ceu") abrirVista("ceu");
  const no = ceu && ceu.porCaminho(caminho);
  if (ceu) ceu.escolher(no, { centrar });
  for (const b of document.querySelectorAll(".item-nota")) b.setAttribute("aria-current", String(b.dataset.caminho === caminho));
  $("lente-vazia").hidden = true;
  $("nota").hidden = false;
  $("nota-caminho").textContent = caminho;
  $("nota-titulo").textContent = no ? no.titulo : caminho.split("/").pop().replace(/\.md$/, "");
  $("nota-meta").replaceChildren();
  $("nota-corpo").replaceChildren(el("p", { class: "vazio", text: "..." }));
  $("ligacoes-entrada").replaceChildren();
  $("ligacoes-saida").replaceChildren();
  try {
    const [nota, elos] = await Promise.all([
      api(`/api/vault/note?path=${encodeURIComponent(caminho)}`),
      api(`/api/vault/backlinks?path=${encodeURIComponent(caminho)}`).catch((e) => ({ erro: String(e.message || e) })),
    ]);
    if (notaAberta !== caminho) return;
    const { meta, corpo } = separarCabecalho(nota.content || "");
    if (meta.title) $("nota-titulo").textContent = meta.title;
    const dl = $("nota-meta");
    const linha = (k, v) => { if (v) dl.append(el("dt", { text: k }), el("dd", { text: v })); };
    linha(t("pasta"), caminho.slice(0, caminho.lastIndexOf("/")));
    linha(t("data"), meta.date);
    linha("tags", meta.tags);
    linha(t("tamanho"), numero((nota.content || "").length) + " car.");
    $("nota-corpo").replaceChildren(markdown(corpo.replace(/^\s*#\s+.*\n/, "")));
    const lista = (ul, itens, montar) => {
      ul.replaceChildren();
      if (!itens.length) ul.append(el("li", { class: "vazio", text: t("nenhum") }));
      for (const it of itens) ul.append(el("li", {}, montar(it)));
    };
    lista($("ligacoes-entrada"), elos.inbound || [], (n) =>
      el("button", { type: "button", class: "item-nota", onclick: () => abrirNota(n.path) }, el("span", { class: "nome", text: n.title })));
    lista($("ligacoes-saida"), elos.outbound || [], (o) => o.broken || !o.path
      ? el("span", { class: "vazio", text: `${o.target} (${t("quebrada")})` })
      : el("button", { type: "button", class: "item-nota", onclick: () => abrirNota(o.path) }, el("span", { class: "nome", text: o.target })));
    if (elos.erro) {
      for (const id of ["ligacoes-entrada", "ligacoes-saida"]) {
        $(id).replaceChildren(el("li", { class: "vazio", text: elos.erro }));
      }
    }
    document.querySelector(".lente").scrollTop = 0;
  } catch (e) {
    $("nota-corpo").replaceChildren(el("p", { class: "vazio", text: String(e.message || e) }));
  }
}

async function abrirPorNome(nome) {
  try {
    const r = await api(`/api/vault/find?q=${encodeURIComponent(nome)}&limit=1`);
    if (r.results && r.results[0]) abrirNota(r.results[0].path);
  } catch { /* nota que nao existe: o elo ja aparece tracejado */ }
}

// ---------------------------------------------------------------- ceu: legenda e linha do tempo

let grafoInfo = null, tocando = null;

function legendaDoCeu() {
  if (!ceu || !grafoInfo) return;
  const caixa = $("ceu-legenda");
  const partes = [el("b", { text: numero(ceu.contarVisiveis()) }), ` ${t("notas")} · `,
    el("b", { text: numero(ceu.arestas.length) }), ` ${t("ligacoes")}`];
  caixa.replaceChildren(...partes);
  if (grafoInfo.truncated) caixa.append(el("br"), t("mostrando", { a: numero(grafoInfo.nodes.length), b: numero(grafoInfo.total_nodes) }));
  if (grafoInfo.generated_excluded) caixa.append(el("br"), t("geradas_fora", { n: numero(grafoInfo.generated_excluded) }));
}

function aplicarTempo() {
  if (!ceu) return;
  const v = Number($("tempo").value), datas = ceu.datas || [];
  const saida = $("tempo-data");
  if (!datas.length) { saida.textContent = t("sem_data"); return; }
  const ultimo = v >= 100;
  const data = ultimo ? datas[datas.length - 1] : datas[Math.min(datas.length - 1, Math.floor(v / 100 * datas.length))];
  ceu.corte = ultimo ? null : data;
  ceu.sujo = true;
  saida.replaceChildren(`${t("ate")} `, el("b", { text: data }), ` · ${numero(ceu.contarVisiveis())} ${t("de")} ${numero(ceu.nos.length)}`);
  legendaDoCeu();
}

function tocarTempo() {
  const botao = $("tempo-tocar");
  if (tocando) { clearInterval(tocando); tocando = null; botao.setAttribute("aria-pressed", "false"); botao.textContent = t("tocar"); return; }
  const campo = $("tempo");
  if (Number(campo.value) >= 100) campo.value = 0;
  botao.setAttribute("aria-pressed", "true"); botao.textContent = t("parar");
  tocando = setInterval(() => {
    campo.value = Math.min(100, Number(campo.value) + 1);
    aplicarTempo();
    if (Number(campo.value) >= 100) tocarTempo();
  }, 110);
}

async function carregarCeu() {
  ceu = new Ceu($("tela-ceu"), {
    aoEscolher: (no) => abrirNota(no.caminho, { centrar: false }),
    aoPassar: (no, pos) => {
      const r = $("ceu-rotulo");
      r.hidden = !no;
      if (no) { r.textContent = no.titulo; r.style.left = pos[0] + "px"; r.style.top = pos[1] + "px"; }
    },
  });
  try {
    grafoInfo = await api("/api/vault/graph");
    ceu.carregar(grafoInfo);
    aplicarTempo();
  } catch (e) {
    $("ceu-legenda").textContent = String(e.message || e);
  }
}

function arteDaLapide() {
  // A lapide com a estrela, em ASCII: so caracteres ASCII, como manda a identidade.
  const linhas = [
    "            .-''''''''-.            ",
    "         .-'            '-.         ",
    "       .'                  '.       ",
    "      /          |           \\      ",
    "     |           |            |     ",
    "     |      -----*-----       |     ",
    "     |           |            |     ",
    "     |           |            |     ",
    "     |                        |     ",
    "     |                        |     ",
    "   __|________________________|__   ",
    "  |______________________________|  ",
    " |________________________________| ",
  ];
  const pre = $("arte-lapide");
  pre.replaceChildren();
  for (const linha of linhas) {
    const partes = linha.split(/([*|-]{1,}(?=[^_]*$))/);
    for (const p of partes) pre.append(/^[-*]+$/.test(p) && linha.includes("*") ? el("span", { class: "aceso", text: p }) : p);
    pre.append("\n");
  }
}

// ---------------------------------------------------------------- codigo por repositorio

let codigo = null, origemEscolhida = null;
const corDe = (id) => id === "autoral" ? "cor-autoral" : "cor-origem-" + Math.max(0, Math.min(4, (codigo.origens.findIndex((o) => o.id === id))));

async function carregarCodigo() {
  if (codigo) return;
  try {
    codigo = await (await fetch("dados/codigo.json")).json();
  } catch (e) {
    $("codigo-resumo").textContent = String(e.message || e);
    return;
  }
  codigo.origens.sort((a, b) => b.linhas - a.linhas);
  desenharCodigo();
}

function desenharCodigo() {
  const c = codigo, tt = c.totais;
  const resumo = $("codigo-resumo");
  resumo.replaceChildren();
  const frase = t("resumo_codigo", { l: "§l", m: "§m", a: "§a", f: "§f", t: "§t", ta: "§x" });
  const vals = { "§l": tt.linhas, "§m": tt.modulos, "§a": tt.arquivos, "§f": tt.ferramentas, "§t": tt.testes.funcoes, "§x": tt.testes.arquivos };
  for (const parte of frase.split(/(§[a-z])/)) resumo.append(vals[parte] != null ? el("b", { text: numero(vals[parte]) }) : parte);

  const todas = [{ id: "autoral", nome: t("autoral"), linhas: tt.linhas_autorais, licencas: [], modo: [], modulos: [], upstream: "", paridade: "" }, ...c.origens];
  const barra = $("barra-origens");
  barra.replaceChildren();
  barra.setAttribute("aria-label", todas.map((o) => `${o.nome} ${Math.round(o.linhas / tt.linhas * 100)}%`).join(", "));
  for (const o of todas) {
    const s = el("span", { class: corDe(o.id), title: `${o.nome}: ${numero(o.linhas)} ${t("linhas")}` });
    s.style.width = (o.linhas / tt.linhas * 100) + "%";
    barra.append(s);
  }

  const campo = $("lapides");
  campo.replaceChildren();
  for (const o of todas) {
    const pct = Math.round(o.linhas / tt.linhas * 100);
    const ns = "http://www.w3.org/2000/svg";
    const pedra = document.createElementNS(ns, "svg");
    pedra.setAttribute("class", "pedra"); pedra.setAttribute("viewBox", "-3 -3 106 94.2"); pedra.setAttribute("aria-hidden", "true");
    for (const classe of ["pedra-contorno", "pedra-corpo"]) {
      const u = document.createElementNS(ns, "use");
      u.setAttribute("href", "#lapide"); u.setAttribute("class", classe);
      u.setAttribute("width", "100"); u.setAttribute("height", "88.2");
      pedra.append(u);
    }
    const estrela = document.createElementNS(ns, "svg");
    estrela.setAttribute("viewBox", "0 0 32 32");
    const ue = document.createElementNS(ns, "use"); ue.setAttribute("href", "#estrela");
    estrela.append(ue);
    const botao = el("button", { type: "button", class: "lapide", "aria-pressed": String(origemEscolhida === o.id), onclick: () => escolherOrigem(o.id) },
      pedra,
      el("span", { class: "gravado" }, estrela, el("strong", { text: o.nome }), el("span", { text: o.licencas.join(" + ") || "delegation-core" })),
      el("span", { class: "base" }, el("b", { text: numero(o.linhas) }), ` ${t("linhas")} · ${pct}%`));
    campo.append(botao);
    if (origemEscolhida === o.id) {
      const dl = el("dl");
      const linha = (k, v) => { if (v) dl.append(el("dt", { text: k }), el("dd", {}, v)); };
      linha(t("licenca"), o.licencas.join(" + "));
      linha(t("como_veio"), o.modo.map((m) => t(m)).join(", "));
      linha(t("onde_esta"), (o.caminhos || []).join("  "));
      linha(t("paridade"), o.paridade);
      if (o.upstream) linha(t("origem"), el("a", { href: o.upstream, target: "_blank", rel: "noopener noreferrer", text: o.upstream.replace("https://", "") }));
      if (o.id === "autoral") linha(t("onde_esta"), "src/delegation_core/");
      campo.append(el("div", { class: "epitafio" }, el("h4", { text: o.nome }), dl));
    }
  }

  const maior = Math.max(...c.modulos.map((m) => m.linhas));
  const ol = $("modulos");
  ol.replaceChildren();
  for (const m of c.modulos) {
    const trilho = el("span", { class: "trilho" });
    for (const [dono, n] of Object.entries(m.por_origem)) {
      if (!n) continue;
      const s = el("span", { class: corDe(dono), title: `${dono}: ${numero(n)}` });
      s.style.width = Math.max(0.6, n / maior * 100) + "%";
      trilho.append(s);
    }
    const fora = origemEscolhida && !(origemEscolhida in m.por_origem);
    ol.append(el("li", { class: "modulo" + (fora ? " fora" : "") }, el("span", { class: "nome", text: m.nome, title: `${m.arquivos} arq.` }), trilho,
      el("span", { class: "num", text: numero(m.linhas) })));
  }
  desenharFerramentas();

  const estante = $("estante");
  estante.replaceChildren();
  for (const cat of c.biblioteca || []) {
    const aqui = cat.repos.filter((r) => r.aqui).length;
    const lombadas = el("div", { class: "lombadas" });
    for (const r of cat.repos) lombadas.append(el("span", { class: "lombada" + (r.aqui ? " aqui" : ""), text: r.nome }));
    estante.append(el("div", { class: "prateleira" },
      el("h4", {}, cat.categoria, el("span", { text: aqui ? `${aqui}/${cat.repos.length}` : String(cat.repos.length) })),
      el("p", { text: cat.descricao }), lombadas));
  }
}

function escolherOrigem(id) {
  origemEscolhida = origemEscolhida === id ? null : id;
  desenharCodigo();
}

function desenharFerramentas() {
  const filtro = $("filtro-ferramentas").value.trim().toLowerCase();
  const ul = $("ferramentas");
  ul.replaceChildren();
  // A lista nao acompanha a origem escolhida: as ferramentas sao declaradas no servidor, e nao na pasta do
  // codigo que elas chamam, entao filtrar por origem mostraria zero para tudo que nao e autoral.
  const visiveis = codigo.ferramentas.filter((f) => !filtro || (f.nome + " " + f.resumo).toLowerCase().includes(filtro));
  $("ferramentas-contagem").textContent = `${visiveis.length}/${codigo.ferramentas.length}`;
  const legenda = el("li", { class: "legenda-classes" });
  for (const classe of ["leitura", "escrita", "destrutiva"]) {
    legenda.append(el("span", { class: classe }, el("i"), `${t(classe)} ${codigo.totais.ferramentas_por_classe[classe]}`));
  }
  ul.append(legenda);
  for (const f of visiveis) {
    ul.append(el("li", { class: "ferramenta " + f.classe }, el("span", { class: "marca-classe", title: t(f.classe) }),
      el("span", {}, el("code", { text: f.nome }), el("span", { class: "onde", text: f.arquivo })),
      f.resumo ? el("p", { text: f.resumo }) : null));
  }
}

// ---------------------------------------------------------------- painel de estado

function haQuanto(segundos) {
  if (segundos == null) return "";
  if (segundos < 60) return t("agora");
  const txt = segundos < 3600 ? `${Math.round(segundos / 60)} min` : segundos < 86400 ? `${Math.round(segundos / 3600)} h` : `${Math.round(segundos / 86400)} d`;
  return idioma === "pt" ? `${t("ha")} ${txt}` : `${txt} ago`;
}

async function carregarPainel() {
  painelCarregado = true;
  const base = await atualizarHud();
  const s = base ? base.s : null;
  const dl = $("leitura-servidor");
  dl.replaceChildren();
  const linha = (k, v, vivo) => dl.append(el("dt", { text: k }), el("dd", { class: vivo ? "vivo" : "", text: v ?? "" }));
  if (s) {
    linha(t("hud_daemon"), t("vivo"), true);
    linha(t("versao"), s.version);
    linha(t("modo"), s.engine_mode);
    linha(t("hud_modelo"), s.llama_state);
    linha(t("hud_indice"), numero(s.indexed_notes));
    linha(t("sintese"), s.synthesis_enabled ? t("ligado") : t("desligado"));
    linha(t("orcamento"), s.budget_mode);
  } else linha(t("hud_daemon"), t("fora"));

  const ulc = $("lista-clientes");
  ulc.replaceChildren();
  const clientes = base ? base.c.clients || [] : [];
  if (!clientes.length) ulc.append(el("li", { class: "vazio", text: t("sem_clientes") }));
  for (const c of clientes) {
    ulc.append(el("li", {}, el("span", { class: "rotulo", text: c.client_name || "?" }),
      el("span", { text: `${numero(c.tool_calls)} ${t("chamadas")}` }), el("span", { class: "quando", text: haQuanto(c.seconds_since_active) })));
  }

  const [procs, vigia] = await Promise.all([
    api("/api/processes?status=active").catch((e) => ({ erro: String(e.message || e) })),
    api("/api/vigia").catch((e) => ({ erro: String(e.message || e) })),
  ]);
  const ulp = $("lista-processos");
  ulp.replaceChildren();
  if (!(procs.processes || []).length) ulp.append(el("li", { class: "vazio", text: procs.erro || t("sem_processos") }));
  for (const p of procs.processes || []) {
    const passos = p.steps || [], feitos = passos.filter((x) => x.done).length;
    const celulas = el("span", { class: "celulas" }, el("b", { text: "#".repeat(feitos) }), ".".repeat(Math.max(0, passos.length - feitos)));
    ulp.append(el("li", {}, el("div", { class: "nome", text: p.name }),
      el("div", { class: "passos" }, celulas, `${feitos}/${passos.length} ${t("passos")}`)));
  }

  const ula = $("lista-atencao");
  ula.replaceChildren();
  const itens = [...((vigia.alertas || {}).abertos || []).map((a) => ({ rotulo: a.severidade || "!", texto: a.mensagem })),
    ...((vigia.atencao || {}).itens || []).map((i) => ({ rotulo: i.tipo || "", texto: i.texto }))];
  if (!itens.length) ula.append(el("li", { class: "vazio", text: vigia.erro || t("tudo_calmo") }));
  for (const i of itens.slice(0, 12)) ula.append(el("li", {}, el("span", { class: "rotulo", text: i.rotulo }), el("span", { text: i.texto })));

  const porPasta = new Map();
  for (const p of pastas) {
    const raiz = p.path.split("/")[0];
    porPasta.set(raiz, (porPasta.get(raiz) || 0) + (p.count || 0));
  }
  const ulb = $("barras-vault");
  ulb.replaceChildren();
  const maior = Math.max(1, ...porPasta.values());
  // Barra proporcional enquanto a maior pasta nao passa de 30 vezes a menor. Acima disso (um vault com dezenas
  // de milhares de artigos gerados e algumas centenas de notas) a proporcional deixaria as pequenas invisiveis:
  // ai a escala e logaritmica, e a tela diz isso.
  const logaritmica = maior / Math.max(1, Math.min(...porPasta.values())) > 30;
  for (const [nome, n] of [...porPasta.entries()].sort((a, b) => b[1] - a[1])) {
    const cheio = el("span");
    cheio.style.width = Math.max(0.5, (logaritmica ? Math.log10(n + 1) / Math.log10(maior + 1) : n / maior) * 100) + "%";
    ulb.append(el("li", {}, el("span", { text: nome }), el("span", { class: "trilho" }, cheio), el("span", { class: "num", text: numero(n) })));
  }
  if (!porPasta.size) ulb.append(el("li", { class: "vazio", text: t("nada") }));
  else if (logaritmica) ulb.append(el("li", { class: "vazio", text: t("escala_log") }));
}

// ---------------------------------------------------------------- paleta

let paletaItens = [], paletaIndice = 0, paletaPedido = 0;

function comandos() {
  return [
    { tipo: t("comando"), titulo: t("cmd_ceu"), acao: () => abrirVista("ceu") },
    { tipo: t("comando"), titulo: t("cmd_codigo"), acao: () => abrirVista("codigo") },
    { tipo: t("comando"), titulo: t("cmd_painel"), acao: () => abrirVista("painel") },
    { tipo: t("comando"), titulo: t("cmd_tema"), acao: trocarTema },
    { tipo: t("comando"), titulo: t("cmd_idioma"), acao: trocarIdioma },
  ];
}

function desenharPaleta() {
  const ul = $("paleta-lista");
  ul.replaceChildren();
  paletaItens.forEach((it, i) => {
    ul.append(el("li", { role: "option", "aria-selected": String(i === paletaIndice), onclick: () => executarPaleta(i) },
      el("span", { class: "tipo", text: it.tipo }), el("span", { text: it.titulo }), it.onde ? el("span", { class: "onde", text: it.onde }) : null));
  });
  const sel = ul.querySelector('[aria-selected="true"]');
  if (sel) sel.scrollIntoView({ block: "nearest" });
}

async function consultarPaleta() {
  const bruto = $("paleta-campo").value.trim();
  const pedido = ++paletaPedido;
  const cmds = comandos().filter((c) => !bruto || c.titulo.toLowerCase().includes(bruto.toLowerCase()));
  if (!bruto) { paletaItens = cmds; paletaIndice = 0; desenharPaleta(); return; }
  let notas = [];
  try {
    if (bruto.startsWith("?")) {
      const r = await api(`/api/vault/search?q=${encodeURIComponent(bruto.slice(1).trim())}&limit=8`);
      notas = (r.results || []).filter((x) => x.path).map((x) => ({ tipo: t("achado"), titulo: x.title || x.path, onde: x.similarity ? x.similarity.toFixed(2) : "", acao: () => abrirNota(x.path) }));
    } else {
      const r = await api(`/api/vault/find?q=${encodeURIComponent(bruto)}&limit=12`);
      notas = (r.results || []).map((x) => ({ tipo: t("nota"), titulo: x.title, onde: x.path.slice(0, x.path.lastIndexOf("/")), acao: () => abrirNota(x.path) }));
    }
  } catch { /* sem daemon: ficam so os comandos */ }
  if (pedido !== paletaPedido) return;
  paletaItens = [...notas, ...(bruto.startsWith("?") ? [] : cmds)];
  paletaIndice = 0;
  desenharPaleta();
}

function executarPaleta(i) {
  const it = paletaItens[i];
  $("paleta").close();
  if (it) it.acao();
}

function abrirPaleta() {
  const d = $("paleta");
  if (d.open) return;
  $("paleta-campo").value = "";
  d.showModal();
  consultarPaleta();
}

// ---------------------------------------------------------------- tema, idioma e teclas

function aplicarTema(tema) {
  if (tema === "claro") document.documentElement.dataset.tema = "claro";
  else delete document.documentElement.dataset.tema;
  if (ceu) ceu.lerCores();
}
function trocarTema() {
  const novo = document.documentElement.dataset.tema === "claro" ? "escuro" : "claro";
  aplicarTema(novo); guardar("tema", novo);
}
function trocarIdioma() {
  idioma = idioma === "pt" ? "en" : "pt";
  guardar("idioma", idioma);
  aplicarIdioma();
  if (demo) faixa(t("demo")); else if (semDaemon) faixa(t("sem_daemon"), true);
  desenharPastas(); legendaDoCeu(); aplicarTempo();
  if (codigo) desenharCodigo();
  if (painelCarregado) carregarPainel();
  atualizarHud();
}

function ligarTeclas() {
  for (const b of document.querySelectorAll(".instrumento")) b.addEventListener("click", () => abrirVista(b.dataset.vista));
  $("abrir-paleta").addEventListener("click", abrirPaleta);
  $("trocar-tema").addEventListener("click", trocarTema);
  $("trocar-idioma").addEventListener("click", trocarIdioma);
  $("filtro-arquivo").addEventListener("input", desenharPastas);
  $("filtro-ferramentas").addEventListener("input", desenharFerramentas);
  $("mais-notas").addEventListener("click", () => abrirPasta(pastaAberta, true));
  $("ceu-enquadrar").addEventListener("click", () => { if (ceu) { ceu.mexeu = false; ceu.enquadrar(false); } });
  $("ceu-aproximar").addEventListener("click", () => { if (ceu) { ceu.mexeu = true; ceu.aproximar(1.35); } });
  $("ceu-afastar").addEventListener("click", () => { if (ceu) { ceu.mexeu = true; ceu.aproximar(1 / 1.35); } });
  $("tempo").addEventListener("input", aplicarTempo);
  $("tempo-tocar").addEventListener("click", tocarTempo);
  let espera = null;
  $("paleta-campo").addEventListener("input", () => { clearTimeout(espera); espera = setTimeout(consultarPaleta, 140); });
  $("paleta-campo").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { paletaIndice = Math.min(paletaItens.length - 1, paletaIndice + 1); desenharPaleta(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { paletaIndice = Math.max(0, paletaIndice - 1); desenharPaleta(); e.preventDefault(); }
    else if (e.key === "Enter") { executarPaleta(paletaIndice); e.preventDefault(); }
  });
  $("paleta").addEventListener("click", (e) => { if (e.target === $("paleta")) $("paleta").close(); });
  window.addEventListener("resize", () => ceu && ceu.ajustarTamanho());
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); abrirPaleta(); return; }
    // So campo de texto engole a tecla. O controle da linha do tempo tambem e um <input>, e com o foco nele
    // as teclas 1, 2 e 3 paravam de trocar de vista (visto no teste ao vivo de 28/11/2026).
    if (e.target.matches("input:not([type=range]), textarea") || $("paleta").open || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "1") abrirVista("ceu");
    else if (e.key === "2") abrirVista("codigo");
    else if (e.key === "3") abrirVista("painel");
    else if (e.key === "/") { e.preventDefault(); (vistaAtual === "codigo" ? $("filtro-ferramentas") : vistaAtual === "ceu" ? $("filtro-arquivo") : $("abrir-paleta")).focus(); }
  });
}

// ---------------------------------------------------------------- partida

async function partida() {
  aplicarTema(lembrar("tema") || "escuro");
  aplicarIdioma();
  arteDaLapide();
  ligarTeclas();

  let temApi = false;
  try { temApi = await descobrirApi(); } catch { temApi = false; }
  if (temApi) {
    try { await api("/api/status"); }
    catch { temApi = false; }
  }
  if (!temApi) {
    // Sem daemon: os dados de demonstracao so entram quando alguem pede (?demo). Fora disso, a tela diz que o
    // daemon nao respondeu e nao inventa um vault.
    if (new URLSearchParams(location.search).has("demo")) {
      try { demo = await (await fetch("dados/demo.json")).json(); faixa(t("demo")); }
      catch { semDaemon = true; faixa(t("sem_daemon"), true); }
    } else { semDaemon = true; faixa(t("sem_daemon"), true); }
  }

  await Promise.all([atualizarHud(), carregarArquivo(), carregarCeu()]);
  // `?vista=codigo` e `?nota=Pasta/arquivo.md` abrem direto no lugar pedido (um link para mandar a alguem).
  const pedido = new URLSearchParams(location.search);
  abrirVista(semDaemon ? "codigo" : (pedido.get("vista") || lembrar("vista") || "ceu"));
  if (pedido.get("nota") && !semDaemon) abrirNota(pedido.get("nota"));
  setInterval(() => { if (!document.hidden) atualizarHud(); }, 10000);
  setInterval(() => { if (!document.hidden && vistaAtual === "painel") carregarPainel(); }, 30000);
}

partida();
