"""
clients.py: point MCP clients at the HTTP daemon.

v0.11 replaced stdio with a single HTTP daemon, and that is a breaking change for
every client already configured: a `{"command": ..., "args": ["run"]}` entry now
spawns a *second* server that will fight the daemon for the port, the ChromaDB
index, and the GPU. There is no version of "it keeps working by accident", so the
migration is explicit and this module is what performs it.

Three clients are handled directly because they are the ones on this machine.
Everything else is covered by `entry_summary()`, which just describes the URL and
token so a user can paste them wherever their client wants them.

Claude Code (~/.claude.json, JSON):

    "delegation-core": {
      "type": "http",
      "url": "http://127.0.0.1:8797/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }

Codex (~/.codex/config.toml, TOML):

    [mcp_servers.delegation-core]
    url = "http://127.0.0.1:8797/mcp"
    bearer_token_env_var = "DELEGATION_CORE_TOKEN"

Codex reads the secret from an environment variable rather than the config file,
so migrating it also means telling the user to export DELEGATION_CORE_TOKEN. That
is Codex's design, not a choice made here.

Antigravity / Gemini CLI (~/.gemini/config/mcp_config.json, JSON):

    "delegation-core": {
      "serverUrl": "http://127.0.0.1:8797/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }

The key is `serverUrl`, not `url`: Antigravity's own embedded documentation
describes exactly two transports, stdio (`command`/`args`/`env`) and remote
(`serverUrl`), and calls the remote one SSE. This daemon serves streamable HTTP
at the same path, which most current clients accept under that field; whether
this one does is a question for a live connection, not for this docstring.
"""

from __future__ import annotations

import json
import logging
import platform
import shutil
import sys
import tomllib
from pathlib import Path

from .config import Config
from .arquivos_json import ArquivoIlegivel
from . import windows
from .windows import SELF, _atomic_write, read_client_config, texto_json, write_client_config

logger = logging.getLogger("clients")

CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
CODEX_HOOKS = Path.home() / ".codex" / "hooks.json"

#: Antigravity (the `agy` CLI) and the Gemini CLI share this file. Its own docs
#: call it the "Global Configuration", applying to all sessions.
ANTIGRAVITY_CONFIG = Path.home() / ".gemini" / "config" / "mcp_config.json"


def _pasta_do_claude_da_store() -> Path | None:
    """A pasta de configuracao do Claude Desktop instalado pela Microsoft Store.

    O app da Store e um pacote MSIX, e o Windows redireciona o `AppData/Roaming`
    dele para `AppData/Local/Packages/Claude_<id>/LocalCache/Roaming`. Um
    processo de fora do pacote, como este, grava no Roaming de verdade, que o app
    nao le enquanto a copia redirecionada existir. Medido em 23/11/2026: o
    `clients --claude-desktop` respondia `already-configured` sobre o Roaming, o
    Desktop carregava os outros servidores e nao o delegation-core.

    `LocalCache/Roaming/Claude` so existe depois que o app rodou uma vez; antes
    disso o Roaming normal continua sendo o caminho.
    """
    pacotes = Path.home() / "AppData" / "Local" / "Packages"
    for pacote in sorted(pacotes.glob("Claude_*")):
        pasta = pacote / "LocalCache" / "Roaming" / "Claude"
        if pasta.is_dir():
            return pasta
    return None


def claude_desktop_config_path() -> Path:
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    elif system == "Windows":
        da_store = _pasta_do_claude_da_store()
        if da_store is not None:
            return da_store / "claude_desktop_config.json"
        return Path.home() / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    else:
        return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"

#: Codex looks the bearer token up in the environment under this name.
CODEX_TOKEN_ENV_VAR = "DELEGATION_CORE_TOKEN"


def claude_code_entry(cfg: Config) -> dict:
    """The ~/.claude.json mcpServers value pointing at the daemon."""
    return {
        "type": "http",
        "url": cfg.server_url,
        "headers": {"Authorization": f"Bearer {cfg.server_token}"},
    }


