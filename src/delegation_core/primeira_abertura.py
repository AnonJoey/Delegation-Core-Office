"""First-open setup flow for the desktop app: choose or create the vault from the dashboard.

Without config.json on a fresh machine, both `delegation-core run` and `dashboard_api` used to
exit immediately asking for the interactive terminal wizard (`delegation-core setup`), so the
desktop app could not open.

This module configures the minimum needed for the instance to start: the vault folder (using the
same rules as `wizard._step_vault` and `wizard._step_index_location`) and `agent` engine mode so
no local LLM download is forced on first launch. The search model downloads on the first daemon
start. An already configured instance cannot be overwritten through this flow.
"""

from __future__ import annotations

from pathlib import Path

from . import erros

#: Shown as a suggestion in the UI input, never written without user confirmation.
PASTA_SUGERIDA = ("Documents", "Delegation Core")


def estado(cfg, *, em_primeira_abertura: bool = False) -> dict:
    """Return what the first-open screen needs to render."""
    configured = bool(cfg.is_configured())
    return {
        "configured": configured,
        "restart_required": bool(em_primeira_abertura and configured),
        "vault_path": cfg.vault_path or "",
        "suggested_vault": str(Path.home().joinpath(*PASTA_SUGERIDA)),
        "engine_mode": cfg.engine_mode,
        "config_unreadable": bool(getattr(cfg, "_ilegivel", "")),
    }


def configurar(cfg, caminho: str) -> dict:
    """Point to the vault, create folders if empty, and save config. Refuses if already configured."""
    from .config import caminho_local_do_indice, em_pasta_sincronizada
    from .wizard import PASTAS_PADRAO, _conflicts_with_config_dir

    if getattr(cfg, "_ilegivel", ""):
        return erros.entrada_invalida(
            f"config.json exists but could not be read ({cfg._ilegivel}); fix or move it before setting a vault")
    if cfg.is_configured():
        return erros.entrada_invalida(
            f"this instance already has a vault ({cfg.vault_path}); the first-open step does not change it")
    bruto = str(caminho or "").strip()
    if not bruto:
        return erros.entrada_invalida("vault_path is empty")
    pasta = Path(bruto).expanduser()
    if not pasta.is_absolute():
        return erros.entrada_invalida("vault_path must be a full path, like ~/Documents/Vault")
    try:
        pasta = pasta.resolve()
    except OSError as exc:
        return erros.entrada_invalida(f"invalid vault_path: {exc}")
    if _conflicts_with_config_dir(pasta):
        return erros.entrada_invalida(
            "the vault cannot live inside the app's own settings folder (.delegation_core)")
    if pasta.exists() and not pasta.is_dir():
        return erros.entrada_invalida(f"{pasta} is a file, not a folder")

    criada = not pasta.exists()
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        existentes = sorted(d.name for d in pasta.iterdir() if d.is_dir() and not d.name.startswith((".", "_")))
        if existentes:
            pastas = existentes
        else:
            pastas = list(PASTAS_PADRAO)
            for nome in pastas:
                (pasta / nome).mkdir(exist_ok=True)
    except OSError as exc:
        return erros.entrada_invalida(f"could not prepare vault folder {pasta}: {exc}")

    cfg.vault_path = str(pasta)
    cfg.vault_folders = pastas
    if not str(cfg.index_path or "").strip() and em_pasta_sincronizada(pasta):
        # Keep the SQLite index outside cloud-synced folders so sync clients do not corrupt it.
        cfg.index_path = str(caminho_local_do_indice())
    cfg.engine_mode = "agent"
    cfg.llama_model = ""
    cfg.llama_binary = ""
    # So o que esta tela decide: o objeto pode ser mais velho que o arquivo (um token criado no meio sumia).
    cfg.save_changed(["vault_path", "vault_folders", "index_path", "engine_mode", "llama_model", "llama_binary"])
    return {
        "configured": bool(cfg.is_configured()),
        "vault_path": cfg.vault_path,
        "created": criada,
        "folders": pastas,
        "index_path": cfg.index_path or "",
        "engine_mode": cfg.engine_mode,
        "next": "Close the app and open it again: it starts the instance with this vault. The search model "
                "downloads on that first start.",
    }
