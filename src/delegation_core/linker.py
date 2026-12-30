"""
linker.py — Wikilink generation and additive relinking.

Two responsibilities:
  1. wikilinks(): generate `## Related` links from a set of search hits
     (used inline during organizer.run() when filing a new note).
  2. relink_folder(): walk an existing vault subfolder and additively add
     Related wikilinks to notes that don't already have them — useful after
     bulk ingestion or when a topic cluster grows over time.

relink_folder() is strictly additive: it never removes existing wikilinks
or rewrites note bodies, only appends new entries into `## Related`.

Introduced in the field deployment B.
"""

import logging
import re
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from .notes import _CODE_SPAN_RE, _aliases_em_ordem, frontmatter_aliases, yaml_quote_scalar  # noqa: F401  (mora no notes; reexportada)
from .notes import gravar_nota, ler_nota, ler_nota_para_gravar, nota_do_indice

logger = logging.getLogger("linker")

_WIKILINK_RE = re.compile(r"\[\[([^\]\|#]+)(?:#[^\]\|]+)?(?:\|[^\]]+)?\]\]")

# v6 linking redesign — one vocabulary for every generator.
# A link's TARGET is always the filename stem (resolves deterministically, matches
# Obsidian's basename resolution); its DISPLAY is a clean human title (readable in
# the graph/preview). Historically wikilinks() linked by stem while relink_folder()
# linked by title — the two disagreed and produced ~84% broken links on relink.
_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-")
# Drop the ` _ <tail>` staging-truncation artifact (space-underscore-space, added
# when a long source title was cut at the 50-char filename cap). Requires spaces
# around the underscore so plain `_` word separators (Ana_Lima_-_2024) are kept.
_TRUNC_TAIL_RE  = re.compile(r"\s+_\s+\S.*$")


def clean_display(stem: str, title: str | None = None) -> str:
    """Human-readable label for a note: prefer a real frontmatter title, else derive
    one from the filename stem (strip the YYYY-MM-DD- prefix and the ` _ …` tail).
    Sanitizes characters that would break the alias segment of a wikilink."""
    label = (title or "").strip()
    if not label or label.lower() == stem.lower():
        label = _TRUNC_TAIL_RE.sub("", _DATE_PREFIX_RE.sub("", stem)).strip() or stem
    # ] | # would terminate/confuse the [[target|display]] syntax
    return label.replace("]", ")").replace("|", "/").replace("#", "").strip()


def _to_stem(path_or_stem: str) -> str:
    """Filename stem WITHOUT mangling dots inside the name. `Path(...).stem` would
    strip a trailing dotted segment (e.g. `Gathering_Data_pt.02` → `..._pt`), so we
    only drop the directory and a literal `.md` extension."""
    name = Path(path_or_stem).name
    return name[:-3] if name.endswith(".md") else name


def format_link(path_or_stem: str, title: str | None = None) -> str:
    """Build an aliased wikilink `[[stem|Display]]` (or bare `[[stem]]` when the
    display equals the stem). `path_or_stem` may be a vault-relative path or a stem."""
    stem = _to_stem(path_or_stem)
    disp = clean_display(stem, title)
    return f"[[{stem}]]" if disp == stem else f"[[{stem}|{disp}]]"