def claude_desktop_entry(cfg: Config) -> dict:
    """The claude_desktop_config.json value. stdio, and never a URL.

    Its own function instead of reusing `claude_code_entry`, which is the
    mistake this replaces: the two files look alike and validate differently.
    `~/.claude.json` accepts `type: http`; `claude_desktop_config.json` does
    not, and an entry carrying `url` there makes Desktop rewrite the file on
    startup and drop the whole `mcpServers` section plus some `preferences`
    keys, with no error. So the wrong shape here does not just fail to connect,
    it can delete every other MCP server the user had configured.

    stdio, but NOT `{"command": ..., "args": ["run"]}`: that starts a second
    daemon fighting the first for the port, the index and the GPU. `mcp-stdio`
    is the bridge in stdio_bridge.py, which opens nothing and forwards every
    call to the one daemon.
    """
    from . import service
    return {"command": service._executable(), "args": ["mcp-stdio"]}


def codex_block(cfg: Config) -> str:
    """The ~/.codex/config.toml table pointing at the daemon."""
    return (
        f"\n[mcp_servers.{SELF}]\n"
        f'url = "{cfg.server_url}"\n'
        f'bearer_token_env_var = "{CODEX_TOKEN_ENV_VAR}"\n'
        f"startup_timeout_sec = 30\n"
        f"tool_timeout_sec = 120\n"
    )


def antigravity_entry(cfg: Config) -> dict:
    """The ~/.gemini/config/mcp_config.json mcpServers value for the daemon."""
    return {
        "serverUrl": cfg.server_url,
        "headers": {"Authorization": f"Bearer {cfg.server_token}"},
    }


def gravar_entrada(cliente: str, path: Path, nome: str, entrada: dict, raiz: str = "mcpServers") -> dict:
    """Poe so a nossa entrada em `path`. O arquivo que nao se entende fica como esta, com `status: error`.

    Os outros servidores do arquivo sao do usuario. A primeira versao vira `.dc-backup`, a escrita e atomica, um atalho
    continua atalho, e o arquivo com o nosso token so o dono le (saia 0644 ate 30/12/2026).
    """
    r = {"client": cliente, "path": str(path)}
    dados, erro = _ler_settings(path)
    if erro:
        return {**r, "status": "error", "detail": erro}
    servidores = dados.setdefault(raiz, {})
    if not isinstance(servidores, dict):
        return {**r, "status": "error", "detail": f"{raiz} is not an object, not touching it"}
    antes = servidores.get(nome)
    servidores[nome] = entrada
    # Antes de gravar: a copia e a troca levam o modo do arquivo, e o token nao fica legivel nem por um instante.
    if any(isinstance(s, dict) and "headers" in s for s in servidores.values()):
        _so_o_dono(path)
    if antes != entrada and (erro := _gravar_settings(path, dados)):
        return {**r, "status": "error", "detail": erro}
    return {**r, "status": "already-configured" if antes == entrada else "updated" if antes else "installed",
            "replaced": antes}


def _so_o_dono(path: Path) -> None:
    """O arquivo com token e a copia dele: a `.dc-backup` de um arquivo 0644 ficava 0644, com o token (30/12/2026)."""
    for p in (path, path.with_suffix(".json.dc-backup")):
        try:
            if p.exists():
                p.chmod(p.stat().st_mode & 0o700)
        except OSError as e:
            logger.warning("could not restrict %s to its owner: %s", p, e)


def install_antigravity(cfg: Config) -> dict:
    """Point Antigravity / the Gemini CLI at the daemon. The file ships empty (0 bytes): that is "no servers yet"."""
    return gravar_entrada("antigravity", ANTIGRAVITY_CONFIG, SELF, antigravity_entry(cfg))


def install_claude_desktop(cfg: Config, target_path: Path | None = None) -> dict:
    """Point Claude Desktop at the HTTP daemon in claude_desktop_config.json."""
    r = gravar_entrada("claude-desktop", target_path or claude_desktop_config_path(), SELF, claude_desktop_entry(cfg))
    if r["status"] in ("installed", "updated"):
        # Writing the right entry IS the repair: the dangerous one is the value
        # being replaced. Reported so the user learns their file was at risk, and
        # so a support conversation has something concrete to point at.
        r["repaired_unsafe_url_entry"] = isinstance(r["replaced"], dict) and "url" in r["replaced"]
    return r


