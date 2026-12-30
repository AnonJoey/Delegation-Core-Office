"""O nome de uma nota, para toda ferramenta que le ou escreve uma: uma regra so.

Modulo folha (so `erros` e `notes`), para o `vault` poder usar a regra sem
importar o `memoria`, que puxa o historico, que puxa o `vault` de volta (o
ciclo que `tests/test_sem_ciclos_de_import.py` pegou em 09/12/2026). O
`memoria.resolver_unica` continua valendo: e esta mesma funcao.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path


def forma(nome: str) -> str:
    """O nome para comparar: sem caixa, e com o acento numa forma so.

    O mesmo "ã" pode estar gravado como um caractere (NFC) ou como letra mais acento (NFD), que e como
    chegam nomes vindos de Mac. Comparados crus, a nota existia e a resposta era "Note not found".
    """
    return unicodedata.normalize("NFC", nome).lower()


def grafia_do_disco(raiz: Path, rel: str) -> str:
    """O caminho relativo com cada parte escrita como a pasta a lista; "" se alguma nao existe.

    Parte igual vence; depois a unica que so difere na forma do acento; depois a que so difere na caixa,
    e essa so quando o proprio disco a aceita (num disco que distingue caixa, sao notas diferentes).
    """
    atual, partes = Path(raiz), []
    for parte in re.split(r"[/\\]", rel) if os.name == "nt" else rel.split("/"):
        if parte in ("", "."):
            continue
        if parte == "..":
            return ""
        try:
            nomes = os.listdir(atual)
        except OSError:
            return ""
        if parte not in nomes:
            nfc = unicodedata.normalize("NFC", parte)
            iguais = [n for n in nomes if unicodedata.normalize("NFC", n) == nfc]
            if not iguais and (atual / parte).exists():
                iguais = [n for n in nomes if forma(n) == forma(parte)]
            if len(iguais) != 1:
                return ""
            parte = iguais[0]
        partes.append(parte)
        atual = atual / parte
    return "/".join(partes)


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
    if not nota.strip().removesuffix(".md").strip():
        # "" esta contido em todo nome: sem esta recusa o pedido vazio (ou so ".md", ou so espacos)
        # casava todas as notas, e num vault de uma nota so resolvia para ela, tambem para escrever.
        return None, erros.entrada_invalida("note name is empty; pass the vault-relative path or the file name")
    raiz = Path(vault.cfg.vault)
    caminho = nota if nota.endswith(".md") else (nota + ".md" if "/" in nota else "")
    if caminho:
        p = resolve_in_vault(raiz, grafia_do_disco(raiz, caminho) or caminho)
        if p is not None and p.is_file():
            # O resolve_in_vault devolve o caminho resolvido; quem chama faz relative_to contra a raiz
            # do config. Com o vault atras de um link simbolico os dois nao casavam (ValueError no
            # vault_update_note por caminho, ate 12/12/2026), entao o caminho volta para baixo da raiz.
            return raiz / p.relative_to(raiz.resolve()), None
    if "/" in nota:
        # Caminho que nao existe: nenhum nome de arquivo tem barra, a busca por parte nao acharia nada.
        return None, erros.nao_encontrado(f"Note not found: {nota}")
    # Uma pasta do config dentro de outra lista a mesma nota duas vezes.
    achadas = list(dict.fromkeys(vault.find_notes_by_stem(nota.removesuffix(".md"))))
    exatas = [a for a in achadas if forma(a.stem) == forma(nota.removesuffix(".md"))]
    if len(exatas) == 1:
        return exatas[0], None
    if not achadas:
        return None, erros.nao_encontrado(f"Note not found: {nota}")
    if len(achadas) > 1:
        return None, erros.entrada_invalida(
            f"'{nota}' matches {len(achadas)} notes; pass the vault-relative path",
            candidates=[a.relative_to(raiz).as_posix() for a in achadas[:10]])
    return achadas[0], None


def achar_por_nome(vault, query: str, limit: int = 30) -> list[dict]:
    """Busca literal pelo titulo ou pelo caminho, sem embeddings nem corte de similaridade.

    search() is semantic and answers "what is about X". It cannot reliably
    answer "open the note called X": searching this vault for the exact
    title of a note written minutes earlier did not return it in the top 3,
    and a one-word title matched at 0.57 against a 0.55 cutoff. Exact recall
    needs literal matching, so this walks filenames instead.

    Ranked: exact stem, then prefix, then substring in the stem, then
    anywhere in the path. Inside each rank, a match at the start of a word
    comes before one in the middle of a word: "GSS" found 40 generated
    graph articles ("settingsstore" has "gss" inside) before the notes
    named "GSS em 11-12" (12/12/2026). match_rank keeps its four values.

    After the exact names, every note written by hand comes before every
    generated graph article (`notes.classificar_caminho`), whatever their
    ranks. 12/12/2026, on a server vault where 78.055 of 81.560 files are
    generated: of the 44 queries agents had sent, 5 left hand-written notes
    out of the first 10 (33 in all); "ClickUp" matched 14 notes and the first
    came 11th, "migra" matched 20 and the first came 397th. With this order,
    none. An exact name stays on top even when generated; none of the 44 was one.

    Saiu do `vault.py` em 12/12/2026, quando o desempate por comeco de palavra
    passava o teto de tamanho dele (`test_notes_module.py`).
    """
    from .notes import classificar_caminho, safe_filename
    q = forma((query or "").strip())
    if not q:
        return []
    # O nome do arquivo de um titulo troca `/`, `:` e outros por `_`: quem copia o titulo da nota tem que acha-la.
    # So com letra ou numero: "?" virava "_", que esta em muitos nomes, e "..." virava o "untitled" de reserva.
    nomes = tuple({q, *(forma(safe_filename(" ".join(query.split()), antigo=a)) for a in (True, False))}
                  if any(c.isalnum() for c in q) else {q})
    # Lookbehind "nao precedido por letra ou digito": "_" e "-" contam como separador.
    no_comeco = re.compile(r"(?<![^\W_])" + re.escape(q)).search if q[0].isalnum() else None
    scored, corte = [], len(str(vault.cfg.vault).rstrip("/\\")) + 1  # por fatia: relative_to custava 1,6 s em 81.549 notas
    for folder in vault.cfg.vault_folders:
        root = vault.cfg.vault / folder
        if not root.exists():
            continue
        for f in root.rglob("*.md"):
            stem, rel = f.name[:-3].lower(), str(f)[corte:].replace(os.sep, "/")
            na_forma = rel
            if not rel.isascii():
                stem, na_forma = forma(f.name[:-3]), forma(rel)
            if stem in nomes:
                rank = 0
            elif stem.startswith(nomes):
                rank = 1
            elif any(x in stem for x in nomes):
                rank = 2
            elif q in na_forma.lower():
                rank = 3
            else:
                continue
            meio = 0
            if rank >= 2 and no_comeco is not None:
                meio = 0 if no_comeco(stem if rank == 2 else na_forma.lower()) else 1
            gerado = rank > 0 and classificar_caminho(rel)[0] == "generated"
            scored.append((rank > 0, gerado, rank, meio, len(stem), rel, f))
    scored.sort(key=lambda t: t[:6])
    return [dict(vault._note_row(t[6]), match_rank=t[2]) for t in scored[:limit]]
