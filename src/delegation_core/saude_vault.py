"""Saude do vault: o frontmatter de cada nota, o que falta reparar, o resumo em cache.

Saiu do `vault.py`, como no fork (PR 199 de la, 09/12/2026): com os portes do fork o arquivo
passou do teto do teste de tamanho (1.986 linhas para um teto de 1.900), e esta secao era a maior
parte dele que nao precisa do ChromaDB por dentro. O `VaultManager` continua com os mesmos metodos
(`get_health_summary`, `health_detail`, `get_notes_needing_repair`, `_force_health_recompute`,
`_parse_frontmatter`), que so repassam para ca; quem chama e os testes que trocam esses metodos na
instancia nao mudam. O corpo e o mesmo de antes, com `self` trocado por `vault`.

As funcoes recebem o `VaultManager` como primeiro argumento e chamam os metodos dele pela
instancia (`vault._force_health_recompute()`), nunca por aqui, para que trocar o metodo na instancia
continue valendo. `_load_registry_for_links` fica no `vault.py` e chega aqui como argumento, lido de la na hora da
chamada, pelo mesmo motivo; importar o `vault` daqui faria um ciclo de import.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from .notes import (
    _countable_wikilinks,
    _frontmatter_parses,
    frontmatter_aliases,
    ingested_link_stems,
    ler_nota,
    link_names_for_stem,
    nome_de_link,
    problemas_declarados,
    yaml_unquote_scalar,
)

logger = logging.getLogger("vault")


def _parse_frontmatter(vault, content: str) -> dict:
    """Extract key:value pairs from the first YAML frontmatter block."""
    fm = {}
    if content.startswith("---\n"):
        close = content.find("\n---\n", 4)
        if close != -1:
            for line in content[4:close].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)   # split(1) preserves colons in values
                    fm[k.strip()] = yaml_unquote_scalar(v)
    return fm


def get_health_summary(vault, force: bool = False, carregar_registro=None) -> dict:
    """Scan vault frontmatter for quality issues. Cached 5 min in ~/.delegation_core/vault_health.json."""
    from .config import vault_health_cache
    cache_path = vault_health_cache()
    now = datetime.now().timestamp()

    if not force and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            # Keyed by vault: the cache path is fixed, so without this a
            # second vault — another profile, or a dashboard sidecar pointed
            # elsewhere — is served the first one's numbers for five minutes.
            # Found when two tests over different temp vaults returned
            # identical health: the second never ran.
            same_vault = cached.get("vault_path") == str(vault.cfg.vault)
            if same_vault and now - cached.get("computed_at_ts", 0) < 300:
                cached.pop("computed_at_ts", None)
                cached.pop("vault_path", None)
                return cached
        except Exception:
            pass

    # O vault inteiro fora do ar responde igual a um vault vazio, e nao pode.
    #
    # MEDIDO em 04/09/2026 apontando vault_path para um diretorio que nao
    # existe: total_notes 0, needs_repair 0, truncated 0, orphans 0,
    # broken_links 0, unindexed 0, e NENHUMA ressalva. Quem le heartbeat()
    # conclui que o vault esta saudavel e vazio -- e o mesmo desfecho de um
    # vault de 8.593 notas que acabou de ser desmontado, renomeado, ou que
    # mora num drive que nao subiu.
    #
    # `_unindexed_notes` ja carrega a regra no proprio docstring: "Health
    # must degrade to 'cannot tell' rather than to 'all fine'". Ela valia
    # para o indice ilegivel e nao valia para o vault ausente.
    #
    # So a RAIZ e alarme: uma PASTA configurada que nao existe e normal (um
    # vault que nao usa Tools/ nao tem Tools/), e o passe abaixo ja a pula.
    if not vault.cfg.vault.is_dir():
        motivo = ("does not exist" if not vault.cfg.vault.exists()
                  else "is not a directory")
        resultado = {
            "total_notes": 0, "needs_repair": 0, "truncated": 0,
            "orphans": 0, "generated_notes": 0, "broken_links": 0,
            "unindexed": 0, "malformed_frontmatter": 0,
            "vault_unreadable": f"{vault.cfg.vault} {motivo}",
            "computed_at": datetime.now().isoformat(),
        }
        vault._last_health_detail = {"_vault": str(vault.cfg.vault), **resultado}
        return resultado

    threshold = getattr(vault.cfg, "quality_threshold", 0.50)
    # Compared case-insensitively below: a vault whose folder is "Sessions"
    # would otherwise skip nothing and count every session note as an orphan.
    skip_orphan = {"sessions"}

    # ── Pass 1: read every note once; collect resolution keys + per-note data ──
    # A link resolves against the union of filename stems AND Obsidian
    # frontmatter aliases (v6) - mirroring how Obsidian itself resolves.
    from .extractor import is_dataless, materialize_if_dataless
    resolvable: set[str] = set()      # lowercased stems + aliases
    notes: list[dict] = []
    dataless_notes: list[dict] = []
    for folder in vault.cfg.vault_folders:
        fp = vault.cfg.vault / folder
        if not fp.exists():
            continue
        # rglob (not glob): notes live in subfolders too (e.g.
        # research/Client/…, meetings/…/2024-2025/…). Obsidian resolves links
        # by basename across the whole vault, so a non-recursive scan misses
        # subfolder notes and falsely counts every link to them as broken.
        # Matches ChromaDB's recursive index - note that since v0.12 the
        # comparable figure is get_stats()['indexed_notes'] (distinct notes),
        # not ['indexed_rows'], which counts one row per chunk.
        for f in fp.rglob("*.md"):
            note_stem = f.name[:-3].strip()
            rel = f.relative_to(vault.cfg.vault).as_posix()
            if is_dataless(f) and not materialize_if_dataless(f, timeout=5.0):
                dataless_notes.append({"stem": note_stem, "folder": folder, "rel": rel})
                resolvable.update(link_names_for_stem(note_stem))
                continue
            try:
                content = ler_nota(f)
            except Exception:
                if is_dataless(f):
                    dataless_notes.append({"stem": note_stem, "folder": folder, "rel": rel})
                    resolvable.update(link_names_for_stem(note_stem))
                continue
            # strip only ".md"; dots in the name are part of the note identity.
            # .strip() trailing whitespace so resolution matches _countable_wikilinks,
            # which strips link targets (a few ingested files have trailing-space names).
            resolvable.update(link_names_for_stem(note_stem))
            resolvable.update(nome_de_link(a) for a in frontmatter_aliases(content))
            notes.append({"stem": note_stem, "folder": folder, "content": content,
                          "rel": rel})

    if dataless_notes and vault._initialized and vault.collection is not None:
        try:
            ids_dl = [f"{d['rel']}::chunk_0" for d in dataless_notes] + [d["rel"] for d in dataless_notes]
            got = vault.collection.get(ids=ids_dl, include=["metadatas", "documents"])
            for meta in (got.get("metadatas") or []):
                if isinstance(meta, dict) and meta.get("title"):
                    resolvable.update(link_names_for_stem(str(meta["title"]).strip()))
            for doc in (got.get("documents") or []):
                if isinstance(doc, str):
                    resolvable.update(nome_de_link(a) for a in frontmatter_aliases(doc))
        except Exception:
            pass

    # Obsidian resolves a wikilink against every note in the vault, not just
    # the folders delegation-core manages. Notes do live outside them —
    # MEMORY.md and Vault_Master_Index.md at the root, anything staged in
    # _processed/ — and links to those were being reported broken when they
    # open fine in Obsidian. Widen resolution only; grading above stays scoped
    # to vault_folders, which is what this vault actually curates.
    for f in vault.cfg.vault.rglob("*.md"):
        if any(part.startswith(".") for part in f.relative_to(vault.cfg.vault).parts):
            continue
        resolvable.update(link_names_for_stem(f.name[:-3]))

    # Folder names (and the vault's own name) used as markers, lowercased.
    folder_markers = {f.lower() for f in vault.cfg.vault_folders}
    folder_markers.add(vault.cfg.vault.name.lower())

    # Links para arquivo ingerido de fora do vault nao sao quebrados:
    # apontam para algo que search_vault(scope='external') acha. Saem em
    # balde proprio, como os marcadores de pasta, para a contagem dizer
    # de que tipo e cada link em vez de esconder a diferenca.
    try:
        registro = carregar_registro() if carregar_registro else {}
    except Exception:
        # O registro de OUTRO subsistema corrompido nao derruba a checagem:
        # sem ele, link para fonte ingerida volta a contar como quebrado.
        registro = {}
    ingested = ingested_link_stems(registro)
    total = needs_repair = truncated = orphans = broken_links = 0
    malformed_frontmatter = com_problema = 0
    malformed_notes: list[dict] = []
    problema_notes: list[dict] = []
    # Collected alongside the counts, not by a second pass: the whole point
    # is that the detail and the summary cannot disagree.
    broken: list[dict] = []
    markers: list[dict] = []
    ingested_links: list[dict] = []
    orphan_notes: list[dict] = []
    repair_notes: list[dict] = []
    truncated_notes: list[dict] = []
    linked_to: set[str] = set()       # stems that are the target of a resolvable link

    # ── Pass 2: grade quality + resolve only note-like, non-code wikilinks ──
    for n in notes:
        total += 1
        content = n["content"]
        # Validated with a real YAML parser, because the one this module
        # uses for everything else CANNOT FAIL: `_parse_frontmatter` splits
        # each line on the first colon and keeps going, so a block that no
        # YAML reader can open is graded as a healthy note.
        #
        # Measured on this vault on 2026-09-03: two transcripts whose title
        # carried an unquoted "Caveat:" made the whole block unreadable —
        # title, date and `type: session-transcript` invisible to Obsidian
        # and to every other YAML consumer — while health reported
        # needs_repair 0, truncated 0, broken_links 0. The hook that wrote
        # them has since been fixed to quote the title; nothing ever looked
        # at the notes it had already written.
        #
        # Cost measured before adding it here: 1.013s over 8.596 blocks,
        # 0.118 ms a note, in a pass that already reads all 8.596 files and
        # is cached for five minutes. A cheaper heuristic (an unquoted
        # value containing ": ") would catch those two and miss an
        # unbalanced bracket — a check that cannot see what it claims to.
        if not _frontmatter_parses(content):
            malformed_frontmatter += 1
            malformed_notes.append({"stem": n["stem"], "folder": n["folder"]})
        try:
            fm = vault._parse_frontmatter(content)
            nr = fm.get("needs_review", "").lower() == "true"
            q_str = fm.get("quality_score")
            try:
                q = float(q_str) if q_str is not None else None
            except (ValueError, TypeError):
                logger.debug("Unparseable quality_score %r in %s — treating as needs_repair", q_str, n["stem"])
                q = 0.0
            if nr or (q is not None and q < threshold):
                needs_repair += 1
                repair_notes.append({"stem": n["stem"], "folder": n["folder"],
                                     "reason": "needs_review" if nr else f"quality {q}"})
            if fm.get("truncated", "").lower() == "true":
                truncated += 1
                truncated_notes.append({"stem": n["stem"], "folder": n["folder"]})
            # Balde proprio, e nao somado a needs_repair: as duas notas com
            # `prompt_leak` declaram quality_score 0.7 e needs_review false,
            # ou seja passam por saudaveis pelo criterio existente. Misturar
            # esconderia de que tipo e cada problema, que e a razao pela qual
            # malformed_frontmatter tambem tem balde proprio.
            problemas = problemas_declarados(fm)
            if problemas:
                com_problema += 1
                problema_notes.append({"stem": n["stem"], "folder": n["folder"],
                                       "issues": problemas})
            # Verbatim machine records — graph_build's wiki articles and the
            # SessionEnd hook's raw transcripts — are a different kind of
            # object from a curated note, and both distort these metrics.
            #
            # Deliberately NOT classify_path(): that answers "which graph
            # does this belong to", for search scoping, and knows nothing
            # about session transcripts. This answers "is this a verbatim
            # machine record", which is a wider question. Two definitions
            # because there are two questions — not an oversight to merge.
            n["generated"] = (fm.get("source") == "graph_build"
                              or fm.get("type") == "session-transcript")

            # Orphans: articles cross-link each other with relative markdown
            # links rather than [[wikilinks]], so the pass below saw every one
            # as unreferenced — one mid-sized repo took orphans from 63 to 662.
            #
            # Broken links: both kinds quote text verbatim, so a `[[...]]`
            # inside is a sample and not a link anyone meant to follow. The
            # graphify report contributed a phantom `[[Foo alloc]]`; a
            # transcript of a conversation about linker code contributed
            # `[[stem]]`, `[[target]]`, `[[source_stem]]`, `[[new-note-stem]]`.
            # Neither kind emits real wikilinks, so nothing is lost by
            # skipping them here.
            if n["generated"]:
                continue

            for link in _countable_wikilinks(content):
                key = nome_de_link(link)
                if key in resolvable:
                    if key not in link_names_for_stem(n["stem"]) \
                            and key not in {nome_de_link(x) for x in frontmatter_aliases(content)}:  # nao de si para si
                        linked_to.add(key)
                elif key in folder_markers:
                    # This vault ends notes with `[[reference]] #digest #pdf`
                    # — a categorisation marker naming a folder, not a link
                    # to a note. 12 of the 26 "broken links" were these, and
                    # no note will ever exist to satisfy them.
                    markers.append({"source": n["stem"], "target": link})
                elif key in ingested:
                    ingested_links.append({"source": n["stem"],
                                           "folder": n["folder"],
                                           "target": link})
                else:
                    broken_links += 1
                    broken.append({"source": n["stem"], "folder": n["folder"],
                                   "target": link})
        except Exception:
            pass

    # Orphan = hand-written note nothing links to (a true graph orphan);
    # sessions and generated artifacts excluded.
    generated = 0
    for n in notes:
        if n.get("generated"):
            generated += 1
            continue
        if n["folder"].lower() in skip_orphan:
            continue
        # Pelos nomes que alcancam a nota (com e sem a data, e os aliases), como o `note_links`.
        if not linked_to & (link_names_for_stem(n["stem"])
                            | {nome_de_link(x) for x in frontmatter_aliases(n.get("content") or "")}):
            orphans += 1
            orphan_notes.append({"stem": n["stem"], "folder": n["folder"]})

    unindexed_notes = vault._unindexed_notes(notes)

    result = {
        "total_notes": total,
        "needs_repair": needs_repair,
        "truncated": truncated,
        "orphans": orphans,
        "generated_notes": generated,
        "broken_links": broken_links,
        "unindexed": len(unindexed_notes),
        "dataless": len(dataless_notes),
        "malformed_frontmatter": malformed_frontmatter,
        "com_problema_declarado": com_problema,
        "computed_at": datetime.now().isoformat(),
    }
    vault._last_health_detail = {
        "_vault": str(vault.cfg.vault),
        **result,
        "broken_link_items": broken,
        "orphan_items": orphan_notes,
        "needs_repair_items": repair_notes,
        "truncated_items": truncated_notes,
        "malformed_frontmatter_items": malformed_notes,
        "com_problema_declarado_items": problema_notes,
        "folder_marker_items": markers,
        "ingested_link_items": ingested_links,
        "unindexed_items": unindexed_notes,
        "dataless_items": dataless_notes,
    }
    try:
        cache_path.write_text(
            json.dumps({**result, "computed_at_ts": now,
                    "vault_path": str(vault.cfg.vault)}, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return result


def health_detail(vault, limit: int = 50) -> dict:
    """The findings behind get_health_summary()'s counts, itemised.

    Exists because the summary returns numbers and nothing else, so acting
    on "broken_links: 26" meant writing a throwaway script to enumerate
    them — and a throwaway script re-implements the definitions. Three such
    scripts over two days reported 248, 63 and 5 against true values of 31,
    31 and 0: one used a bare regex instead of `_countable_wikilinks`, one
    built a narrower resolvable set than the health pass uses, one compared
    an unstripped stem against a stripped link target.

    The lists are collected during the same pass that produces the counts,
    not by a second traversal, so the detail cannot drift from the summary.
    `folder_marker_items` are reported separately: they are `[[reference]]`
    style categorisation markers, deliberately not counted as broken, and
    showing them is what stops the next reader from "fixing" them.

    Always recomputed — the summary's five-minute cache holds counts only.
    """
    # Unconditionally, as the docstring above has always promised. Reusing a
    # populated _last_health_detail made this method answer from the first
    # call for the entire life of the process: fix a broken link, ask again,
    # and the same stale list comes back — which reads as "the fix did not
    # work" and sends the reader off to re-fix something already correct.
    # The summary's disk cache does not help either, since a cache hit
    # returns before _last_health_detail is ever refreshed. This is the
    # diagnostic path, not a hot one; it is called to get the truth.
    vault._force_health_recompute()
    detail = vault._last_health_detail
    capped = {"limit": limit}
    # Derived from what the health pass actually produced, not from a
    # hardcoded list of keys. The list was the brittle kind: adding
    # `unindexed_items` to the pass and forgetting to add it here would
    # compute the finding correctly and then drop it on the floor, with
    # nothing failing. Any `*_items` list is capped and counted; every other
    # scalar is copied through. `_vault` stays out — it is the pass's own
    # bookkeeping, not a finding.
    for key, value in detail.items():
        if key == "_vault":
            continue
        if key.endswith("_items") and isinstance(value, list):
            capped[key] = value[:limit]
            capped[f"{key}_total"] = len(value)
        else:
            capped[key] = value
    return capped


def _force_health_recompute(vault) -> None:
    """Run the health pass ignoring the summary cache, to populate detail."""
    from .config import vault_health_cache
    cache = vault_health_cache()
    backup = None
    try:
        if cache.exists():
            backup = cache.read_text(encoding="utf-8")
            cache.unlink()
        vault.get_health_summary()
    finally:
        if backup is not None and not cache.exists():
            try:
                cache.write_text(backup, encoding="utf-8")
            except OSError:
                pass


def get_notes_needing_repair(vault, threshold: float | None = None) -> list[dict]:
    """Return [{path, content, quality_score}] sorted by score ascending (worst first).

    Excludes never_merge_folders (sessions by default) since those are chronological
    records, not synthesis artifacts, and should not be re-synthesized.
    """
    th = threshold if threshold is not None else getattr(vault.cfg, "quality_threshold", 0.50)
    # Lowercased on both sides: a vault whose folder is "Sessions" would
    # otherwise match nothing here and re-synthesize chronological records
    # the docstring above promises to leave alone.
    never_merge = {f.lower() for f in
                   getattr(vault.cfg, "never_merge_folders", ["sessions"])}
    results = []

    for folder in vault.cfg.vault_folders:
        if folder.lower() in never_merge:
            continue
        fp = vault.cfg.vault / folder
        if not fp.exists():
            continue
        # rglob, not glob: same subfolder-visibility fix as reindex_vault/
        # list_notes/get_health_summary — otherwise a note nested one folder
        # down never surfaces for healing even when its quality_score is low.
        for f in fp.rglob("*.md"):
            try:
                content = ler_nota(f)
                fm = vault._parse_frontmatter(content)
                nr = fm.get("needs_review", "").lower() == "true"
                q_str = fm.get("quality_score")
                try:
                    q = float(q_str) if q_str is not None else None
                except (ValueError, TypeError):
                    logger.debug("Unparseable quality_score %r in %s — treating as needs_repair", q_str, f.name)
                    q = 0.0
                if nr or (q is not None and q < th):
                    results.append({
                        "path": f.relative_to(vault.cfg.vault).as_posix(),
                        "content": content,
                        "quality_score": q if q is not None else 0.0,
                    })
            except Exception as e:
                logger.debug("Skipped %s in repair scan: %s", f.name, e)

    results.sort(key=lambda x: x["quality_score"])
    return results
