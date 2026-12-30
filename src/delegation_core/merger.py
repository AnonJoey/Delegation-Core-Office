"""
merger.py — Near-duplicate note merging.

Extracted from organizer.py in v0.2 so the merge policy is testable and
reusable independently of the main inbox pipeline.

Merge guards (field deployment A):
  _MAX_INCOMING  — documents larger than this are standalone artifacts
  _MAX_TARGET    — notes larger than this refuse incoming merges

Never-merge folders (field deployment B):
  sessions/ and meetings/ are chronological records; merging unrelated entries
  into them caused multiple sessions to pile up into one shared note.

Texto em comum (servidor, 10/12/2026):
  a similaridade do embedding sozinha nao separa duplicata de irma. Ver
  _MIN_TEXTO_EM_COMUM.
"""

import logging
import re

from .notes import gravar_nota, ler_nota_para_gravar, nota_do_indice

logger = logging.getLogger("merger")

_MAX_INCOMING = 32 * 1024    # characters of extracted text
_MAX_TARGET   = 150 * 1024   # bytes of existing note on disk

#: Pastas que nunca recebem merge, mesmo que a config nao as liste. Sao os
#: casos de campo que motivaram a guarda; a config acrescenta, nunca remove.
_NEVER_MERGE_FOLDERS = frozenset({"sessions", "meetings"})

#: Fracao minima das sequencias de 5 palavras do texto que chega que ja estao na
#: nota-alvo. A fusao e para quase-duplicata, e o embedding sozinho nao separa
#: duplicata de irma. Medido em 10/12/2026 numa copia do indice do servidor
#: (bge-m3, 85.610 notas, merge_threshold 0.88):
#:   - 70,8% das notas tem outra nota a 0.88 ou mais; nas amostras de 0.88 a
#:     0.99 a maioria era irma (outro arquivo do mesmo repositorio, outra versao);
#:   - as 3 fusoes registradas no vault juntaram partes diferentes da mesma
#:     transcricao, com 4%, 27% e 3% do texto em comum com o alvo;
#:   - os 11 pares amostrados com similaridade de 0.999 ou mais (duplicatas de
#:     verdade) tinham de 81% a 100% em comum.
#: 0.5 fica entre os dois lados. Limite: irmas com mais da metade do texto igual
#: (de 0.97 a 0.999, 75 de 80 amostras) continuam fundindo, como antes.
_MIN_TEXTO_EM_COMUM = 0.5
_PALAVRA = re.compile(r"\w+")


def _sequencias(texto: str, k: int = 5) -> set:
    palavras = _PALAVRA.findall(texto.lower())
    if len(palavras) < k:
        return {tuple(palavras)} if palavras else set()
    return {tuple(palavras[i:i + k]) for i in range(len(palavras) - k + 1)}


def texto_em_comum(novo: str, existente: str) -> float:
    """Fracao das sequencias de 5 palavras de `novo` que aparecem em `existente` (0 a 1)."""
    seq = _sequencias(novo)
    return len(seq & _sequencias(existente)) / len(seq) if seq else 0.0


def _never_merge(cfg) -> frozenset[str]:
    """As pastas protegidas de merge, minusculas, config mais os padroes.

    Duas coisas estavam erradas aqui e as duas eram silenciosas.

    **Caso.** A comparacao era `folder.split("/")[0] in _NEVER_MERGE_FOLDERS`,
    com o conjunto em minusculas. Esta maquina tem a pasta `Sessions` com
    maiuscula, entao a guarda NAO DISPARAVA: medido em 03/09/2026, nenhuma das
    nove pastas do vault era bloqueada. A guarda existe porque numa instalacao
    de campo o merge empilhou varias sessoes nao relacionadas numa nota so, que
    e o caso da implantacao B citado no topo deste modulo. `vault.py:1553` ja fazia isto
    certo, com um comentario dizendo exatamente que "a vault whose folder is
    'Sessions' would otherwise match nothing here". A licao foi aprendida la e
    nunca chegou aqui.

    **Config ignorada.** `cfg.never_merge_folders` existe, esta documentada em
    config.py e e lida por `vault.py`. Este modulo usava so a constante, entao
    quem configurasse a chave era obedecido no passe de heal e ignorado no
    merge de verdade.

    Uniao e nao substituicao: o default da config e `["sessions"]`, e trocar a
    constante por ela sozinha tiraria `meetings` da protecao sem ninguem pedir.
    """
    da_config = getattr(cfg, "never_merge_folders", None) or ["sessions"]
    return frozenset({f.lower() for f in da_config} | _NEVER_MERGE_FOLDERS)


