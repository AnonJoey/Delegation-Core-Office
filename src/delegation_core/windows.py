"""
windows.py — MCP window and workspace management.

delegation-core does **not** connect to other MCP servers, does not proxy their
tools, and does not route calls between them. It is an auxiliary to the LLM, and
every interaction is performed by the LLM through its own client.

What this module does is curate *which servers the client has mounted*, using the
model Obsidian uses for its panes (see `.obsidian/workspace.json`): a `leaf` is one
mounted thing, `tabs` stack several with one active, and a saved workspace restores
a whole arrangement by name.

The property worth borrowing is that a leaf in a background tab **exists but is not
rendered**. Translated to MCP: a server that is registered but not in the active
workspace is configured and dormant — its tool schemas cost no context. That, not
routing, is what makes "thirty MCP connections" manageable.

Mechanism: the client's mounted set lives in ~/.claude.json under `mcpServers`.
Opening and closing windows rewrites that key; the change takes effect when the
client reconnects. There is deliberately no runtime path — switching workspaces is
an explicit act, not something that happens underneath a running session.

Two invariants, both enforced here rather than left to callers:
  1. delegation-core is never removed from the client config. Removing it would
     sever the very channel these tools are called through.
  2. Entries this module does not manage are preserved untouched. The file belongs
     to the client, not to delegation-core — every write is surgical.
"""

import functools
import json
import logging
import os
import secrets
import shutil
from pathlib import Path
from .arquivos_json import ArquivoIlegivel, ler_json_para_gravar, substituir

logger = logging.getLogger("windows")

SELF = "delegation-core"
CLIENT_CONFIG = Path.home() / ".claude.json"
REGISTRY = Path.home() / ".delegation_core" / "mcp_workspaces.json"


#: Servidores que o delegation-core sabe montar sem que o usuario os tenha
#: configurado antes. `open_window` usa a definicao daqui quando o nome nao
#: esta no registro; montado uma vez, ele entra no registro como qualquer outro.
#: O REA (morluto/rea), montado por npx na versao fixada. rea_ponte.py importa daqui.
REA_PACOTE = "rea-agents@3.2.1"
REA_JANELA = {"command": "npx", "args": ["-y", REA_PACOTE, "mcp"]}


def _catalogo() -> dict:
    return {"rea": {"spec": REA_JANELA,
                    "description": "REA: reverse engineering MCP (apps, binaries, Electron, .NET, web). "
                                   "Needs Node ^22.19 or >=24.11; npx downloads it on first use."}}


def _empty_registry() -> dict:
    return {"servers": {}, "workspaces": {}, "active": None}


def load_registry(para_gravar: bool = False) -> dict:
    """Catalogue of known servers and named workspaces. A corrupt file reads as empty, so a broken
    registry does not take the read-only tools down with it.

    With `para_gravar` it raises `ArquivoIlegivel` instead: the caller writes the registry back, and
    writing the empty one erased the definition of every closed window, which lives nowhere else
    (30/12/2026)."""
    base = _empty_registry()
    try:
        data = ler_json_para_gravar(REGISTRY)
    except ArquivoIlegivel as e:
        if para_gravar:
            raise
        logger.warning("registry unreadable: %s", e)
        return base
    base.update({k: v for k, v in data.items() if k in base})
    return base