def _na_config_do_claude_code(nome: str, entrada: dict) -> dict:
    """Uma entrada em ~/.claude.json, por windows.write_client_config: copia da primeira versao, troca atomica, e a
    chave `projects` intocada."""
    r = {"client": "claude-code", "path": str(Path.home() / ".claude.json")}
    try:
        client_cfg = read_client_config()
    except ArquivoIlegivel as e:
        return {**r, "status": "error", "detail": str(e)}
    servers = client_cfg.get("mcpServers") or {}
    previous = servers.get(nome)
    if "headers" in entrada:
        _so_o_dono(windows.CLIENT_CONFIG)
    if previous == entrada:
        return {**r, "status": "already-configured"}
    client_cfg["mcpServers"] = {**servers, nome: entrada}
    try:
        write_client_config(client_cfg)
    except OSError as e:
        return {**r, "status": "error", "detail": f"cannot be written ({e})"}
    return {**r, "replaced": previous, "status": "updated"}


def install_claude_code(cfg: Config) -> dict:
    """Rewrite delegation-core's entry in ~/.claude.json to the HTTP form."""
    r = _na_config_do_claude_code(SELF, claude_code_entry(cfg))
    return {**r, "reconnect_required": True} if r["status"] == "updated" else r


def install_codex(cfg: Config) -> dict:
    """Append (or report) delegation-core's table in ~/.codex/config.toml.

    Deliberately append-only and refuses to edit an existing table. There is no
    TOML writer in the stdlib, so rewriting a table in place would mean
    hand-editing text around a parser that only reads: the failure mode is a
    corrupted config for a tool the user relies on. Reporting the block and
    letting them replace it is the honest option. The text is parsed before and
    after: the same table can be written in several ways, and a second one makes
    the file invalid.
    """
    block = codex_block(cfg)
    r = {"client": "codex", "path": str(CODEX_CONFIG), "block": block, "env_var": CODEX_TOKEN_ENV_VAR}
    if not CODEX_CONFIG.exists():
        CODEX_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CODEX_CONFIG.write_text(block.lstrip("\n"), encoding="utf-8")
        return {**r, "status": "created"}

    try:
        existing = CODEX_CONFIG.read_text(encoding="utf-8-sig")
        nosso = (tomllib.loads(existing).get("mcp_servers") or {}).get(SELF)
    except (ValueError, AttributeError) as e:
        return {**r, "status": "error", "detail": f"config.toml cannot be read ({e}), not touching it"}
    if nosso is not None:
        if nosso == tomllib.loads(block)["mcp_servers"][SELF]:
            return {**r, "status": "already_present"}
        return {**r, "status": "already_present",
                "note": ("A [mcp_servers.delegation-core] table already exists. "
                         "Replace it by hand with the block above (this command "
                         "will not rewrite TOML it did not write).")}
    novo = existing.rstrip("\n") + "\n" + block
    try:
        tomllib.loads(novo)
    except ValueError as e:
        return {**r, "status": "error", "detail": f"the block cannot be added at the end of config.toml ({e}), not "
                                                  "touching it. Add it by hand."}

    backup = CODEX_CONFIG.with_suffix(".toml.dc-backup")
    if not backup.exists():
        shutil.copy2(CODEX_CONFIG, backup)
    _atomic_write(CODEX_CONFIG, novo)
    return {**r, "status": "appended"}


def entry_summary(cfg: Config) -> dict:
    """Everything a client needs, for surfaces this module does not write."""
    return {
        "url": cfg.server_url,
        "authorization_header": f"Bearer {cfg.server_token}",
        "token_env_var": CODEX_TOKEN_ENV_VAR,
    }


def chrome_mcp_entry() -> dict:
    """The stdio entry for the open-source MCP Chrome server."""
    executable = shutil.which("mcp-chrome-server") or "npx"
    args = [] if executable != "npx" else ["-y", "@frankorozcogt/mcp-chrome-server"]
    return {
        "command": executable,
        "args": args,
    }


def install_chrome_antigravity(target_path: Path | None = None) -> dict:
    """Register the chrome MCP server into Antigravity / Gemini config."""
    return gravar_entrada("antigravity", target_path or ANTIGRAVITY_CONFIG, "chrome", chrome_mcp_entry())