def wikilinks(hits: list, threshold: float, vault_root) -> str:
    """Return a `- [[stem|Display]]` block for hits that are notes that exist.

    `vault_root` is required, not optional. Without it this function had no way
    to tell a live note from a row left behind by a deleted one, and it is the
    shared helper six call sites use to write links into the user's notes —
    among them the organizer's heal pass and the `_inject_related_links` behind
    `delegation-core note write`.

    Measured on 2026-09-03: deleting a note left its ChromaDB row in place
    (`indexed_notes` 12.955 -> 12.956, and it did not come back down), and
    `search()` returns `meta["path"]` without checking the filesystem. Every
    other consumer of a hit path already guarded — `merger.try_merge` with
    `exists()`, `inject_backlinks` with `exists()`, `relink_folder` against its
    resolvable set — and this one did not, so it wrote `[[link]]` to notes that
    are gone. An optional parameter would have let the next call site forget;
    a required one cannot be forgotten.

    Three shapes are rejected, and each is a real way to get a link that never
    resolves:

    * a path with no file behind it — the stale row this was written for;
    * a hit with no path at all, which used to be linked by its *title*. That
      row is precisely the one that cannot be checked against the disk, so
      linking it is asserting a resolution nobody verified. Same rule as
      `_unindexed_notes`: degrade to "cannot tell", never to "all fine".
    * an absolute path, which is how ingest.py keys externally indexed files.
      `Path(vault) / "/abs/path"` discards the vault root and yields the
      absolute path itself, so a naive `exists()` would approve every ingested
      file. `relink_folder` carries the same guard, with the note that 23
      `[[SKILL]]`-style links were written on a real pass before it existed.
    """
    root = Path(vault_root)
    lines = []
    for h in hits:
        if h.get("similarity", 0) < threshold:
            continue
        rel = h.get("path") or ""
        if not rel or PurePosixPath(rel).is_absolute() or PureWindowsPath(rel).is_absolute():
            continue
        # is_file(), not exists(): a hit whose path names a directory — "Fixes"
        # — passes exists() and is not a note.
        if not (root / rel).is_file():
            continue
        lines.append(f"- {format_link(rel, h.get('title'))}")
    return "\n".join(lines)


def strip_frontmatter(content: str) -> str:
    """Return the body of a note with YAML frontmatter removed."""
    if not content.startswith("---"):
        return content
    m = re.match(r"^---\n.*?\n---\n", content, re.DOTALL)
    return content[m.end():] if m else content


def _alias_item(alias: str) -> str:
    """O alias como item de lista YAML: sem aspas se o YAML o le de volta igual.

    Medido em 04/11/2026: com a regra antiga (aspas so se tiver `:#[]`, sem
    escapar aspas internas), `@x`, `*x`, `!x`, `%x`, `'x`, `>x`, `|x`, `` `x ``
    e `Decisao: servidor "x"` quebravam o frontmatter da nota inteira. Texto que
    o YAML leria como outro tipo (`null`, `true`, `123`) tambem vai entre aspas.
    """
    import yaml
    try:
        if yaml.safe_load(f"- {alias}") == [alias]:
            return alias
    except yaml.YAMLError:
        pass
    return yaml_quote_scalar(alias)


def _alias_block(aliases: list) -> str:
    """Render an `aliases:` YAML block list, quoting values that need it."""
    body = "\n".join(f"  - {_alias_item(a)}" for a in aliases)
    return f"aliases:\n{body}"


def _yaml_abre(bloco: str) -> bool:
    try:
        import yaml
        return isinstance(yaml.safe_load(bloco), dict)
    except Exception:  # noqa: BLE001 - sem PyYAML ou bloco ilegivel
        return False


def ensure_aliases(content: str, new_aliases: list) -> str:
    """Merge entries into the note's `aliases:` frontmatter (creating frontmatter
    if absent). So `[[Human Title]]` resolves in Obsidian even though the file is
    named `YYYY-MM-DD-slug.md`. Never drops existing aliases; idempotent."""
    have = _aliases_em_ordem(content)
    add: list = []
    for a in new_aliases:                            # dedup vs existing AND within add
        a = a.strip()
        if a and a not in have and a not in add:
            add.append(a)
    if not add:
        return content
    merged = list(have) + add                        # existing first, then new

    if content.startswith("---\n") and (close := content.find("\n---\n", 4)) != -1:
        # strip any existing aliases: line + its block, then re-emit merged block
        lines = content[4:close].splitlines()
        # Num frontmatter que nao abre, `have` so tem os itens `- x`: o resto do bloco fica no arquivo, e nao some.
        do_bloco = r"\s|-\s|\]|$" if _yaml_abre(content[4:close]) else r"[^\S\n]*-\s+"
        kept, i = [], 0
        while i < len(lines):
            if re.match(r"^aliases:", lines[i]):
                i += 1
                # ate a proxima chave: lista entre colchetes em varias linhas e linha em branco no meio sao do bloco
                while i < len(lines) and re.match(do_bloco, lines[i]):
                    i += 1
                continue
            kept.append(lines[i]); i += 1
        fm_clean = "\n".join(kept).rstrip()
        new_fm = (fm_clean + "\n" if fm_clean else "") + _alias_block(merged)
        return f"---\n{new_fm}\n---\n{content[close + 5:]}"
    return f"---\n{_alias_block(merged)}\n---\n\n{content}"


