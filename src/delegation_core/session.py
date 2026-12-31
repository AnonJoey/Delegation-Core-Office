"""
session.py — Session export: write a curated digest to the vault sessions/ folder.

Called by the export_session MCP tool when the user signals end-of-session.
"""

import logging
from datetime import datetime

from .erros import entrada_invalida
from .listas import separar

logger = logging.getLogger("session")


def export(vault, title: str, summary: str, key_decisions: str = "") -> dict:
    """Write a formatted session note to vault sessions/ and index it immediately.

    vault: VaultManager instance
    title: short descriptive name for the session
    summary: 2-4 sentences covering what was discussed, decided, or built
    key_decisions: comma-separated decisions, artifacts created, or next steps
    """
    cfg = vault.cfg
    # As mesmas regras de titulo e de NUL do create_note.
    from .notewriter import _proteger, _sem_a_data_de_hoje, sem_nul
    title = " ".join((title or "").split())
    if not title:
        return entrada_invalida("title is required")
    # Antes do nome do arquivo e do indice, como no create_note.
    title, no_titulo = _proteger(cfg, _sem_a_data_de_hoje(title, datetime.now().strftime("%Y-%m-%d")))
    # Case-insensitive: a vault with a "Sessions" folder must not fall through to
    # vault_folders[0], which silently filed every session digest under Projects/.
    from .config import resolve_folder
    folder = resolve_folder("sessions", cfg.vault_folders) or cfg.vault_folders[0]

    from .notes import criar_nota
    from .vault import compose_note, safe_filename
    from . import raiz_vault
    # A pasta Sessions pode nascer aqui; a raiz do vault nao (raiz_vault.py).
    if not raiz_vault.presente(cfg.vault):
        return {"error": raiz_vault.mensagem(cfg.vault)}
    safe = safe_filename(title)
    date_str = datetime.now().strftime("%Y-%m-%d")
    dest = cfg.vault / folder / f"{date_str}-{safe}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)

    decisions_list = separar(key_decisions)

    lines = [
        f"# {title}",
        f"*{datetime.now().strftime('%Y-%m-%d %H:%M')}*",
        "",
        "## Summary",
        "",
        summary.strip(),
        "",
    ]
    if decisions_list:
        lines += ["## Key decisions / artifacts", ""]
        for d in decisions_list:
            lines.append(f"- {d}")
        lines.append("")

    # compose_note, e nao um bloco de frontmatter montado a mao aqui.
    #
    # safe_filename corta o nome do arquivo em 50 caracteres, e compose_note
    # responde a isso gravando o titulo inteiro em `aliases:`, para que um link
    # escrito com o titulo real resolva. Montando o bloco a mao, export_session
    # nunca recebia esse alias.
    #
    # Medido neste vault em 03/09/2026: DEZ notas de Sessions tem titulo maior
    # que o proprio nome de arquivo e NENHUMA tem alias. A maior delas tem 95
    # caracteres de titulo contra 49 de stem. Todo wikilink escrito com o titulo
    # real dessas notas resolve para nada, e export_session e justamente a
    # ferramenta que o AGENT_GUIDE manda chamar ao fim de toda sessao.
    #
    # `type: session` vai no bloco do chamador porque compose_note preserva o
    # que o autor fornece e so acrescenta o que falta.
    full = sem_nul(compose_note(title, "---\ntype: session\n---\n\n" + "\n".join(lines), date_str))
    full, cobertos = _proteger(cfg, full)
    cobertos = {k: max(cobertos.get(k, 0), no_titulo.get(k, 0)) for k in {**cobertos, **no_titulo}}
    # O nome e tomado na criacao (-2, -3, ... se ja existe): ver notes.criar_nota.
    try:
        dest = criar_nota(dest, full)
    except UnicodeError as e:  # substituto solto, que UTF-8 nao grava: a mesma resposta do write_note
        return entrada_invalida(f"Write failed: {e}")
    except OSError as e:  # disco cheio, pasta sem permissao
        return {"error": f"Write failed: {e}"}
    rel = dest.relative_to(cfg.vault).as_posix()
    # Carimba so em sucesso: ver a nota em notewriter.create_note. Sem isto, o
    # digest de sessao que acabou de ser escrito e reembutido inteiro no
    # proximo reindex incremental, mesmo intocado.
    if vault.index_note(
        full,
        {"title": title, "path": rel, "folder": folder, "type": "session"},
    ):
        vault.stamp_indexed([rel])
    logger.info("Session exported: %s", dest.name)
    r = {"status": "ok", "path": str(dest.name), "folder": folder}
    if cobertos:
        r["secrets_redacted"] = cobertos
    return r
