"""
dashboard_api.py — local JSON HTTP API for the Tauri dashboard.

Since v0.11 these routes are served from inside the daemon, on the daemon's own
warm objects — see serve_in_process(). Stdlib http.server only, no new
dependency; it reuses Config/VaultManager/graphbridge/client_tracking/
ProcessTracker directly, and none of this goes through the MCP protocol.

It started as a separate process the Tauri app spawned as a sidecar, which stdio
forced: mcp.run() serves one transport at a time, so the MCP server could not
also serve HTTP for a UI. That separation bought its independence with a second
VaultManager — a second resident BGE-m3 (2314 MiB, measured) plus a second
ChromaDB opener on the index the server already held. The sidecar entry point
below (run()) still works and is still what a Tauri install without the service
falls back to; the daemon is simply the path that does not pay twice.

Every request except the CORS preflight must carry the daemon's bearer token
(`Authorization: Bearer <server_token>`), the same secret that guards the MCP
port. The Tauri app reads it from config.json and hands it to its webview.
run() binds loopback by default; serve_in_process() binds the daemon's
server_host, which is why the token is required and not left to the bind.

Endpoints:
  GET  /api/status                  vault/binary/model/llama.cpp health
  GET  /api/clients                 currently-connected MCP client surfaces
  GET  /api/vault/tree               directory shape (path, depth, note count)
  GET  /api/vault/notes?dir=&offset= notes inside one directory, paginated
  GET  /api/vault/find?q=            literal title/path lookup (no embeddings)
  GET  /api/vault/backlinks?path=    inbound + outbound wikilinks for one note
  GET  /api/vault/note?path=...      one note's raw content, and its hash
  GET  /api/vault/search?q=...       search by meaning and by words, no reranker
  GET  /api/vault/graph              {nodes, edges} from [[wikilinks]] across the vault
  GET  /api/graphs                   previously built code graphs (graphbridge registry)
  GET  /api/processes?status=&query= tracked processes (ProcessTracker.list_processes)
  GET  /api/processes/get?id=...     full detail of one process
  POST /api/vault/note/create        {folder, title, content} -> new dated note
  POST /api/vault/note/save          {path, content, expected_hash?} -> overwrite + reindex;
                                     409 with current_hash if the note changed since that hash
  POST /api/vault/note/rename        {path, new_title} -> rename + repoint links
  POST /api/processes/create         {name, description, steps: [str]}
  POST /api/processes/update         {process_id, note, step_done, status}

Process endpoints read/write the SAME ~/.delegation_core/processes.json the MCP
tools (process_create/list/update/get) and CLI (`delegation-core process ...`)
already use — ProcessTracker's own write-then-rename is what keeps that safe
across processes, same as it always has been; nothing new added here for it.

New in v0.8.0 (GET endpoints only). v0.8.1 added the process write endpoints
(POST /api/processes/create, /update) for the dashboard's Task Tracker panel,
plus two fixes found during that pass's code review rather than from running
anything:
  - CORS was `Access-Control-Allow-Origin: *` unconditionally — this server
    has no auth, so that let ANY website open in the user's regular browser
    read/write vault and process data via a guessed local port, not just the
    Tauri webview. Now allowlists only http(s)://127.0.0.1|localhost:<port>
    and the tauri://localhost / http://tauri.localhost schemes — confirmed by
    directly inspecting the real Origin header the Tauri dev webview sends
    (http://127.0.0.1:1430 on this build) rather than guessing.
  - /api/vault/note's path-containment check was a plain string prefix
    (str(target).startswith(str(vault_root))) — bypassable via a sibling
    directory whose name happens to start with the vault root's own name.
    Fixed with Path.relative_to(); the identical bug existed in server.py's
    relink_folder tool too (fixed there in the same pass).

The sidecar path is also runnable standalone (without Tauri) via:
  delegation-core dashboard-api [--port N]

When spawned by the Tauri app, --parent-pid <tauri pid> is passed and a watchdog
thread exits this process when that PID dies — without it, a hard kill of the
Tauri app (SIGKILL, crash) orphans this sidecar forever, and each orphan holds
the BGE model's ~600MB of GPU memory. No flag (manual/CLI launches) = no watchdog.
"""

from __future__ import annotations

import atexit
from dataclasses import asdict
import hmac
import json
import logging
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .servidor_http import ServidorHTTP
from . import notewriter as _notewriter

logger = logging.getLogger("dashboard_api")

#: Valores que a rota de config aceita para `llama_device` (iguais a engine.LLAMA_DEVICES,
#: repetidos aqui para a API nao importar o engine).
DISPOSITIVOS_DO_MODELO = ("auto", "gpu", "cpu")

_cfg = None     # set once in run() or serve_in_process() — Config
_vault = None   # set once in run() — VaultManager, shared across every request.
                # A fresh VaultManager per request (the original version of this
                # file did this) reloads the BGE model and re-opens ChromaDB on
                # every single API call — slow, and observed directly to fail
                # ("Vault not initialized") under repeated init. One shared
                # instance, initialized once at startup, matches server.py's
                # own _vault global pattern.
_token = ""     # bearer token every request must present; empty rejects everything.
_tracker = None  # set once in run() — ProcessTracker, same shared-instance reasoning
_engine = None   # lazy DelegationEngine, only for llama.cpp start/stop — see _get_engine()
_engine_lock = threading.Lock()
#: O que `_Handler._chamar_tracker` devolve quando o rastreador recusou e o erro ja foi respondido.
#: Um objeto proprio porque None ja quer dizer "processo nao encontrado".
_RECUSADO = object()


def _get_engine():
    """Lazily build the DelegationEngine used to start llama.cpp.

    Only used for _start_locked() here (start-if-not-healthy, with the binary/
    model checks and log rotation already implemented there) — stopping goes
    through _find_llama_process() below instead, since DelegationEngine's own
    _shutdown() only kills a process *it* spawned, and llama.cpp on a real
    setup is just as likely to have been started by the MCP server's own
    engine, an autostart service, or by hand (as it was during development of
    this feature) — the dashboard's stop button needs to work regardless.

    DelegationEngine.__init__ registers its own atexit shutdown hook, which
    would kill llama.cpp when *this sidecar process* exits — wrong here, since
    the whole point of a manual start/stop button is that llama.cpp's lifetime
    is under the user's control, not tied to whether the dashboard window
    happens to be open. Unregistered immediately after construction.
    """
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                from .engine import DelegationEngine
                _engine = DelegationEngine(_cfg)
                atexit.unregister(_engine._shutdown)
    return _engine


def _find_llama_process():
    """Find the running llama-server process by binary + configured port,
    regardless of what started it. Returns a psutil.Process or None."""
    import psutil

    binary_name = Path(_cfg.llama_binary).name
    if not binary_name:
        # Path("").name is "", which is in every argv[0]: with no binary configured (agent mode
        # without one, or an unreadable config.json falling back to defaults) any process with the
        # port in its argv matched, and the stop button terminates what this returns. Measured on
        # 2026-12-13: an unrelated `python -c ... <port>` came back.
        return None
    port_str = str(_cfg.llama_port)
    for proc in psutil.process_iter(["cmdline"]):
        try:
            cmdline = proc.info["cmdline"] or []
            if not cmdline or binary_name not in cmdline[0]:
                continue
            if port_str in cmdline:
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return None


_VAULT_GRAPH_MAX_NODES = 1500


def _titulo_da_nota(content: str, stem: str) -> str:
    """Read `title:` from YAML frontmatter when present, falling back to the file stem."""
    from .vault import yaml_unquote_scalar

    if content.startswith("---\n"):
        close = content.find("\n---\n", 4)
        if close != -1:
            for line in content[4:close].splitlines():
                if line.startswith("title:"):
                    return yaml_unquote_scalar(line.split(":", 1)[1])
    return stem