def existing_targets(content: str) -> set:
    """Return the set of [[target]] titles already linked in a note."""
    return {m.strip() for m in _WIKILINK_RE.findall(content)}


# O item leva as linhas recuadas logo abaixo dele: o link novo entrava entre o item e o comentario dele.
_RELATED_LIST_RE = re.compile(r"(?:[ \t]*[-*+][ \t][^\n]*(?:\n|\Z)(?:[ \t]+(?!#{1,6}[ \t])[^\s\n][^\n]*(?:\n|\Z))*|[ \t]*\n)*")


def add_related_links(content: str, new_links: list) -> str:
    """Append new_links at the end of the list under `## Related`, creating the section if absent.
    Never removes or reorders existing wikilinks; text after the list stays after it."""
    if not new_links:
        return content
    block = "\n".join(new_links)
    # O exemplo dentro de um bloco de codigo nao e a secao da nota.
    match = re.search(r"\n##+\s*Related\s*\n", _CODE_SPAN_RE.sub(lambda m: " " * len(m.group()), content))
    if match:
        # The block is the heading plus the list and blank lines right below it (the rule of
        # busca_hibrida._RELATED): the new link goes at the end of that list. Until 29/12/2026 it went
        # before the next heading or to the end of the file, after text appended by vault_update_note.
        end = _RELATED_LIST_RE.match(content, match.end()).end()
        cut = len(content[:end].rstrip())
        rest = content[cut:]
        return content[:cut] + "\n" + block + (rest if rest.strip() else "\n")
    return content.rstrip() + "\n\n## Related\n" + block + "\n"


def inject_backlinks(vault_manager, source_stem: str, target_paths: list,
                     source_title: str | None = None) -> int:
    """For each target note, inject a [[source_stem|Title]] backlink if not present.

    Called after a new note is written so the notes it links to also link back.
    Strictly additive — only appends, never removes existing links.
    """
    cfg = vault_manager.cfg
    updated = 0
    for rel_path in target_paths:
        try:
            f = nota_do_indice(cfg.vault, rel_path)
            if f is None:
                continue
            content = ler_nota_para_gravar(f)
            if source_stem in existing_targets(content):
                continue
            updated_content = add_related_links(content, [f"- {format_link(source_stem, source_title)}"])
            if updated_content == content:
                continue
            gravar_nota(f, updated_content)
            vault_manager.index_note(
                updated_content,
                {"title": f.stem, "path": rel_path,
                 "folder": str(Path(rel_path).parent)},
            )
            updated += 1
        except Exception as e:
            logger.warning("inject_backlinks failed for %s: %s", rel_path, e)
    return updated