def install_chrome_claude_code() -> dict:
    """Register the chrome MCP server into Claude Code (~/.claude.json)."""
    r = _na_config_do_claude_code("chrome", chrome_mcp_entry())
    return {**r, "status": "installed"} if r["status"] == "updated" and not r["replaced"] else r



# ── Claude Code session hooks ────────────────────────────────────────────────
#
# Ate a v0.14.0 os hooks eram scripts copiados para ~/.delegation_core/hooks/ e
# registrados a mao, um registro por script. A copia envelhecia sem aviso e o
# fim de sessao abria dois processos. Agora o registro aponta para o comando
# `delegation-core-hook` do proprio venv, um por evento, e e o instalador que o
# escreve.

CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"

#: Eventos registrados e o argumento que cada um passa ao comando.
HOOK_EVENTS = {"SessionStart": "session-start", "SessionEnd": "session-end"}

#: Os scripts copiados de antes, que o registro novo substitui.
LEGACY_HOOK_SCRIPTS = ("session_start_brief.py", "session_export.py", "llama_session_stop.py")


def hook_executable() -> Path:
    """O `delegation-core-hook` do venv que esta rodando agora."""
    import sys
    nome = "delegation-core-hook.exe" if platform.system() == "Windows" else "delegation-core-hook"
    return Path(sys.executable).parent / nome


def _e_nosso(comando: str) -> bool:
    """Registro escrito por nos: o comando novo, ou um dos scripts copiados."""
    c = str(comando).replace("\\", "/")
    return ("delegation-core-hook" in c
            or any(f".delegation_core/hooks/{s}" in c for s in LEGACY_HOOK_SCRIPTS))


def _ler_settings(path: Path) -> tuple[dict | None, str | None]:
    if not path.exists():
        return {}, None
    # utf-8-sig: um BOM no inicio nao faz parte do texto JSON, e quem le pode ignora-lo (RFC 8259,
    # secao 8.1). O PowerShell 5.1 grava UTF-8 com BOM (`Out-File -Encoding utf8`), e com ele o
    # registro dos hooks parava em "not valid JSON" num arquivo valido. A gravacao sai sem BOM.
    try:
        raw = path.read_text(encoding="utf-8-sig").strip()
        dados = json.loads(raw) if raw else {}
    except ValueError:  # JSON quebrado, ou bytes que nao sao UTF-8
        return None, f"{path.name} is not valid JSON, not touching it"
    if not isinstance(dados, dict):
        return None, f"{path.name} is not an object, not touching it"
    return dados, None