def _build_vault_graph(cfg, include_generated: bool = False,
                       max_nodes: int = _VAULT_GRAPH_MAX_NODES) -> dict:
    """Parse every vault note for [[wikilinks]] and return {nodes, edges}.

    Dependency-free on purpose (no networkx) — the vault graph view shouldn't
    require the [graph] extra, which is for the separate *code* graph pipeline.
    Reuses linker.py's own wikilink regex (existing_targets) rather than
    re-deriving the [[stem|Display]]/[[stem#section]] parsing rules.

    This is the *knowledge* graph. Code graphs are a separate thing with their
    own artifacts (graph.json/graph.html/callflow.html under
    ``~/.delegation_core/graphs/<name>/``), their own API (``/api/graphs``) and
    their own pane behind the dashboard's Vault/Code toggle — so their wiki
    articles are excluded here by default rather than mixed in. They were mixed
    in only because graph_build files them into a vault folder to make them
    searchable: on this vault that meant 3661 generated articles against 216
    hand-written notes, i.e. the "vault" view was 94% one codebase.

    Membership uses ``VaultManager.classify_path`` — the same rule that already
    backs ``search_vault(scope=...)`` — rather than a second, parallel
    definition of what counts as generated.

    ``max_nodes`` additionally caps what reaches the canvas, keeping the newest
    notes; the renderer is force-directed and every node costs per frame.
    ``total_nodes``/``truncated``/``generated_excluded`` are reported so a
    bounded answer is never mistaken for a complete one.
    """
    from .linker import existing_targets
    from .nome_de_nota import forma
    from .notes import ler_nota
    from .vault import VaultManager

    vault = cfg.vault
    notes: dict[str, dict] = {}   # lowercase stem -> {id, title, folder, path, mtime}
    contents: dict[str, str] = {}  # lowercase stem -> raw content (for link extraction)
    path_to_key: dict[str, str] = {}  # lowercase relative path (with/without .md) -> stem key
    generated_skipped = 0
    vistos: set[str] = set()

    for folder in cfg.vault_folders:
        folder_path = vault / folder
        if not folder_path.exists():
            continue
        for f in folder_path.rglob("*.md"):
            rel = f.relative_to(vault).as_posix()
            if rel in vistos:  # pasta do config dentro de outra
                continue
            vistos.add(rel)
            if not include_generated and VaultManager.classify_path(rel)[0] == "generated":
                generated_skipped += 1
                continue
            try:
                content = ler_nota(f)
            except OSError:
                continue
            title = _titulo_da_nota(content, f.stem)
            key = forma(f.stem)
            if key in notes:  # dois README.md em pastas diferentes sao duas notas
                key = forma(rel)
            notes[key] = {"id": key, "title": title, "folder": folder, "path": rel,
                          "mtime": f.stat().st_mtime}
            contents[key] = content
            rel_low = forma(rel)
            path_to_key[rel_low] = key
            if rel_low.endswith(".md"):
                path_to_key[rel_low[:-3]] = key

    def _resolve_target(raw_target: str) -> str | None:
        raw = forma(raw_target.strip())
        if raw.endswith(".md"):
            raw = raw[:-3]
        if raw in notes:
            return raw
        if raw in path_to_key:
            return path_to_key[raw]
        tail = raw.rsplit("/", 1)[-1]
        if tail in notes:
            return tail
        return None

    all_edges: list[tuple[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    degree: dict[str, int] = {}
    for key, content in contents.items():
        for target in existing_targets(content):
            target_key = _resolve_target(target)
            if not target_key or target_key == key:
                continue  # skip self-links and dangling links
            edge = (key, target_key)
            if edge in seen_edges:
                continue
            seen_edges.add(edge)
            all_edges.append(edge)
            degree[key] = degree.get(key, 0) + 1
            degree[target_key] = degree.get(target_key, 0) + 1

    total_nodes = len(notes)
    if total_nodes > max_nodes:
        # Preserve top-degree hub notes alongside the newest connected notes so
        # recent notes keep their links to foundational MOCs/decisions instead
        # of losing most edges to blind mtime-only truncation.
        hub_quota = min(max_nodes // 4, len(notes))
        hub_keys = [
            k for k, _ in sorted(
                notes.items(),
                key=lambda kv: (degree.get(kv[0], 0), kv[1]["mtime"]),
                reverse=True,
            )[:hub_quota]
            if degree.get(k, 0) > 0
        ]
        kept = set(hub_keys)
        rest_quota = max_nodes - len(kept)
        if rest_quota > 0:
            rest_keys = [
                k for k, _ in sorted(
                    ((k, v) for k, v in notes.items() if k not in kept),
                    key=lambda kv: (degree.get(kv[0], 0) > 0, kv[1]["mtime"]),
                    reverse=True,
                )[:rest_quota]
            ]
            kept.update(rest_keys)
        notes = {k: notes[k] for k in kept}
        all_edges = [e for e in all_edges if e[0] in kept and e[1] in kept]

    for node in notes.values():
        node.pop("mtime", None)

    edges = [{"source": src, "target": dst} for src, dst in all_edges]

    return {
        "nodes": list(notes.values()),
        "edges": edges,
        "total_nodes": total_nodes,
        "truncated": total_nodes > len(notes),
        "max_nodes": max_nodes,
        "generated_excluded": generated_skipped,
    }


def _status(cfg, vault) -> dict:
    """Mirrors cli.py's cmd_status checks.

    Reads the note count off the already-open shared `vault` (VaultManager.
    get_stats()) rather than opening a second chromadb.PersistentClient at the
    same path — two clients contending for the same ChromaDB/SQLite path is
    exactly what silently broke search/vault-tree before dashboard_api.py was
    switched to one shared VaultManager instance; opening yet another one here
    just for a count would reintroduce the same class of problem.
    """
    import requests

    vault_ok = Path(cfg.vault_path).exists() if cfg.vault_path else False
    binary_ok = Path(cfg.llama_binary).exists() if cfg.llama_binary else False
    model_ok = Path(cfg.llama_model).exists() if cfg.llama_model else False

    try:
        r = requests.get(f"{cfg.llama_url}/health", timeout=3)
        llama_state = "online" if r.status_code == 200 else "unhealthy"
    except Exception:
        llama_state = "offline"

    indexed_count = vault.get_stats().get("indexed_notes") if vault else None

    # The header used to hardcode this in index.html, where it read v0.9.0
    # against a source tree at 0.10.0 — a copy of the version nothing could keep
    # in sync, and the one users actually look at. Served from the package now.
    from . import __version__

    return {
        "version": __version__,
        "configured": cfg.is_configured(),
        "vault_path": cfg.vault_path,
        "vault_ok": vault_ok,
        "llama_binary": cfg.llama_binary,
        "binary_ok": binary_ok,
        "llama_model": cfg.llama_model,
        "model_ok": model_ok,
        "bge_model": cfg.bge_model,
        "vault_folders": cfg.vault_folders,
        "llama_url": cfg.llama_url,
        "llama_state": llama_state,
        "indexed_notes": indexed_count,
        # Nome antigo, de quando o indice era o ChromaDB. Um painel ja instalado ainda le
        # esta chave; sai quando nao houver mais painel anterior a v0.16.0 em uso.
        "chroma_indexed_notes": indexed_count,
        "budget_mode": cfg.budget_mode,
        "engine_mode": cfg.engine_mode,
        "synthesis_enabled": cfg.synthesis_enabled,
    }



#: Nome de campo cujo VALOR nao pode sair por uma rota sem autenticacao.
#: Por forma do nome, e nao por lista fixa: um campo novo chamado
#: `webhook_secret` fica coberto no dia em que for escrito, sem ninguem lembrar.
_PARECE_SEGREDO = ("token", "secret", "password", "api_key", "apikey")

#: As excecoes sao por campo e com motivo, para um campo novo nao entrar de
#: carona: `max_tokens` e um orcamento e `embed_max_seq_length` um limite.
_NAO_E_SEGREDO = {"max_tokens", "embed_max_seq_length"}


def _config_publico(cfg) -> dict:
    """A config como uma rota SEM AUTENTICACAO pode devolve-la.

    `_handle_config_get` fazia `asdict(cfg)` e mandava a dataclass inteira, com
    o `server_token` dentro. Medido nesta maquina em 04/09/2026:

        GET http://127.0.0.1:8788/api/config   -> 200, sem credencial
        ["config"]["server_token"]             -> 43 caracteres, o token inteiro

    E o token que autentica toda chamada ao daemon na 8787: com ele, qualquer um
    chama qualquer ferramenta MCP contra o vault do usuario.

    O CORS ja impedia uma pagina de outro site de LER a resposta -- conferido, e
    `test_dashboard_api_cors.py` fixa isso. Mas o socket esta em 127.0.0.1, que
    QUALQUER usuario local alcanca, enquanto `Config.save()` faz chmod 0600 no
    arquivo com o motivo escrito: "server_token lives in here, so the file is a
    secret now". Um segundo usuario da maquina nao le o arquivo e lia o token
    pelo HTTP: a fronteira que o 0600 desenha nao existia aqui.

    No mesmo par de rotas, o lado que ESCREVE ja tinha lista de permissao campo
    a campo. So o lado que LE despejava tudo.

    Redige em vez de omitir: "nao ha token" e "ha um e nao te mostro" sao
    estados diferentes, e o dashboard precisa distinguir o primeiro.
    """
    from dataclasses import asdict

    saida = asdict(cfg)
    for chave, valor in list(saida.items()):
        if chave in _NAO_E_SEGREDO:
            continue
        if any(p in chave.lower() for p in _PARECE_SEGREDO):
            saida[chave] = "<set>" if valor else ""
    return saida


def pasta_das_telas(pacote: Path | None = None) -> Path:
    """Onde estao o index.html do painel e o resto das telas.

    Numa instalacao normal o setup.py as copiou para `painel_web/`, dentro do pacote. No checkout (e na
    instalacao editavel) elas ficam em `dashboard/src`, de onde o aplicativo Tauri tambem le. Ate 23/12/2026
    so o segundo caminho era procurado, e o daemon instalado pelo pip respondia 404 ao painel.
    """
    pacote = pacote or Path(__file__).resolve().parent
    copiadas = pacote / "painel_web"
    return copiadas if copiadas.is_dir() else pacote.parent.parent / "dashboard" / "src"


#: Os ajustes que o painel grava: o que cada um aceita. (tipo, minimo, maximo) para numero.
_ESCOLHAS_DA_CONFIG = {"engine_mode": ("local", "agent", "hybrid"), "budget_mode": ("normal", "cpu", "auto"),
                       "synthesis_lang": ("en", "pt"), "embed_device": ("auto", "cpu", "cuda", "mps"),
                       "llama_device": DISPOSITIVOS_DO_MODELO}
_TEXTOS_DA_CONFIG = ("llama_model", "llama_binary", "bge_model")
_NUMEROS_DA_CONFIG = {"search_threshold": (float, 0, 1), "merge_threshold": (float, 0, 1), "max_tokens": (int, 1, 10**7),
                      "llama_ctx": (int, 0, 10**8), "llama_ngl": (int, -1, 10**6), "llama_parallel": (int, 1, 1024)}


def _ajustes_validos(data: dict) -> tuple[dict, str]:
    """({campo: valor}, "") ou ({}, motivo). Confere tudo antes de tocar na config do daemon: um campo ruim no meio
    deixava os anteriores valendo na memoria e fora do disco, e o valor invalido era ignorado com resposta de sucesso."""
    novos: dict = {}
    for campo, opcoes in _ESCOLHAS_DA_CONFIG.items():
        if campo in data:
            valor = str(data[campo]).strip().lower()
            if valor not in opcoes:
                return {}, f"{campo} must be one of: {', '.join(opcoes)}"
            novos[campo] = valor
    for campo in _TEXTOS_DA_CONFIG:
        if campo in data:
            if not isinstance(data[campo], str):
                return {}, f"{campo} must be a string"
            novos[campo] = data[campo].strip()
    for campo, (tipo, minimo, maximo) in _NUMEROS_DA_CONFIG.items():
        if campo in data:
            try:
                if isinstance(data[campo], bool):
                    raise ValueError
                valor = float(data[campo])
                if not minimo <= valor <= maximo or (tipo is int and valor != int(valor)):
                    raise ValueError
            except (ValueError, TypeError, OverflowError):
                return {}, f"{campo} must be {'an integer' if tipo is int else 'a number'} from {minimo} to {maximo}"
            novos[campo] = tipo(valor)
    for campo in ("synthesis_enabled", "web_search_enabled"):
        if campo in data:
            novos[campo] = _booleano(data[campo], False)
            if novos[campo] != _booleano(data[campo], True):
                return {}, f"{campo} must be true or false"
    return novos, ""


def _booleano(valor, atual: bool) -> bool:
    """O valor pedido, lido como no config.json (`"false"` desliga), ou o de agora se nao da para ler."""
    from .config import _converter
    try:
        return _converter(valor, bool)
    except ValueError:
        return atual


class _Handler(BaseHTTPRequestHandler):
    # Quiets the default per-request stderr access log; dashboard_api is meant
    # to run silently as a sidecar. Uncomment for debugging.
    def log_message(self, format, *args):
        pass

    def _cors_origin(self) -> str | None:
        """Origin to echo back in Access-Control-Allow-Origin, or None to omit
        the header entirely (browser then blocks the caller from reading the
        response).

        This server requires a bearer token and binds loopback by default, but a
        page loaded from a completely different site in the user's regular
        browser can still fetch() a guessed local port. CORS is what stops
        that page's JS from reading the response (and,
        via the preflight this unlocks, from a state-changing POST executing
        at all). Sending `Access-Control-Allow-Origin: *` — this server's
        original behavior — grants that to literally any website. The only
        legitimate caller is this app's own Tauri webview, whose Origin is
        either an http://127.0.0.1:<port>/http://localhost:<port> dev asset
        server (confirmed directly: `tauri dev` serves the frontend from
        http://127.0.0.1:1430 on this build) or a tauri://localhost /
        http://tauri.localhost production scheme, depending on platform and
        build mode. Allow exactly that shape; nothing else.
        """
        origin = self.headers.get("Origin")
        if not origin:
            return None
        if origin in ("tauri://localhost", "http://tauri.localhost"):
            return origin
        if re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d+", origin):
            return origin
        return None

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self):
        self._serve(self._route_get)

    def do_POST(self):
        self._corpo_lido = False
        try:
            self._serve(self._route_post)
        finally:
            self._descartar_corpo_nao_lido()

    def _descartar_corpo_nao_lido(self) -> None:
        """Read what is left of a POST body that no route read: the 401, the 503, an unknown path's 404.

        Closing the socket with the body still unread makes the peer send a reset, and on Windows the
        client then fails to read the answer it already got (WinError 10053): the 404 of an unknown
        POST route failed that way once on the Windows CI. Same cap as the 413 path."""
        if getattr(self, "_corpo_lido", True):
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            return
        if length > 0:
            # The response is already sent: a client that declared more than it sends gets a few
            # seconds, not a handler thread held until it hangs up (this path runs before the token check).
            sock = getattr(self, "connection", None)
            try:
                if sock is not None:
                    sock.settimeout(self._TEMPO_DESCARTE_S)
                self._drain_body(length)
            except OSError:
                pass  # the client is gone or stalled (socket.timeout is an OSError); nothing left to protect

    #: Quanto o descarte do corpo nao lido espera por bytes que o cliente declarou e nao mandou.
    _TEMPO_DESCARTE_S = 5.0

    def _authorized(self) -> bool:
        """True when the request carries the daemon's bearer token.

        Same secret that guards the MCP port, because the two ports reach the
        same vault: /api/vault/note/save writes notes, /api/llama/start spawns a
        process, /api/config/update edits settings. Loopback and the Origin
        allowlist keep other *websites* out, but any local process, and any
        host at all once server_host is not 127.0.0.1, could call these.

        The preflight (do_OPTIONS) is exempt on purpose: browsers send it with no
        credentials, and it grants nothing, it only reports which headers the
        real request may carry. An empty `_token` rejects everything rather than
        admitting everything, so a start path that forgets to set it fails closed.
        """
        if not _token:
            return False
        scheme, _, presented = (self.headers.get("Authorization") or "").partition(" ")
        if scheme.lower() != "bearer" or not presented:
            return False
        # Bytes, not str: compare_digest raises TypeError on non-ASCII str, and a
        # header is attacker-controlled input.
        return hmac.compare_digest(presented.strip().encode("utf-8"), _token.encode("utf-8"))

    #: O que a pasta do Observatorio pode entregar sem token: a pagina, o estilo, os dois scripts, os dados
    #: estaticos (o mapa do codigo e o vault de demonstracao) e as fontes da identidade. Nenhum deles vem do
    #: vault de quem usa.
    _SUFIXOS_DO_OBSERVATORIO = (".html", ".css", ".js", ".json", ".svg", ".woff2")

    @classmethod
    def _e_do_observatorio(cls, path: str) -> bool:
        """`/grimstone/` e o que ha embaixo dele, so com os sufixos conhecidos. A contencao na pasta fica
        com `_serve_static`, que resolve o caminho e recusa o que escapar da pasta das telas."""
        if path in ("/grimstone", "/grimstone/"):
            return True
        return path.startswith("/grimstone/") and path.endswith(cls._SUFIXOS_DO_OBSERVATORIO)

    def _serve_static(self, path: str) -> None:
        base_dir = pasta_das_telas()
        if path == "/grimstone" or path.startswith("/grimstone/"):
            # A pasta do Observatorio e a propria raiz: `/grimstone/../main.js` nao sai dela.
            base_dir = base_dir / "grimstone"
            filename = path[len("/grimstone"):].lstrip("/") or "index.html"
        else:
            filename = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        target = (base_dir / filename).resolve()
        try:
            target.relative_to(base_dir)
        except ValueError:
            self._send_json({"error": "not found"}, status=404)
            return
        if not target.exists():
            self._send_json({"error": "not found"}, status=404)
            return
        content = target.read_bytes()
        mime_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".woff2": "font/woff2",
        }
        content_type = mime_types.get(target.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()
        self.wfile.write(content)

    def _serve(self, route) -> None:
        """Run one request's routing under the error handling every verb shares."""
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html", "/styles.css", "/main.js") or self._e_do_observatorio(parsed.path):
            self._serve_static(parsed.path)
            return
        if not self._authorized():
            ua = "".join(c if 32 <= ord(c) < 127 else "?" for c in (self.headers.get("User-Agent") or ""))[:80]
            logger.warning("Rejected unauthenticated dashboard API request: %s from %s (%s)",
                           parsed.path, self.client_address[0], ua or "no User-Agent")
            self.close_connection = True
            self._send_json({"error": "missing or invalid bearer token"}, status=401)
            return
        if _modo == "primeira_abertura" and parsed.path != "/api/first-run":
            from . import erros
            self._send_json(erros.desligado(
                "no vault configured yet; finish setup on the first-run screen (POST /api/first-run)"), status=503)
            return
        try:
            route(parsed)
        except (BrokenPipeError, ConnectionResetError):
            self._log_disconnect(parsed.path)
        except Exception as e:
            logger.exception("Request failed: %s", parsed.path)
            self._send_error_response(parsed.path, e)

    def _route_get(self, parsed) -> None:
        query = parse_qs(parsed.query)
        if parsed.path == "/api/first-run":
            from . import primeira_abertura
            self._send_json(primeira_abertura.estado(_cfg, em_primeira_abertura=(_modo == "primeira_abertura")))
        elif parsed.path == "/api/status":
            self._send_json(_status(_cfg, _vault))
        elif parsed.path == "/api/instancia":
            self._send_json(_instancia())
        elif parsed.path == "/api/logs":
            r = _logs(query)
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/vault/activity":
            # Historico desligado volta 200 com error_type "disabled": e um estado da tela, nao um pedido errado.
            from . import erros
            from . import painel_atividade
            try:
                semanas = int((query.get("weeks") or ["26"])[0])
            except ValueError:
                r = erros.entrada_invalida("weeks must be an integer")
            else:
                r = painel_atividade.atividade(_cfg, semanas=semanas)
            self._send_json(r, status=400 if r.get("error_type") == "invalid_input" else 200)
        elif parsed.path == "/api/calls":
            from . import erros
            from . import painel_chamadas
            try:
                minutos = int((query.get("minutes") or ["30"])[0])
                limite = int((query.get("limit") or ["80"])[0])
            except ValueError:
                r = erros.entrada_invalida("minutes and limit must be integers")
            else:
                r = painel_chamadas.chamadas(_cfg, minutos=minutos, limite=limite)
            self._send_json(r, status=400 if r.get("error_type") == "invalid_input" else 200)
        elif parsed.path == "/api/approvals":
            r = _aprovacoes((query.get("status") or ["pending"])[0])
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/clients":
            from .client_tracking import list_connected_clients
            self._send_json({"clients": list_connected_clients()})
        elif parsed.path == "/api/mcp/windows":
            # The MCP servers the *LLM provider's* client has mounted — i.e. what
            # Claude can reach. Distinct from /api/clients, which lists the client
            # surfaces attached to this delegation-core process. Both are "MCP
            # connections"; they point in opposite directions.
            from .windows import list_windows
            self._send_json(list_windows())
        elif parsed.path == "/api/vault/notes":
            self._handle_vault_notes(query)
        elif parsed.path == "/api/vault/backlinks":
            self._handle_vault_backlinks(query)
        elif parsed.path == "/api/vault/find":
            self._handle_vault_find(query)
        elif parsed.path == "/api/vault/tree":
            self._handle_vault_tree()
        elif parsed.path == "/api/vault/note":
            self._handle_vault_note(query)
        elif parsed.path == "/api/vault/search":
            self._handle_vault_search(query)
        elif parsed.path == "/api/vault/graph":
            include_generated = (query.get("generated") or ["0"])[0] != "0"
            self._send_json(_build_vault_graph(_cfg, include_generated=include_generated))
        elif parsed.path == "/api/graphs":
            from . import graphbridge
            self._send_json(graphbridge.list_graphs(_cfg))
        elif parsed.path == "/api/graphs/get":
            self._handle_graphs_get(query)
        elif parsed.path == "/api/graphs/affected":
            self._handle_graphs_affected(query)
        elif parsed.path == "/api/processes":
            self._handle_processes_list(query)
        elif parsed.path == "/api/processes/get":
            self._handle_processes_get(query)
        elif parsed.path == "/api/config":
            self._handle_config_get()
        elif parsed.path == "/api/vault/note/history":
            from . import painel_historico
            rel = (query.get("path") or [""])[0]
            r = painel_historico.historia(_cfg, rel) if rel else {"error": "path is required"}
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/vault/note/diff":
            from . import painel_historico
            rel = (query.get("path") or [""])[0]
            try:
                de, para = int((query.get("from") or ["2"])[0]), int((query.get("to") or ["1"])[0])
            except ValueError:
                self._send_json({"error": "from and to must be integers"}, status=400)
                return
            r = painel_historico.diff(_cfg, rel, de, para) if rel else {"error": "path is required"}
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/facts":
            from . import painel_resposta
            q = (query.get("q") or [""])[0]
            div = (query.get("divergent") or ["0"])[0] in ("1", "true")
            r = painel_resposta.fatos(q, div)
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/vigia":
            from . import painel_vigia
            self._send_json(painel_vigia.estado(_cfg))
        elif parsed.path == "/api/cores/status":
            from .cores.unified_facade import get_cores_bridge
            self._send_json(get_cores_bridge().get_unified_status())
        elif parsed.path == "/api/cores/skills":
            self._handle_cores_skills(query)
        elif parsed.path == "/api/cores/skill":
            self._handle_cores_skill_by_id(query)
        elif parsed.path == "/api/cores/hardware":
            from .cores.unified_facade import get_cores_bridge
            self._send_json(get_cores_bridge().get_hardware_metrics())
        elif parsed.path == "/api/cores/selfhosted":
            from .cores.unified_facade import get_cores_bridge
            bridge = get_cores_bridge()
            cat = (query.get("category") or [None])[0] or None
            items = bridge.list_homelab_services(domain=cat)
            self._send_json({"count": len(items), "domains": bridge.self_hosted.list_domains(), "services": items})
        else:
            self._send_json({"error": f"not found: {parsed.path}"}, status=404)

    def _log_disconnect(self, path: str) -> None:
        """A client that hung up is not an error, and must not be answered.

        The old handler treated it as one: a disconnect during the response
        raised out of _send_json, was logged with a full traceback at ERROR,
        and then the handler tried to send a 500 — on the same dead socket, so
        it raised again, this time out of do_GET entirely and into
        socketserver's "Exception occurred during processing of request".
        Two tracebacks and a scary log line for a client pressing Escape.

        Cheap to ignore under the old sidecar, whose stderr nobody read. These
        handlers now run inside the daemon, so this lands in the journal
        alongside real faults — and a 2-second curl against /api/status is
        enough to produce it, since that route waits on a llama.cpp health
        check.
        """
        logger.debug("client disconnected before the response was sent: %s", path)

    def _send_error_response(self, path: str, exc: Exception) -> None:
        """Send the 500 for a failed request, unless the client is already gone."""
        try:
            self._send_json({"error": str(exc)}, status=500)
        except (BrokenPipeError, ConnectionResetError):
            self._log_disconnect(path)

    _MAX_BODY_BYTES = 1_000_000  # 1 MB — generous for a process create/update payload

    #: Cap on how much of a rejected body we are willing to read just to answer
    #: cleanly. Past this the client is not making an honest mistake, and a reset
    #: is the right outcome rather than reading whatever it wants to send.
    _MAX_DRAIN_BYTES = 8_000_000

    def _drain_body(self, length: int) -> None:
        """Consume a body we are about to reject, so the response is readable."""
        self._corpo_lido = True
        remaining = min(length, self._MAX_DRAIN_BYTES)
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    #: Teto das rotas de saida de comando (6.1.2): a saida de um build ou de um log passa de 1 MB.
    #: Acima disto o cliente fino recebe 413 e filtra no proprio processo, sem perder nada.
    _MAX_SAIDA_BYTES = 32_000_000

    def _read_json_body(self, limite: int | None = None) -> dict | None:
        """Parse the request body as JSON. Returns None (and has already sent an
        error response) if the body is missing, oversized, or not valid JSON;
        callers should return immediately when this returns None."""
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            self._send_json({"error": "invalid Content-Length header"}, status=400)
            return None
        if length <= 0:
            self._send_json({"error": "missing request body"}, status=400)
            return None
        if length > (limite or self._MAX_BODY_BYTES):
            # Answer, but read the body first. Closing with unread bytes still in
            # the socket makes the client see a connection reset instead of the
            # 413 — the rejection arrives as a transport failure, which is the
            # one outcome an explicit status code exists to avoid. It also made
            # the test for this flaky: it passed alone and failed under the load
            # of the full suite, where the timing tips the other way.
            self._drain_body(length)
            self._send_json({"error": "request body too large"}, status=413)
            return None
        raw = self.rfile.read(length)
        self._corpo_lido = True
        try:
            data = json.loads(raw)
        except ValueError as e:  # inclui o corpo que nao e UTF-8
            self._send_json({"error": f"invalid JSON body: {e}"}, status=400)
            return None
        if not isinstance(data, dict):
            self._send_json({"error": "request body must be a JSON object"}, status=400)
            return None
        return data

    def _rota_saidas(self, caminho: str) -> None:
        """As rotas do cliente fino do `shell`, do `recall` e do hook (6.1.2).

        Rodam no processo do daemon, que assim e o unico escritor de `saidas.sqlite3`. O daemon
        nunca roda o comando do agente: so decide como rodar (`plano`) e filtra a saida que o
        cliente ja capturou (`exibir`)."""
        from .filtros_saida import execucao, servico
        data = self._read_json_body(self._MAX_SAIDA_BYTES)
        if data is None:
            return
        comando = data.get("comando")
        if caminho == "/api/saidas/plano":
            if not isinstance(comando, str) or not comando.strip():
                self._send_json({"error": "comando is required"}, status=400)
                return
            self._send_json(servico.plano(comando))
        elif caminho == "/api/saidas/exibir":
            modo, saida, codigo = data.get("modo"), data.get("saida"), data.get("codigo")
            if (not isinstance(comando, str) or modo not in ("modulo", "toml", "rota", "direto")
                    or not isinstance(saida, str) or not isinstance(codigo, int) or isinstance(codigo, bool)):
                self._send_json({"error": "comando, modo, saida and codigo (int) are required"}, status=400)
                return
            # O Kompress so roda aqui, no daemon, onde o modelo fica carregado uma vez (6.1.3).
            r = servico.exibir(comando, modo, saida, codigo,
                               kompress=bool(getattr(_cfg, "shell_kompress", False)))
            self._send_json({"output": r.get("output", saida)})
        elif caminho == "/api/saidas/guardar":
            conteudo, codigo, ate = data.get("conteudo"), data.get("codigo"), data.get("mostrado_ate", 1)
            if (not isinstance(conteudo, str) or not isinstance(comando, str) or not isinstance(ate, int)
                    or (codigo is not None and not isinstance(codigo, int))):
                self._send_json({"error": "conteudo, comando and mostrado_ate are required"}, status=400)
                return
            self._send_json({"guardado": execucao.guardar(conteudo, comando, codigo, ate)})
        elif caminho == "/api/saidas/ccr":
            chave, conteudo = data.get("chave"), data.get("conteudo")
            if not isinstance(chave, str) or not chave or not isinstance(conteudo, str):
                self._send_json({"error": "chave and conteudo are required"}, status=400)
                return
            from .compressao.ccr import Guarda
            Guarda().put(chave, conteudo)
            self._send_json({"ok": True})
        elif caminho == "/api/saidas/recall":
            h, a_partir = data.get("hash"), data.get("from", 0)
            if not isinstance(h, str) or not h or not isinstance(a_partir, int):
                self._send_json({"error": "hash is required"}, status=400)
                return
            r = execucao.recuperar(h, a_partir)
            self._send_json({"found": False} if r is None else dict(r, found=True))
        elif caminho == "/api/filtros/reescrever":
            from .filtros_saida.cli import reescrever
            payload, executavel = data.get("payload"), data.get("executavel", "delegation-core")
            if not isinstance(payload, dict) or not isinstance(executavel, str):
                self._send_json({"error": "payload is required"}, status=400)
                return
            self._send_json({"resposta": reescrever(payload, executavel)})

    def _route_post(self, parsed) -> None:
        if parsed.path.startswith(("/api/saidas/", "/api/filtros/")):
            self._rota_saidas(parsed.path)
            return
        if parsed.path == "/api/first-run":
            from . import primeira_abertura
            data = self._read_json_body()
            if data is None:
                return
            r = primeira_abertura.configurar(_cfg, str(data.get("vault_path", "")))
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/vault/note/rename":
            self._handle_note_rename()
        elif parsed.path == "/api/vault/note/create":
            self._handle_note_create()
        elif parsed.path == "/api/vault/note/save":
            self._handle_note_save()
        elif parsed.path == "/api/processes/create":
            self._handle_processes_create()
        elif parsed.path == "/api/processes/update":
            self._handle_processes_update()
        elif parsed.path == "/api/llama/start":
            self._handle_llama_start()
        elif parsed.path == "/api/llama/stop":
            self._handle_llama_stop()
        elif parsed.path == "/api/config/update":
            self._handle_config_update()
        elif parsed.path == "/api/system/purge_orphans":
            self._handle_purge_orphans()
        elif parsed.path == "/api/vault/note/restore":
            from . import restaurar_nota
            data = self._read_json_body()
            if data is None:
                return
            rel = str(data.get("path", "")).strip()
            try:
                n, versao = int(data.get("version") or 0), int(data.get("version_id") or 0)
            except (TypeError, ValueError):
                n = versao = 0
            if not rel or (n < 1 and versao < 1):
                self._send_json({"error": "path and version_id (or version, >= 1) are required"}, status=400)
                return
            r = restaurar_nota.restaurar(_vault, rel, n, versao)
            from . import envelhecimento_vault
            envelhecimento_vault.depois_de_restaurar(_vault.cfg, rel, r)
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/dream":
            from . import painel_resposta
            data = self._read_json_body()
            if data is None:
                return
            r = painel_resposta.achado(str(data.get("old", "")), str(data.get("new", "")), str(data.get("action", "")))
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/ask":
            from . import painel_resposta
            data = self._read_json_body()
            if data is None:
                return
            r = painel_resposta.perguntar(str(data.get("question", "")))
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/vigia/run":
            from . import painel_vigia
            data = self._read_json_body()
            if data is None:
                return
            r = painel_vigia.rodar(str(data.get("name", "")))
            self._send_json(r, status=400 if "error" in r else 200)
        elif parsed.path == "/api/cores/sanitize":
            self._handle_cores_sanitize()
        elif parsed.path == "/api/cores/multimodal/convert":
            self._handle_cores_multimodal_convert()
        elif parsed.path == "/api/cores/prune":
            self._handle_cores_prune()
        else:
            self._send_json({"error": f"not found: {parsed.path}"}, status=404)

    def _handle_processes_list(self, query) -> None:
        status = (query.get("status") or ["active"])[0]
        proc_query = (query.get("query") or [""])[0]
        processes = _tracker.list_processes(status=status, query=proc_query)
        self._send_json({"count": len(processes), "processes": processes,
                         "registry_enabled": bool(getattr(_cfg, "processos_enabled", True))})

    def _handle_processes_get(self, query) -> None:
        process_id = (query.get("id") or [""])[0]
        if not process_id:
            self._send_json({"error": "missing id parameter"}, status=400)
            return
        proc = self._chamar_tracker(_tracker.get, process_id=process_id)
        if proc is _RECUSADO:
            return
        if proc is None:
            self._send_json({"error": f"not found: {process_id}"}, status=404)
            return
        self._send_json(proc)

    def _chamar_tracker(self, fn, **kwargs):
        """Chama o rastreador de processos. Se ele recusar, responde o erro e devolve `_RECUSADO`.

        Sem isto o que o rastreador levanta caia no 500 generico do `_serve`, com traceback no log,
        inclusive o pedaco de id ambiguo, que e erro de quem pediu. Os mesmos tres casos das
        ferramentas MCP (`process_update` e vizinhas): id ambiguo e entrada invalida (400, com os
        candidatos); arquivo que nao deu para ler agora ou troca que falhou e indisponivel (503,
        vale repetir); conteudo que nao se le e falha (500, alguem tem de consertar o arquivo).
        """
        from . import erros
        from .tracker import IdAmbiguo
        try:
            return fn(**kwargs)
        except IdAmbiguo as e:
            self._send_json(erros.entrada_invalida(str(e), candidates=e.candidatos), status=400)
        except OSError as e:
            if getattr(e, "transitorio", True):
                self._send_json(erros.indisponivel(str(e)), status=503)
            else:
                self._send_json(erros.falha(str(e)), status=500)
        return _RECUSADO

    def _handle_graphs_get(self, query) -> None:
        name = (query.get("name") or [""])[0]
        if not name:
            self._send_json({"error": "missing name parameter"}, status=400)
            return
        from . import graphbridge
        res = graphbridge.get_report(_cfg, name)
        status_code = 404 if "error" in res else 200
        self._send_json(res, status=status_code)

    def _handle_graphs_affected(self, query) -> None:
        name = (query.get("name") or [""])[0]
        q = (query.get("query") or [""])[0]
        depth_str = (query.get("depth") or ["2"])[0]
        try:
            depth = int(depth_str)
        except ValueError:
            depth = 2
        if not name or not q:
            self._send_json({"error": "missing name or query parameter"}, status=400)
            return
        from . import graphbridge
        res = graphbridge.get_affected(_cfg, name, query=q, depth=depth)
        status_code = 404 if "error" in res else 200
        self._send_json(res, status=status_code)

    def _handle_config_get(self) -> None:
        config_dict = _config_publico(_cfg)
        models_dir = _cfg.models_dir
        available_models = []
        if models_dir.exists():
            for f in sorted(models_dir.glob("*.gguf")):
                available_models.append(str(f))
        self._send_json({
            "config": config_dict,
            "available_models": available_models
        })

    def _handle_config_update(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        novos, erro = _ajustes_validos(data)
        if erro:
            self._send_json({"error": erro}, status=400)
            return
        antes = asdict(_cfg)
        for campo, valor in novos.items():
            setattr(_cfg, campo, valor)

        # Only the fields this request changed: a full save would write back what the CLI
        # changed on disk since the daemon started (a revoked client token came back).
        depois = asdict(_cfg)
        mudou = [k for k in depois if depois[k] != antes.get(k)]
        from .config import ConfigIlegivel
        try:
            _cfg.save_changed(mudou)
        except Exception as e:  # noqa: BLE001 - disco cheio, sem permissao, arquivo ilegivel
            # Back to what it was: otherwise the same request, repeated after the file is
            # fixed, would see no difference and save nothing.
            for k in mudou:
                setattr(_cfg, k, antes[k])
            self._send_json({"error": str(e) or type(e).__name__}, 409 if isinstance(e, ConfigIlegivel) else 500)
            return
        if "engine_mode" in mudou:
            # O texto do `initialize` depende do modo, e so era montado na subida.
            from . import ligacao_painel
            srv = ligacao_painel.servidor()
            if srv is not None:
                srv.mcp.instructions = srv.instrucoes_para(_cfg.engine_mode, getattr(_cfg, "tool_policies", None))
        # A mesma config publica do GET: ate 17/11/2026 esta resposta era `asdict(_cfg)`, com o
        # token mestre e os tokens de todos os clientes dentro.
        self._send_json({"ok": True, "config": _config_publico(_cfg)})

    def _handle_purge_orphans(self) -> None:
        import os
        import psutil
        from .client_tracking import SESSIONS_DIR

        purged_sessions = 0
        if SESSIONS_DIR.exists():
            for f in SESSIONS_DIR.glob("*.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    pid = data.get("pid")
                    if pid and not psutil.pid_exists(pid):
                        f.unlink(missing_ok=True)
                        purged_sessions += 1
                except Exception:
                    pass

        killed_orphans = 0
        my_pid = os.getpid()
        for proc in psutil.process_iter(["pid", "ppid", "cmdline"]):
            try:
                if proc.info["pid"] == my_pid:
                    continue
                cmdline = proc.info["cmdline"] or []
                if any("dashboard_api" in arg for arg in cmdline):
                    ppid = proc.info["ppid"]
                    if ppid == 1 or not psutil.pid_exists(ppid):
                        proc.kill()
                        killed_orphans += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        self._send_json({
            "ok": True,
            "purged_sessions": purged_sessions,
            "killed_orphans": killed_orphans,
            "message": f"Purged {purged_sessions} dead session files and killed {killed_orphans} orphaned sidecar processes."
        })

    def _handle_note_create(self) -> None:
        """Create a note through the same code path the MCP write_note uses.

        Both call notewriter.create_note rather than each writing files and
        indexing on their own — a second write path would be free to drift from
        the first, which is the failure mode this codebase has been removing.
        """
        data = self._read_json_body()
        if data is None:
            return
        if not isinstance(data.get("content", ""), str):
            self._send_json({"error": "content must be a string"}, status=400)
            return
        result = _notewriter.create_note(
            _vault,
            str(data.get("folder", "")).strip(),
            str(data.get("title", "")).strip(),
            str(data.get("content", "")),
        )
        self._send_json(result, status=400 if "error" in result else 200)

    def _handle_note_rename(self) -> None:
        """Rename a note and repoint every wikilink aimed at it.

        Renaming without the rewrite is silent corruption — this branch broke
        two of its own links that way before the operation existed.
        """
        data = self._read_json_body()
        if data is None:
            return
        rel = str(data.get("path", "")).strip()
        title = str(data.get("new_title", "")).strip()
        if not rel or not title:
            self._send_json({"error": "path and new_title are required"}, status=400)
            return
        result = _notewriter.rename_note(_vault, rel, title)
        self._send_json(result, status=400 if "error" in result else 200)

    def _handle_note_save(self) -> None:
        """Overwrite an existing note's raw text and reindex it."""
        data = self._read_json_body()
        if data is None:
            return
        rel = str(data.get("path", "")).strip()
        if not rel:
            self._send_json({"error": "path is required"}, status=400)
            return
        if not isinstance(data.get("content"), str):
            # Um `null` virava o texto "None" por cima da nota.
            self._send_json({"error": "content is required, as a string"}, status=400)
            return
        from . import memoria, painel_historico
        from .notes import resolve_in_vault
        # `expected_hash` e o hash que o GET da nota devolveu quando o editor a abriu. Se a nota mudou
        # desde entao (um agente anexou pelo MCP, outra janela salvou), a gravacao e recusada com 409 e
        # o hash atual, em vez de passar por cima sem aviso. Sem o campo a rota grava como sempre
        # gravou: as telas antigas, embutidas no aplicativo de desktop, nao o mandam.
        esperado = str(data.get("expected_hash") or "").strip()
        alvo = resolve_in_vault(_cfg.vault, rel)
        if alvo is None:
            # Antes do historico: `vault / "/caminho"` e o proprio arquivo de fora, e ele era guardado la.
            self._send_json({"error": f"Path outside the vault: {rel}"}, status=400)
            return
        if esperado and alvo.is_file():
            conflito = memoria.conferir_hash(alvo, esperado)
            if conflito:
                self._send_json(conflito, status=409)
                return
        painel_historico.antes_de_salvar(_cfg, rel)
        result = _notewriter.save_note(_vault, rel, str(data["content"]))
        if "error" not in result:
            painel_historico.depois_de_salvar(_cfg, rel)
            if esperado:
                # O hash do que ficou no disco (a redacao de segredo pode ter mudado o texto), para
                # o editor seguir editando sem reabrir a nota.
                try:
                    result["hash"] = memoria.hash_texto(alvo.read_bytes())
                except OSError:
                    pass
        self._send_json(result, status=400 if "error" in result else 200)

    def _registro_de_processos_desligado(self) -> bool:
        """`processos_enabled=false`: criar e mudar processo pelo painel recusa com 403, como a CLI e o MCP."""
        if getattr(_cfg, "processos_enabled", True):
            return False
        self._send_json({"error": "the process registry is off in this install (processos_enabled=false)"},
                        status=403)
        return True

    def _handle_processes_create(self) -> None:
        if self._registro_de_processos_desligado():
            return
        data = self._read_json_body()
        if data is None:
            return
        name = str(data.get("name", "")).strip()
        if not name:
            self._send_json({"error": "name is required"}, status=400)
            return
        description = str(data.get("description", ""))
        steps = data.get("steps") or []
        if not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
            self._send_json({"error": "steps must be a list of strings"}, status=400)
            return
        proc = self._chamar_tracker(_tracker.create, name=name, description=description, steps=steps)
        if proc is _RECUSADO:
            return
        self._send_json(proc, status=201)

    def _handle_processes_update(self) -> None:
        if self._registro_de_processos_desligado():
            return
        data = self._read_json_body()
        if data is None:
            return
        process_id = str(data.get("process_id", "")).strip()
        if not process_id:
            self._send_json({"error": "process_id is required"}, status=400)
            return
        from .tracker import VALID_STATUSES
        status = data.get("status", "")
        # isinstance guard before the `in` check: VALID_STATUSES is a set, and
        # `x not in a_set` raises TypeError for an unhashable x (e.g. a JSON
        # array/object sent as "status") rather than just failing validation.
        if status and (not isinstance(status, str) or status not in VALID_STATUSES):
            self._send_json(
                {"error": f"invalid status '{status}'. Valid: {sorted(VALID_STATUSES)}"},
                status=400,
            )
            return
        step_done = data.get("step_done", -1)
        # bool is a subclass of int in Python, so isinstance(True, int) is True —
        # explicitly exclude it so a JSON `true`/`false` (easy client-side typo
        # for "mark this done") doesn't silently become step_done=1/0 instead of
        # a clear validation error.
        if isinstance(step_done, bool) or not isinstance(step_done, int):
            self._send_json({"error": "step_done must be an integer"}, status=400)
            return
        atual = self._chamar_tracker(_tracker.get, process_id=process_id) if step_done >= 0 else None
        if atual is _RECUSADO:
            return
        if atual is not None and step_done >= len(atual.get("steps") or []):
            self._send_json({"error": f"step_done {step_done} is out of range: "
                                      f"the process has {len(atual.get('steps') or [])} step(s)"}, status=400)
            return
        proc = self._chamar_tracker(
            _tracker.update,
            process_id=process_id, note=str(data.get("note") or ""),
            step_done=step_done, status=status,
        )
        if proc is _RECUSADO:
            return
        if proc is None:
            self._send_json({"error": f"not found: {process_id}"}, status=404)
            return
        self._send_json(proc)

    def _handle_llama_start(self) -> None:
        # _start_locked() can block up to ~90s polling for health (see
        # engine.py) — run it in a background thread so this request returns
        # immediately; the frontend already polls /api/status every 5s and
        # will see llama_state flip to "online" once it's actually up.
        engine = _get_engine()
        if not engine.pode_subir():
            # A subida acontece em segundo plano, e a falha dela so ia para o log.
            self._send_json({"error": f"nothing to start: check llama_binary ({_cfg.llama_binary or 'not set'}) "
                                      f"and llama_model ({_cfg.llama_model or 'not set'})"}, status=400)
            return
        threading.Thread(target=engine._start_locked, daemon=True).start()
        self._send_json({"status": "starting"})

    def _handle_llama_stop(self) -> None:
        proc = _find_llama_process()
        if proc is None:
            self._send_json({"status": "not_running"})
            return
        import psutil
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except psutil.TimeoutExpired:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
        self._send_json({"status": "stopped"})

    def _handle_vault_tree(self) -> None:
        """Directory shape only — notes come from /api/vault/notes per directory.

        The old version returned the newest 1000 notes of every top-level folder
        in one payload and no hierarchy at all, so 3661 notes sitting three
        levels down were unreachable. Directories are cheap to enumerate (25 in
        this vault), and paging notes per directory is what makes a 2711-note
        folder browsable.
        """
        self._send_json({"directories": _vault.list_directories()})

    def _handle_vault_notes(self, query) -> None:
        dir_rel = (query.get("dir") or [""])[0]
        if not dir_rel:
            self._send_json({"error": "dir is required"}, status=400)
            return
        try:
            offset = max(int((query.get("offset") or ["0"])[0]), 0)
            limit = min(max(int((query.get("limit") or ["200"])[0]), 1), 500)
        except ValueError:
            self._send_json({"error": "offset and limit must be integers"}, status=400)
            return
        result = _vault.list_notes_in(dir_rel, offset=offset, limit=limit)
        self._send_json(result, status=400 if "error" in result else 200)

    def _handle_vault_backlinks(self, query) -> None:
        """Which notes point at this one, and where this one points.

        The relation was always computed (linker.inject_backlinks writes it into
        note bodies on every write) but never exposed, so a reader saw only
        whatever text happened to be in the note.
        """
        rel = (query.get("path") or [""])[0]
        if not rel:
            self._send_json({"error": "path is required"}, status=400)
            return
        result = _vault.note_links(rel)
        self._send_json(result, status=400 if "error" in result else 200)

    def _handle_vault_find(self, query) -> None:
        """Literal title/path lookup — deliberately not the semantic search.

        /api/vault/search is BGE with a similarity cutoff, which cannot reliably
        answer "open the note called X": the exact title of a note written
        minutes earlier did not come back in its top 3.
        """
        q = (query.get("q") or [""])[0].strip()
        if not q:
            self._send_json({"error": "q is required"}, status=400)
            return
        try:
            limit = min(max(int((query.get("limit") or ["30"])[0]), 1), 100)
        except ValueError:
            self._send_json({"error": "limit must be an integer"}, status=400)
            return
        results = _vault.find_notes(q, limit=limit)
        self._send_json({"query": q, "count": len(results), "results": results})

    def _handle_vault_note(self, query) -> None:
        rel_path = (query.get("path") or [""])[0]
        if not rel_path:
            self._send_json({"error": "missing path parameter"}, status=400)
            return
        from .notes import resolve_in_vault
        target = resolve_in_vault(_cfg.vault, rel_path)
        if target is None:
            self._send_json({"error": "path escapes vault root"}, status=400)
            return
        if not target.is_file():
            self._send_json({"error": f"not found: {rel_path}"}, status=404)
            return
        # Uma leitura so, para o hash ser o do texto devolvido: e o que o editor manda de volta em
        # `expected_hash` ao salvar. O texto sai como o `read_text` o dava (quebras de linha universais).
        from . import memoria
        from .codificacao import decodificar
        dados = target.read_bytes()
        content = decodificar(dados).replace("\r\n", "\n").replace("\r", "\n")
        self._send_json({"path": rel_path, "title": _titulo_da_nota(content, target.stem), "content": content,
                         "hash": memoria.hash_texto(dados)})

    def _handle_vault_search(self, query) -> None:
        q = (query.get("q") or [""])[0]
        try:
            limit = min(max(int((query.get("limit") or ["5"])[0]), 1), 100)
        except ValueError:
            self._send_json({"error": "limit must be an integer"}, status=400)
            return
        if not q:
            self._send_json({"error": "missing q parameter"}, status=400)
            return
        # Same default as the MCP tool: this vault is 95% generated articles,
        # so an unscoped search buries the user's own notes.
        scope = (query.get("scope") or ["notes"])[0]
        from . import busca_hibrida
        self._send_json({"query": q, "scope": scope,
                         "results": busca_hibrida.buscar_sem_modelo(_vault, q, limit=limit, scope=scope)})

    def _handle_cores_skills(self, query) -> None:
        q = (query.get("q") or [""])[0].strip()
        try:
            limit = min(max(int((query.get("limit") or ["20"])[0]), 1), 100)
        except ValueError:
            limit = 20
        from .cores.unified_facade import get_cores_bridge
        skills = get_cores_bridge().search_skills(q, limit=limit)
        self._send_json({"query": q, "count": len(skills), "results": skills})

    def _handle_cores_skill_by_id(self, query) -> None:
        try:
            skill_id = int((query.get("id") or ["0"])[0])
        except ValueError:
            self._send_json({"error": "id must be an integer"}, status=400)
            return
        from .cores.unified_facade import get_cores_bridge
        skill = get_cores_bridge().get_skill_by_id(skill_id)
        if skill is None:
            self._send_json({"error": f"skill not found: {skill_id}"}, status=404)
            return
        self._send_json(skill)

    def _handle_cores_sanitize(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        text = str(data.get("text", "")).strip()
        if not text:
            self._send_json({"error": "text is required"}, status=400)
            return
        from .cores.unified_facade import get_cores_bridge
        res = get_cores_bridge().sanitize_text(text)
        self._send_json(res)

    def _handle_cores_multimodal_convert(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        file_path = str(data.get("file_path", "")).strip()
        if not file_path:
            self._send_json({"error": "file_path is required"}, status=400)
            return
        from .cores.unified_facade import get_cores_bridge
        res = get_cores_bridge().ingest_multimodal_asset(file_path)
        self._send_json(res)

    def _handle_cores_prune(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        text = str(data.get("text", "")).strip()
        if not text:
            self._send_json({"error": "text is required"}, status=400)
            return
        from .cores.unified_facade import get_cores_bridge
        res = get_cores_bridge().prune_context(text)
        self._send_json(res)


def _start_parent_watchdog(parent_pid: int, server: ThreadingHTTPServer) -> None:
    """Exit this process when the parent (Tauri) process dies.

    The Tauri backend kills this sidecar on clean window close, but nothing
    fires that path on a hard kill of the app — the orphaned sidecar then holds
    the BGE model's GPU memory until someone notices. psutil.Process pins
    create_time at construction, so a recycled PID is correctly seen as "not my
    parent anymore" (a bare pid_exists() poll would be fooled by PID reuse).
    """
    import os
    import time
    import psutil

    try:
        parent = psutil.Process(parent_pid)
    except (psutil.NoSuchProcess, ValueError):
        parent = None  # already gone (or nonsense pid) — shut down immediately

    def _watch():
        while parent is not None:
            try:
                # is_running() is True for zombies (parent killed but not yet
                # reaped by *its* parent), which is just as dead for our purposes.
                if not parent.is_running() or parent.status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.Error:
                break
            time.sleep(2.0)
        logger.info("parent process %s is gone — shutting down", parent_pid)
        # Graceful where cheap: unblock serve_forever() so the main thread runs
        # server_close() and exits normally. Called from a throwaway thread
        # because shutdown() blocks until the serve loop notices, and the
        # os._exit() backstop below must not depend on it ever returning.
        threading.Thread(target=server.shutdown, daemon=True).start()
        time.sleep(5.0)
        sys.stderr.flush()
        os._exit(0)  # backstop: main thread didn't exit (wedged handler etc.)

    threading.Thread(target=_watch, daemon=True, name="parent-watchdog").start()


# "daemon" when served inside the daemon (serve_in_process), "so_painel" when this process serves only
# the dashboard API (run()), or "primeira_abertura" when no vault is configured yet.
_modo = "so_painel"
_porta_painel: int | None = None


def _instancia() -> dict:
    from . import instancia
    try:
        from .client_tracking import list_connected_clients
        clientes = len(list_connected_clients())
    except Exception:  # noqa: BLE001 - count is advisory; the rest of the snapshot still renders
        clientes = 0
    return instancia.descrever(_cfg, _modo, _porta_painel, clientes, servicos=None)


def _logs(query: dict) -> dict:
    """Read this instance's own log files with secrets covered (including the server token)."""
    from . import erros, registros
    from .config import CONFIG_DIR

    def um(nome: str, padrao: str) -> str:
        return (query.get(nome) or [padrao])[0]

    try:
        linhas = int(um("lines", "200"))
    except ValueError:
        return erros.entrada_invalida("lines must be an integer")
    extras = registros.segredos_do_config(_cfg, _token)
    r = registros.ler(CONFIG_DIR, um("source", "server"), linhas, um("grep", ""), um("level", ""),
                      um("noise", "0") in ("1", "true"), segredos_extras=tuple(extras))
    if "erro" in r:
        return erros.entrada_invalida(r["erro"], sources=sorted(registros.FONTES))
    return {**r, "fontes": sorted(registros.FONTES)}


def _aprovacoes(status: str) -> dict:
    """Read-only view of human approval requests. Approving stays CLI-only because this API uses the MCP token."""
    from . import erros
    from .config import CONFIG_DIR
    from .governanca import Aprovacoes
    from .governanca.aprovacoes import ESTADOS

    if status not in ESTADOS + ("all",):
        return erros.entrada_invalida(f"status must be one of {', '.join(ESTADOS)}, all")
    pedidos = Aprovacoes(CONFIG_DIR / "approvals.json",
                         validade_h=getattr(_cfg, "approval_ttl_hours", 24.0)).listar(status)
    return {"status": status, "count": len(pedidos), "requests": pedidos}


def serve_in_process(cfg, vault, tracker, host: str = "127.0.0.1",
                     port: int = 0) -> ThreadingHTTPServer:
    """Serve these same routes from inside the daemon, on the daemon's objects."""
    global _cfg, _vault, _tracker, _token, _modo, _porta_painel
    _cfg, _vault, _tracker = cfg, vault, tracker
    _token = cfg.ensure_server_token()

    server = ServidorHTTP((host, port), _Handler)
    _modo, _porta_painel = "daemon", server.server_address[1]
    threading.Thread(
        target=server.serve_forever,
        daemon=True,
        name="dashboard-api",
    ).start()
    logger.info("dashboard API listening on http://%s:%d", host, server.server_address[1])
    return server


def run(port: int = 0, host: str = "127.0.0.1", parent_pid: int | None = None) -> None:
    import secrets
    from .config import Config, ConfigIlegivel

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        stream=sys.stderr)

    global _cfg, _vault, _tracker, _token, _modo, _porta_painel
    _cfg = Config.load()
    # Generated here if missing, exactly as the daemon does: the Tauri app reads
    # it back out of config.json after this process prints its port line. If config.json
    # exists but is corrupt JSON, do not overwrite it; keep an ephemeral token so the
    # process stays alive in first-open mode rather than crashing before printing the port.
    try:
        _token = _cfg.ensure_server_token()
    except ConfigIlegivel:
        _token = secrets.token_urlsafe(32)

    from .embeddings import prefer_offline
    prefer_offline(getattr(_cfg, "bge_model", ""))
    primeira = not _cfg.is_configured()
    if primeira:
        sys.stderr.write("delegation-core is not configured: serving the first-open screen only.\n")
    else:
        from .vault import VaultManager
        _vault = VaultManager(_cfg)
        _vault._init()  # blocking: BGE + index ready before serving, once, not per-request

        from .tracker import ProcessTracker
        _tracker = ProcessTracker(_cfg.processes_path, _cfg)

    server = ServidorHTTP((host, port), _Handler)
    actual_port = server.server_address[1]
    _modo, _porta_painel = ("primeira_abertura" if primeira else "so_painel"), actual_port
    if parent_pid is not None:
        _start_parent_watchdog(parent_pid, server)
    # Printed as the first line so a spawning parent (the Tauri sidecar) can
    # read it off stdout to learn which port got assigned when port=0.
    print(f"dashboard_api listening on http://{host}:{actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="delegation-core dashboard API (local sidecar)")
    parser.add_argument("--port", type=int, default=0, help="Port to bind (0 = pick a free one)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--parent-pid", type=int, default=None,
                        help="Exit automatically when this PID dies (passed by the Tauri app)")
    args = parser.parse_args()
    run(port=args.port, host=args.host, parent_pid=args.parent_pid)