def _recusa_registro_ilegivel(f):
    """The error message in the answer, instead of a change over a registry that could not be read."""
    @functools.wraps(f)
    def g(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except ArquivoIlegivel as e:
            return {"error": str(e)}
    return g


def save_registry(reg: dict) -> None:
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(REGISTRY, json.dumps(reg, indent=2, ensure_ascii=False))


def texto_json(dados) -> str:
    """O JSON com o acento legivel. Meio emoji (`\\ud83d` sozinho) e JSON valido e nao cabe em UTF-8: ai sai com escape."""
    texto = json.dumps(dados, indent=2, ensure_ascii=False)
    try:
        texto.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(dados, indent=2)
    return texto


def _atomic_write(path: Path, text: str) -> None:
    """Write via a sibling temp file then rename. A partial write to ~/.claude.json
    would leave the client unable to start, so this is not optional.

    Both files hold the tokens of the MCP servers: a new one is readable only by its owner, and an
    existing one keeps its mode (0600 became 0644 here). A symlink stays a symlink: the file it points
    at is the one replaced."""
    path = Path(os.path.realpath(path))
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
            fh.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
        substituir(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_client_config() -> dict:
    """The client's file, or {} when there is none. Raises `ArquivoIlegivel` for one that cannot be read or does not
    have the expected shape: it is written back whole, and it holds the client's whole state."""
    cfg = ler_json_para_gravar(CLIENT_CONFIG)
    if not isinstance(cfg.get("mcpServers") or {}, dict):
        raise ArquivoIlegivel(f"mcpServers in {CLIENT_CONFIG} is not an object; nothing was written. Fix the file, "
                              "then try again.")
    return cfg


def write_client_config(cfg: dict) -> None:
    """Persist the client config, keeping a one-shot backup the first time."""
    backup = CLIENT_CONFIG.with_suffix(".json.dc-backup")
    if CLIENT_CONFIG.exists() and not backup.exists():
        shutil.copy2(CLIENT_CONFIG, backup)
    _atomic_write(CLIENT_CONFIG, texto_json(cfg))


def _mounted(cfg: dict) -> dict:
    return cfg.get("mcpServers") or {}


def sync_registry_from_client() -> dict:
    """Catalogue whatever the client currently has mounted.

    Without this, closing a window would lose whatever the client needs to reopen
    it. Called before every mutation so a server configured by hand is never
    dropped.

    The spec is stored and restored verbatim, without inspecting its shape — so
    stdio entries ({command, args}) and HTTP entries ({type, url, headers}) both
    round-trip. That matters since v0.11, where delegation-core itself moved to
    HTTP and other servers in a user's config may be either kind.
    """
    reg = load_registry(para_gravar=True)
    antes = dict(reg["servers"])
    for name, spec in _mounted(read_client_config()).items():
        if name != SELF:
            reg["servers"][name] = spec
    if reg["servers"] != antes or not REGISTRY.exists():
        save_registry(reg)
    return reg


@_recusa_registro_ilegivel
def list_windows() -> dict:
    """Registered servers, which are currently mounted, and the active workspace."""
    aviso = {}
    try:
        reg = sync_registry_from_client()
    except ArquivoIlegivel as e:
        reg, aviso = _empty_registry(), {"registry_error": str(e)}
    mounted = set(_mounted(read_client_config()))
    known = set(reg["servers"]) | mounted
    windows = [
        {"name": n, "mounted": n in mounted, "managed": n != SELF}
        for n in sorted(known)
    ]
    for n, item in sorted(_catalogo().items()):
        if n not in known:
            windows.append({"name": n, "mounted": False, "managed": True, "source": "catalog",
                            "description": item["description"]})
    return {
        "windows": windows,
        "active_workspace": reg.get("active"),
        "workspaces": sorted(reg["workspaces"]),
        "note": "Changes to mounted windows take effect when the client reconnects.",
        **aviso,
    }


@_recusa_registro_ilegivel
def open_window(name: str) -> dict:
    """Mount a registered server into the client config."""
    reg = sync_registry_from_client()
    if name == SELF:
        return {"error": f"'{SELF}' is always mounted and is not managed as a window."}
    spec = reg["servers"].get(name) or (_catalogo().get(name) or {}).get("spec")
    if not spec:
        return {"error": f"Unknown server '{name}'. Known: {sorted(set(reg['servers']) | set(_catalogo()))}"}

    cfg = read_client_config()
    servers = dict(_mounted(cfg))
    if name in servers:
        return {"status": "already_open", "window": name}
    servers[name] = spec
    cfg["mcpServers"] = servers
    write_client_config(cfg)
    return {"status": "opened", "window": name, "reconnect_required": True}


@_recusa_registro_ilegivel
def close_window(name: str) -> dict:
    """Unmount a server, keeping its definition in the registry so it can return."""
    if name == SELF:
        return {"error": f"Refusing to close '{SELF}' — it is the channel these tools arrive on."}
    reg = sync_registry_from_client()

    cfg = read_client_config()
    servers = dict(_mounted(cfg))
    if name not in servers:
        return {"status": "already_closed", "window": name}
    reg["servers"][name] = servers.pop(name)   # remember before removing
    save_registry(reg)
    cfg["mcpServers"] = servers
    write_client_config(cfg)
    return {"status": "closed", "window": name, "reconnect_required": True}


def list_workspaces() -> dict:
    reg = load_registry()
    return {
        "workspaces": {n: sorted(m) for n, m in reg["workspaces"].items()},
        "active": reg.get("active"),
    }


@_recusa_registro_ilegivel
def save_workspace(name: str) -> dict:
    """Snapshot the currently mounted set under a name."""
    if not name or not name.strip():
        return {"error": "Workspace name is required."}
    name = name.strip()
    reg = sync_registry_from_client()
    members = sorted(n for n in _mounted(read_client_config()) if n != SELF)
    reg["workspaces"][name] = members
    reg["active"] = name
    save_registry(reg)
    return {"status": "saved", "workspace": name, "windows": members}


@_recusa_registro_ilegivel
def apply_workspace(name: str) -> dict:
    """Make the client's top-level mounted set match a named workspace.

    Servers outside the workspace are unmounted, exactly as applying a saved layout
    in Obsidian closes the panes that layout does not contain. Nothing is lost:
    every mounted server is catalogued before the rewrite, so an unmounted one keeps
    its command/args and can be reopened by name.

    Scope is deliberately narrow. Only the **top-level** `mcpServers` key is
    rewritten — per-project server definitions under `projects` belong to the
    client's own project handling and are never read or modified here.
    """
    reg = sync_registry_from_client()   # catalogue first, so nothing becomes unrecoverable
    if name not in reg["workspaces"]:
        return {"error": f"Unknown workspace '{name}'. Known: {sorted(reg['workspaces'])}"}

    wanted = set(reg["workspaces"][name])
    missing = sorted(w for w in wanted if w not in reg["servers"])
    if missing:
        return {"error": f"Workspace '{name}' references unknown servers: {missing}"}

    cfg = read_client_config()
    current = dict(_mounted(cfg))

    new = {SELF: current[SELF]} if SELF in current else {}
    for n in sorted(wanted):
        new[n] = reg["servers"][n]

    unmounted = sorted(n for n in current if n != SELF and n not in new)

    cfg["mcpServers"] = new
    write_client_config(cfg)
    reg["active"] = name
    save_registry(reg)

    return {
        "status": "applied",
        "workspace": name,
        "mounted": sorted(new),
        "unmounted": unmounted,
        "note": "Unmounted servers keep their definition and can be reopened by name.",
        "reconnect_required": True,
    }
