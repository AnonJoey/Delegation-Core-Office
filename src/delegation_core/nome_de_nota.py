"""O nome de uma nota, para toda ferramenta que le ou escreve uma: uma regra so.

Modulo folha (so `erros` e `notes`), para o `vault` poder usar a regra sem
importar o `memoria`, que puxa o historico, que puxa o `vault` de volta (o
ciclo que `tests/test_sem_ciclos_de_import.py` pegou em 09/12/2026). O
`memoria.resolver_unica` continua valendo: e esta mesma funcao.
"""
from __future__ import annotations

from pathlib import Path


def resolver_unica(vault, nota: str) -> tuple[Path | None, dict | None]:
    """A nota, ou um erro. Caminho relativo exato vence; nome parcial so se for unico.

    A regra de toda ferramenta que recebe o nome de uma nota, para ler ou para
    escrever: o caminho relativo ao vault (com ou sem `.md`), o nome exato do
    arquivo, ou uma parte dele que so uma nota tem. Parte que varias notas tem e
    `invalid_input` com os candidatos, nunca a primeira delas, que e o que
    `find_notes_by_stem` devolve primeiro e pode ser outra nota (ate 09/12/2026
    o `vault_update_note` sem `expected_hash` acrescentava texto nela).
    """
    from . import erros
    from .notes import resolve_in_vault
    raiz = Path(vault.cfg.vault)
    caminho = nota if nota.endswith(".md") else (nota + ".md" if "/" in nota else "")
    if caminho:
        p = resolve_in_vault(raiz, caminho)
        if p is not None and p.is_file():
            return p, None
    if "/" in nota:
        # Caminho que nao existe: nenhum nome de arquivo tem barra, a busca por parte nao acharia nada.
        return None, erros.nao_encontrado(f"Note not found: {nota}")
    achadas = vault.find_notes_by_stem(nota.removesuffix(".md"))
    exatas = [a for a in achadas if a.stem.lower() == nota.removesuffix(".md").lower()]
    if len(exatas) == 1:
        return exatas[0], None
    if not achadas:
        return None, erros.nao_encontrado(f"Note not found: {nota}")
    if len(achadas) > 1:
        return None, erros.entrada_invalida(
            f"'{nota}' matches {len(achadas)} notes; pass the vault-relative path",
            candidates=[a.relative_to(raiz).as_posix() for a in achadas[:10]])
    return achadas[0], None
