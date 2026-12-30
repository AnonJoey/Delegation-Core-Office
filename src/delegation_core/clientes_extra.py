"""Cursor e OpenCode apontando para o daemon: os dois clientes com adaptador no
Paperclip que faltavam em `clients.py`.

Mesmo cuidado do `install_antigravity`: o arquivo pode ter servidores de outras
ferramentas, entao so a nossa entrada e reescrita; JSON invalido e recusado em
vez de sobrescrito; a primeira versao vira `.dc-backup`; a escrita e atomica.

Formatos (documentacao de cada cliente, nao testados contra o cliente rodando):
- Cursor, `~/.cursor/mcp.json`: `mcpServers.<nome> = {url, headers}`.
- OpenCode, `~/.config/opencode/opencode.json`: `mcp.<nome> = {type: "remote",
  url, headers, enabled}`.
"""

from __future__ import annotations

from pathlib import Path

from .clients import SELF, gravar_entrada


def cursor_config() -> Path:
    return Path.home() / ".cursor" / "mcp.json"


def opencode_config() -> Path:
    return Path.home() / ".config" / "opencode" / "opencode.json"


def cursor_entry(cfg) -> dict:
    return {"url": cfg.server_url, "headers": {"Authorization": f"Bearer {cfg.server_token}"}}


def opencode_entry(cfg) -> dict:
    return {"type": "remote", "url": cfg.server_url, "enabled": True,
            "headers": {"Authorization": f"Bearer {cfg.server_token}"}}


def install_cursor(cfg) -> dict:
    return gravar_entrada("cursor", cursor_config(), SELF, cursor_entry(cfg))


def install_opencode(cfg) -> dict:
    return gravar_entrada("opencode", opencode_config(), SELF, opencode_entry(cfg), raiz="mcp")