def relink_folder(
    vault_manager,
    folder: str,
    days: int | None = None,
    min_similarity: float | None = None,
    max_links_per_note: int = 8,
) -> dict:
    """Additively add wikilinks under `## Related` for notes in a vault subfolder.

    For each .md note:
      - Search semantically for related notes above min_similarity
      - Skip self and already-linked targets
      - Append new [[wikilinks]] under ## Related
      - Re-index the updated note

    folder: vault-relative subpath (e.g. 'meetings/Nortex/2026' or 'meetings')
    days: restrict to notes modified within last N days (None = all)
    min_similarity: link threshold; defaults to cfg.search_threshold
    max_links_per_note: cap on new links added per note in this pass
    """
    cfg = vault_manager.cfg
    target = cfg.vault / folder
    if not target.exists() or ".." in Path(folder).parts or Path(folder).is_absolute():
        return {"error": f"Folder not found in vault: {folder}"}

    threshold = min_similarity if min_similarity is not None else cfg.search_threshold
    cutoff = (datetime.now().timestamp() - days * 86400) if days else None

    # Generated articles are excluded, not merely deprioritised: graph_build
    # rewrites its wiki folder wholesale on every rebuild, so a "## Related"
    # block injected here is discarded the next time the graph is built. It is
    # also the bulk of the work — Reference/ holds 3656 generated articles
    # against 59 written by hand, so an unfiltered pass spends its entire run on
    # notes that will not keep the result.
    from .vault import VaultManager

    md_files = []
    for f in target.rglob("*.md"):
        try:
            if cutoff is not None and f.stat().st_mtime < cutoff:
                continue
        except OSError:   # atalho sem alvo (a trava do Emacs, `.#nota.md`) ou nota apagada no meio
            continue
        rel = f.relative_to(cfg.vault).as_posix()
        # `_inbox`, `_processed` e `_dump` guardam originais, nao notas; `.lixeira` guarda o que foi esquecido, que
        # voltava para a busca.
        if rel.startswith("_") or any(p.startswith(".") for p in rel.split("/")):
            continue
        if VaultManager.classify_path(rel)[0] == "generated":
            continue
        md_files.append(f)

    # Resolved once: every path the vault can legitimately link to.
    resolvable_notes = set(vault_manager.resolvable_link_targets().values())

    results = {
        "folder": folder,
        "processed": 0,
        "updated": 0,
        "links_added": 0,
        "errors": [],
        "skipped": [],
    }

    for f in md_files:
        try:
            content = ler_nota(f)
            results["processed"] += 1

            body = strip_frontmatter(content).strip()
            if not body:
                results["skipped"].append(f"{f.name}: empty body")
                continue

            self_path = f.relative_to(cfg.vault).as_posix()
            already_linked = existing_targets(content)

            # scope='notes': this relinks the user's own writing to itself. An
            # unscoped search on a vault holding 3692 generated code-graph
            # articles against 187 hand-written notes links a note about GPU
            # memory to TestVisionCpuBurstCap and hermes-agent: managed_uv.py —
            # observed directly on the first real run, which added 24 such links
            # to 9 notes before they were removed again.
            hits = vault_manager.search(body[:800], limit=max_links_per_note + 3,
                                        scope="notes")
            new_links = []
            new_link_paths = []
            for h in hits:
                path = h.get("path")
                if not path or path == self_path:
                    continue
                # A hit must be a note this vault can actually resolve. Externally
                # ingested files are indexed by absolute source path and carry no
                # kind marker, so they can survive a scoped search and then be
                # written as [[SKILL]] or [[Start here]] — a link to a file that
                # is not in the vault and never resolves. 23 such links were
                # added on a real pass before this guard existed.
                if (cfg.vault / path) not in resolvable_notes:
                    continue
                if h.get("similarity", 0) < threshold:
                    continue
                stem = Path(path).stem      # dedup + link by stem, not title (v6)
                if stem in already_linked:
                    continue
                new_links.append(f"- {format_link(path, h.get('title'))} _(sim: {h['similarity']:.2f})_")
                new_link_paths.append(path)
                already_linked.add(stem)
                if len(new_links) >= max_links_per_note:
                    break

            if not new_links:
                continue

            # Read again after the search, as in post_write_links: writing the copy from before it erased
            # what entered the note during the search. A link the note gained meanwhile is not added twice.
            atual = ler_nota_para_gravar(f)
            if atual != content:
                ja = existing_targets(atual)
                pares = [(lk, cm) for lk, cm in zip(new_links, new_link_paths) if Path(cm).stem not in ja]
                new_links = [lk for lk, _ in pares]
                new_link_paths = [cm for _, cm in pares]
            updated = add_related_links(atual, new_links)
            if updated == atual:
                continue

            gravar_nota(f, updated)
            vault_manager.index_note(updated, {
                "title": f.stem,
                "path": self_path,
                "folder": f.parent.relative_to(cfg.vault).as_posix(),
            })
            results["updated"] += 1
            results["links_added"] += len(new_links)

            # Bidirectional: inject backlinks into each note we just linked to
            inject_backlinks(vault_manager, f.stem, new_link_paths)

        except Exception as e:
            logger.warning("relink failed for %s: %s", f.name, e)
            results["errors"].append(f"{f.name}: {e}")

    return results