def _gravar_settings(path: Path, dados: dict) -> str:
    """O motivo de nao ter gravado, ou "": um atalho para pasta que nao existe, uma pasta sem escrita."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size:
            backup = path.with_suffix(".json.dc-backup")
            if not backup.exists():
                shutil.copy2(path, backup)
        _atomic_write(path, texto_json(dados) + "\n")
    except OSError as e:
        return f"cannot be written ({e})"
    return ""


def _evento_que_nao_e_lista(hooks: dict, eventos) -> str:
    """O aviso, ou "". `list()` de um objeto da so as chaves dele, e a gravacao perdia o resto."""
    tortos = [e for e in eventos if hooks.get(e) and not isinstance(hooks[e], list)]
    return f"hooks.{tortos[0]} is not a list, not touching it" if tortos else ""


def _sem_os_nossos(grupos: list) -> tuple[list, int]:
    """Os grupos de um evento sem os nossos registros. Hooks de outros ficam."""
    restantes, removidos = [], 0
    for grupo in grupos:
        if not isinstance(grupo, dict):
            restantes.append(grupo)
            continue
        hooks = grupo.get("hooks")
        if not isinstance(hooks, list):
            restantes.append(grupo)
            continue
        mantidos = [h for h in hooks
                    if not (isinstance(h, dict) and _e_nosso(h.get("command", "")))]
        removidos += len(hooks) - len(mantidos)
        if mantidos:
            restantes.append(dict(grupo, hooks=mantidos))
    return restantes, removidos


def register_session_hooks(settings_path: Path | None = None,
                           executable: Path | None = None) -> dict:
    """Registra `delegation-core-hook` nos eventos de sessao do Claude Code.

    Troca qualquer registro nosso anterior (o comando ou os scripts copiados),
    preserva os hooks de terceiros e, depois de gravar, apaga as copias antigas
    em ~/.delegation_core/hooks/. Idempotente.
    """
    from .config import CONFIG_DIR

    path = settings_path or CLAUDE_SETTINGS
    exe = executable or hook_executable()
    dados, erro = _ler_settings(path)
    if erro:
        return {"client": "claude-code-hooks", "path": str(path), "status": "error",
                "detail": erro}
    antes = json.dumps(dados, sort_keys=True)
    hooks = dados.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return {"client": "claude-code-hooks", "path": str(path), "status": "error",
                "detail": "hooks is not an object, not touching it"}
    if erro := _evento_que_nao_e_lista(hooks, HOOK_EVENTS):
        return {"client": "claude-code-hooks", "path": str(path), "status": "error", "detail": erro}

    substituidos = 0
    for evento, argumento in HOOK_EVENTS.items():
        grupos, n = _sem_os_nossos(list(hooks.get(evento) or []))
        substituidos += n
        grupos.append({"matcher": "*",
                       "hooks": [{"type": "command", "command": f'"{exe}" {argumento}'}]})
        hooks[evento] = grupos

    if json.dumps(dados, sort_keys=True) != antes:
        if erro := _gravar_settings(path, dados):
            return {"client": "claude-code-hooks", "path": str(path), "status": "error", "detail": erro}
        status = "updated" if substituidos else "installed"
    else:
        status = "already-configured"

    apagadas = []
    pasta = CONFIG_DIR / "hooks"
    for nome in LEGACY_HOOK_SCRIPTS:
        for alvo in (pasta / nome, pasta / nome.replace(".py", ".dist.py")):
            if alvo.is_file():
                alvo.unlink()
                apagadas.append(alvo.name)
    if pasta.is_dir() and not any(p for p in pasta.iterdir() if p.name != "__pycache__"):
        shutil.rmtree(pasta, ignore_errors=True)

    return {"client": "claude-code-hooks", "path": str(path), "status": status,
            "executable": str(exe), "replaced": substituidos,
            "legacy_copies_removed": apagadas}


def unregister_session_hooks(settings_path: Path | None = None) -> dict:
    """Tira os nossos registros de sessao; os de terceiros ficam."""
    path = settings_path or CLAUDE_SETTINGS
    dados, erro = _ler_settings(path)
    if erro:
        return {"client": "claude-code-hooks", "path": str(path), "status": "error",
                "detail": erro}
    hooks = dados.get("hooks")
    if not isinstance(hooks, dict):
        return {"client": "claude-code-hooks", "path": str(path), "status": "absent"}
    removidos = 0
    for evento in [e for e in hooks if isinstance(hooks[e], list)]:
        grupos, n = _sem_os_nossos(list(hooks.get(evento) or []))
        removidos += n
        if grupos:
            hooks[evento] = grupos
        else:
            del hooks[evento]
    if not removidos:
        return {"client": "claude-code-hooks", "path": str(path), "status": "absent"}
    if erro := _gravar_settings(path, dados):
        return {"client": "claude-code-hooks", "path": str(path), "status": "error", "detail": erro}
    return {"client": "claude-code-hooks", "path": str(path), "status": "removed",
            "removed": removidos}


def _e_nosso_codex(comando: str) -> bool:
    """Recognize both the current Codex hooks and the pre-release generic ones.

    Before Codex received its dedicated adapter, this installation wrote the
    Claude-style ``session-start`` and ``session-end`` commands to
    ``~/.codex/hooks.json``.  Those commands are ours, but do not understand
    Codex's lifecycle payload correctly.  Treat them as legacy registrations so
    a post-install replaces them instead of running both handlers.
    """
    comando = str(comando)
    is_delegation_hook = ("delegation-core-hook" in comando
                          or "delegation_core.hooks.entrada" in comando)
    lifecycle_argument = any(argument in comando for argument in (
        "session-start", "session-end", "codex-session-start", "codex-session-end",
    ))
    return is_delegation_hook and lifecycle_argument


def _codex_hook_command(argument: str) -> str:
    """Build a trusted, portable Codex hook command.

    Windows Application Control can allow the virtual-environment interpreter
    while blocking console-script executable shims. Always run the package
    module through the interpreter that installed this package, rather than a
    platform-specific shim. Force UTF-8 because Codex reads hook output from a
    pipe, while a Windows console otherwise may use a legacy code page.
    """
    if platform.system() == "Windows":
        python = str(Path(sys.executable))
        if " " not in python:
            return f"{python} -X utf8 -m delegation_core.hooks.entrada {argument}"
        return (f'cmd.exe /d /s /c ""{python}" -X utf8 -m '
                f'delegation_core.hooks.entrada {argument}"')
    python = str(Path(sys.executable))
    if " " not in python:
        return f"{python} -X utf8 -m delegation_core.hooks.entrada {argument}"
    return f'"{python}" -X utf8 -m delegation_core.hooks.entrada {argument}'


def _codex_hook_groups_without_ours(groups: list) -> tuple[list, int]:
    remaining, removed = [], 0
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            remaining.append(group)
            continue
        kept = [hook for hook in group["hooks"] if not (
            isinstance(hook, dict) and _e_nosso_codex(hook.get("command", "")))]
        removed += len(group["hooks"]) - len(kept)
        if kept:
            remaining.append(dict(group, hooks=kept))
    return remaining, removed


def register_codex_session_hook(hooks_path: Path | None = None) -> dict:
    """Register the small Codex SessionEnd dispatcher without touching TOML.

    Codex discovers ``~/.codex/hooks.json`` independently from config.toml.
    Keeping the hook in its own JSON document avoids hand-editing the user's
    TOML and preserves unrelated hook groups.
    """
    path = hooks_path or CODEX_HOOKS
    data, error = _ler_settings(path)
    if error:
        return {"client": "codex-hooks", "path": str(path), "status": "error", "detail": error}
    before = json.dumps(data, sort_keys=True)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return {"client": "codex-hooks", "path": str(path), "status": "error",
                "detail": "hooks is not an object, not touching it"}
    if error := _evento_que_nao_e_lista(hooks, HOOK_EVENTS):
        return {"client": "codex-hooks", "path": str(path), "status": "error", "detail": error}
    replaced = 0
    for event, argument, timeout in (("SessionStart", "codex-session-start", 30),
                                     ("SessionEnd", "codex-session-end", 3)):
        groups, removed = _codex_hook_groups_without_ours(list(hooks.get(event) or []))
        replaced += removed
        command = _codex_hook_command(argument)
        groups.append({"hooks": [{"type": "command", "command": command, "timeout": timeout}]})
        hooks[event] = groups
    if json.dumps(data, sort_keys=True) != before:
        if error := _gravar_settings(path, data):
            return {"client": "codex-hooks", "path": str(path), "status": "error", "detail": error}
        status = "updated" if replaced else "installed"
    else:
        status = "already-configured"
    # Codex asks for a trust decision when a hook it has not seen is written.
    # Nothing written, nothing to review.
    return {"client": "codex-hooks", "path": str(path), "status": status,
            "replaced": replaced,
            "trust_review_required": status != "already-configured"}


def unregister_codex_session_hook(hooks_path: Path | None = None) -> dict:
    path = hooks_path or CODEX_HOOKS
    data, error = _ler_settings(path)
    if error:
        return {"client": "codex-hooks", "path": str(path), "status": "error", "detail": error}
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return {"client": "codex-hooks", "path": str(path), "status": "absent"}
    removed = 0
    for event in [e for e in HOOK_EVENTS if isinstance(hooks.get(e), list)]:
        groups, count = _codex_hook_groups_without_ours(list(hooks.get(event) or []))
        removed += count
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if not removed:
        return {"client": "codex-hooks", "path": str(path), "status": "absent"}
    if error := _gravar_settings(path, data):
        return {"client": "codex-hooks", "path": str(path), "status": "error", "detail": error}
    return {"client": "codex-hooks", "path": str(path), "status": "removed", "removed": removed}