def try_merge(
    vault_manager,
    hits: list[dict],
    raw_text: str,
    note_content: str,
    folder: str,
    filename: str,
    today: str,
    cobertura: list | None = None,
) -> tuple[bool, str]:
    """Attempt to merge note_content into an existing near-duplicate.

    Returns (merged: bool, target_path: str).
    target_path is the vault-relative path merged into, or "" when not merged.
    What was redacted from the incoming text is appended to `cobertura` when given.

    Merge is skipped when:
      - the root folder, of the incoming file or of the target note, is in _NEVER_MERGE_FOLDERS
      - the target is not a note of this vault (an ingested file is indexed by its absolute path)
      - raw_text exceeds _MAX_INCOMING (this is a standalone artifact)
      - the best matching existing note exceeds _MAX_TARGET
      - less than _MIN_TEXTO_EM_COMUM of the incoming text is already in it
    """
    cfg = vault_manager.cfg
    root_folder = folder.split("/", 1)[0].lower()
    if root_folder in _never_merge(cfg):
        return False, ""

    if len(raw_text) > _MAX_INCOMING:
        return False, ""

    for hit in hits:
        if hit.get("similarity", 0) < cfg.merge_threshold:
            continue
        existing_path = nota_do_indice(cfg.vault, hit.get("path"))
        if existing_path is None:
            continue
        # A guarda acima olha a pasta do arquivo que chega; a nota que recebe tambem pode ser registro cronologico.
        if hit["path"].split("/", 1)[0].lower() in _never_merge(cfg):
            continue
        if existing_path.stat().st_size > _MAX_TARGET:
            logger.debug("Skipping merge into %s — target too large", hit["path"])
            continue

        try:
            existing_text = ler_nota_para_gravar(existing_path)
        except ValueError as e:
            logger.warning("Skipping merge into %s: %s", hit["path"], e)
            continue
        comum = texto_em_comum(raw_text or note_content, existing_text)
        if comum < _MIN_TEXTO_EM_COMUM:
            logger.debug("Skipping merge into %s: %.0f%% of the text in common", hit["path"], 100 * comum)
            continue
        # O texto que chega do `_inbox` passa pela cobertura de segredo antes de entrar na nota, como o
        # texto anexado por `vault_update_note`. So o que chega: a nota que ja existe fica como esta.
        # `proteger` devolve o texto intacto com `redigir_segredos` desligado.
        from .segredos import proteger
        note_content, cobertos = proteger(cfg, note_content)
        if cobertos:
            logger.info("Merge of %s into %s: secrets redacted %s", filename, hit["path"], cobertos)
            if cobertura is not None:
                cobertura.append(cobertos)
        merged = (
            existing_text
            # Hifen: este marcador vai para o CORPO da nota no vault, e a
            # regra de escrita desta casa proibe travessao la.
            + f"\n\n---\n*Merged from `{filename}` - {today}*\n\n"
            + note_content
        )
        gravar_nota(existing_path, merged)
        vault_manager.index_note(
            merged,
            {"title": hit["title"], "path": hit["path"], "folder": hit.get("folder", folder)},
        )
        logger.info("Merged %s → %s", filename, hit["path"])
        return True, hit["path"]

    return False, ""
