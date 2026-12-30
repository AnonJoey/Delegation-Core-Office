"""Volta uma nota do vault a uma versao do historico.

Fica fora do `historico_vault` porque grava nota (`notewriter`), e quem grava nota usa o historico: juntos, os dois
fechavam um laco de import.
"""

from __future__ import annotations

from datetime import datetime

from . import historico_vault, raiz_vault
from .notes import gravar_nota, resolve_in_vault
from .notewriter import save_note


def restaurar(vault, rel: str, n: int, versao_id: int = 0) -> dict:
    """Volta a nota `rel` para a versao `n` (1 = a mais nova guardada), ou para a de id `versao_id`.

    A posicao anda quando outra versao entra: entre a lista e o pedido, a foto de hora em hora fazia a `n` ser outra,
    e o texto errado voltava com `status: ok`. O id nao muda.

    Reversivel por construcao: o texto atual e guardado antes, com origem
    "antes de restaurar", entao desfazer uma restauracao e restaurar de novo.
    Uma nota apagada do disco volta a existir no mesmo caminho.
    """
    cfg = vault.cfg
    h = historico_vault.abrir(cfg)
    if h is None:
        return {"error": "historico desligado (historico_enabled=false)"}
    versoes = h.versoes(rel, limite=10_000)
    escolhida = next((v for v in versoes if (v["id"] == versao_id if versao_id else v["n"] == n)), None)
    n = escolhida["n"] if escolhida else n
    texto = h.texto_da(escolhida) if escolhida else None if versao_id else h.texto(rel, n)
    if texto is None:
        return {"error": f"Version {n} of {rel} not found", "versions": len(versoes)}
    dest = resolve_in_vault(cfg.vault, rel)
    if dest is None:
        return {"error": f"Path outside the vault: {rel}"}
    if dest.is_file():
        h.registrar(rel, dest.read_bytes(), origem="antes de restaurar")
        r = save_note(vault, rel, texto)
    else:
        # a pasta da nota volta aqui; a raiz do vault nao (raiz_vault.py)
        if not raiz_vault.presente(cfg.vault):
            return {"error": raiz_vault.mensagem(cfg.vault)}
        dest.parent.mkdir(parents=True, exist_ok=True)
        gravar_nota(dest, texto)
        folder = rel.split("/")[0]
        if vault.index_note(texto, {"title": dest.stem, "path": rel, "folder": folder}):
            vault.stamp_indexed([rel])
        r = {"status": "ok", "path": rel, "bytes": len(texto.encode("utf-8")), "recreated": True}
    if "error" not in r:
        if escolhida:
            r["restored"] = {"id": escolhida["id"], "origin": escolhida["origem"],
                             "saved": datetime.fromtimestamp(escolhida["registrado_em"]).isoformat(timespec="seconds")}
        h.registrar(rel, texto, origem=f"restaurada da versao {n}")
    return r
