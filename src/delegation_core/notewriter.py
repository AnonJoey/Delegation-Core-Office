"""notewriter.py — the single path by which a note reaches the vault.

Extracted when the dashboard gained editing. Before that, every write went
through server.py's MCP tools, so the file-write / index / wikilink-injection
sequence lived there as a private helper. Giving the dashboard its own copy
would have created a second write path free to drift from the first — which is
the exact failure this codebase spent a day removing elsewhere (two wikilink
parsers disagreeing, two definitions of "generated", a labeler nothing called).

So both surfaces call these functions instead. `vault` is passed in rather than
read from a module global, because server.py and dashboard_api.py each hold
their own VaultManager.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from .linker import add_related_links, existing_targets, inject_backlinks, wikilinks
from .vault import (
    compose_note,
    resolve_in_vault,
    resolve_vault_folder,
    safe_filename,
    yaml_quote_scalar,
)
from .notes import criar_nota, gravar_nota, link_names_for_stem, nome_de_link

logger = logging.getLogger("notewriter")


def sem_nul(texto: str) -> str:
    """O texto como vai para o arquivo da nota: sem NUL (U+0000).

    O indice ja trocava o NUL por espaco (`texto_indexavel`), o arquivo nao:
    medido em 16/11/2026, `write_note` com um NUL no conteudo gravava o byte no
    `.md`, e um arquivo com NUL e tratado como binario por git, grep e diff.
    Vira espaco, como no indice, para o arquivo e o indice dizerem o mesmo texto.
    """
    return texto.replace("\x00", " ") if isinstance(texto, str) else texto


def post_write_links(vault, note_path: Path, rel_path: str, folder: str, stem: str) -> None:
    """Inject forward wikilinks + backlinks after a vault write.

    BGE search only — no llama.cpp call, fast enough to run inline. Also drops
    the vault_health.json cache so heartbeat() stops reporting pre-write numbers.
    """
    try:
        content = note_path.read_text(encoding="utf-8-sig")
        hits = [h for h in vault.search(content[:600], limit=6)
                if h.get("path") != rel_path][:5]
        links = wikilinks(hits, vault.cfg.merge_threshold, vault.cfg.vault)
        if links:
            # Read again here, not the copy from before the search: the search (BGE and Chroma) takes tenths
            # of a second to seconds, and whatever entered the note meanwhile (another vault_update_note,
            # which FastMCP runs in a pool thread, Obsidian, the sync) was written over (measured 13/12/2026).
            atual = note_path.read_text(encoding="utf-8-sig")
            # Only the links the note does not have yet, inside the `## Related` it already has: each
            # vault_update_note added a new section with the same links, and with the re-read above two
            # updates at once came to leave two (review of fork PR 311).
            ja = existing_targets(atual)
            novos = [lk for lk in links.splitlines() if lk.strip() and not (existing_targets(lk) & ja)]
            updated = add_related_links(atual, novos)
            if updated != atual:
                gravar_nota(note_path, updated)
                vault.index_note(updated, {"title": stem, "path": rel_path, "folder": folder})
            inject_backlinks(vault, stem,
                             [h["path"] for h in hits
                              if h.get("similarity", 0) >= vault.cfg.merge_threshold])
    except Exception as e:
        logger.warning("post_write_links failed for %s: %s", rel_path, e)
    try:
        from .config import vault_health_cache
        vault_health_cache().unlink(missing_ok=True)
    except Exception:
        pass
    # fato da nota viva extraido ja, em segundo plano: sem isso a decisao
    # escrita de manha so vira fato as 04:47 do dia seguinte, e ate la o
    # `current` do vault_facts mostra o valor velho
    try:
        from . import fatos_vault
        fatos_vault.apos_escrita(vault, rel_path)
    except Exception as e:  # noqa: BLE001
        logger.debug("fatos apos escrita falhou para %s: %s", rel_path, e)


def _proteger(cfg, texto: str) -> tuple[str, dict]:
    """Cobre segredo antes de gravar e indexar (pacote `segredos`).

    Nota indexada e buscavel: um token colado numa sessao viraria resultado de
    busca. Medido em 26/09 o vault tinha zero, entao isto e porta fechada antes
    de alguem passar, e nao limpeza. `redigir_segredos=false` desliga.
    """
    from .segredos import proteger

    return proteger(cfg, texto)


def etiquetas(tags) -> list[str]:
    """As etiquetas de uma nota como lista limpa, na ordem em que vieram.

    Aceita lista ou texto separado por virgula (um agente manda `"deploy, gss"`),
    tira o `#` da frente, que no frontmatter nao vai, e as repetidas.
    """
    if not tags:
        return []
    itens = re.split(r"[,\n]", tags) if isinstance(tags, str) else list(tags)
    limpas: list[str] = []
    for item in itens:
        e = str(item).strip().lstrip("#").strip()
        if e and e not in limpas:
            limpas.append(e)
    return limpas


def _sem_a_data_de_hoje(title: str, today: str) -> str:
    """O titulo sem a data de hoje na frente, que o nome do arquivo ja leva.

    Agentes seguem a convencao dos nomes do vault e mandam `2026-11-24 Decisoes ...`
    como titulo, e o arquivo saia `2026-11-24-2026-11-24 Decisoes ....md`, com a data
    dobrada tambem no titulo do frontmatter e no apelido. No gss, em 10/12/2026, eram
    24 notas assim, todas de `write_note`. Uma data diferente da de hoje fica: e a
    data do assunto (a reuniao de anteontem), e o par de datas diz alguma coisa.
    Um titulo que e so a data tambem fica, para nao sobrar titulo vazio.
    """
    m = re.match(re.escape(today) + r"[\s_\-\u2013\u2014:]+", title.lstrip())
    if m is None:
        return title
    resto = title.lstrip()[m.end():]
    return resto if resto.strip() else title


def create_note(vault, folder: str, title: str, content: str,
                ai_generated: bool = True, extras: tuple = (), tags=None) -> dict:
    """Write a new dated note into `folder` and index it.

    `tags` vira `tags: [...]` no frontmatter gerado (ver `etiquetas`). Um bloco de
    frontmatter que o chamador manda no `content` com `tags` proprio vence, pela
    mesma regra de mesclagem das outras chaves.

    Filename is `{date}-{safe title}.md`, disambiguated by criar_nota (-2, -3, ...) so a
    second note with the same title on the same day cannot overwrite the first —
    that collision used to destroy both the file and its index row.
    """
    cfg = vault.cfg
    resolved_folder = resolve_vault_folder(cfg, folder)
    if not resolved_folder:
        return {"error": f"Invalid folder '{folder}'. Valid: {cfg.vault_folders}"}
    folder = resolved_folder
    if not (title or "").strip():
        return {"error": "title is required"}

    # A pasta da nota pode nascer aqui; a raiz do vault nao (raiz_vault.py).
    from . import raiz_vault
    if not raiz_vault.presente(cfg.vault):
        return {"error": raiz_vault.mensagem(cfg.vault)}

    today = datetime.now().strftime("%Y-%m-%d")
    # O titulo vira nome de arquivo e titulo no indice: coberto so no texto, o token ficava nos dois.
    title, no_titulo = _proteger(cfg, _sem_a_data_de_hoje(title, today))
    limpas = etiquetas(tags)
    if limpas:
        extras = tuple(extras) + (("tags", "[" + ", ".join(yaml_quote_scalar(e) for e in limpas) + "]"),)
    dest = cfg.vault / folder / f"{today}-{safe_filename(title)}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # compose_note rather than concatenation: callers routinely include their own
    # frontmatter block, which stacked a second one under the generated block and
    # silently turned every key they wrote into body text.
    full = sem_nul(compose_note(title, content, today, ai_generated=ai_generated, extras=extras))
    full, cobertos = _proteger(cfg, full)
    cobertos = {k: max(cobertos.get(k, 0), no_titulo.get(k, 0)) for k in {**cobertos, **no_titulo}}
    try:
        # criar_nota toma o nome na propria criacao: com unique_note_path e write_text, duas criacoes do
        # mesmo titulo no mesmo dia recebiam o mesmo caminho e uma sumia (ver notes.criar_nota).
        dest = criar_nota(dest, full)
    except (OSError, UnicodeError) as e:  # UnicodeError: texto com substituto solto, que UTF-8 nao grava
        return {"error": f"Write failed: {e}"}

    rel = dest.relative_to(cfg.vault).as_posix()

    # Carimbar aqui, e nao dentro do `index_note`. Medido em 26/09/2026:
    # carimbar uma nota custa ~5 ms, desprezivel para uma escrita avulsa, mas
    # o `reindex_vault` tambem passa pelo `index_note`, e la seriam 10.224
    # leituras e escritas do mesmo arquivo, cerca de um minuto so de
    # serializacao. O reindex ja carimba em lote no fim.
    #
    # Sem isto, a nota recem-escrita fica sem carimbo em `.chroma_index.json` e
    # o proximo reindex incremental a reembute inteira, mesmo intocada. E o
    # defeito que o `graphbridge` ja documentava para os artigos de grafo, e
    # que ninguem tinha aplicado ao caminho de escrita de nota: medido, 12
    # notas deste vault estavam nesse estado, todas escritas nesta noite.
    #
    # So em sucesso: `index_note` devolve False quando as linhas nao entraram,
    # e carimbar assim mesmo faria todo reindex seguinte PULAR a nota que
    # acabou de se perder.
    if vault.index_note(full, {"title": title, "path": rel, "folder": folder}):
        vault.stamp_indexed([rel])
    post_write_links(vault, dest, rel, folder, dest.stem)
    r = {"status": "ok", "path": rel, "folder": folder, "name": dest.name}
    if cobertos:
        r["secrets_redacted"] = cobertos
    return r


def save_note(vault, rel_path: str, content: str, cobrir: bool = True) -> dict:
    """Overwrite an existing note's full text and reindex it.

    Unlike create_note this does not run compose_note: the caller is editing raw
    file content, frontmatter included, so re-composing would inject a second
    generated block on every save.
    """
    cfg = vault.cfg
    dest = resolve_in_vault(cfg.vault, rel_path)
    if dest is None:
        return {"error": f"Path outside the vault: {rel_path}"}
    if not dest.is_file():
        return {"error": f"Not a note: {rel_path}"}
    if dest.suffix != ".md":
        return {"error": "Only .md notes can be saved"}

    content = sem_nul(content)
    content, cobertos = _proteger(cfg, content) if cobrir else (content, {})
    try:
        # Troca atomica: com write_text, a falha no meio deixava a nota cortada (ver notes.gravar_nota).
        gravar_nota(dest, content)
    except (OSError, UnicodeError) as e:  # UnicodeError: texto com substituto solto, que UTF-8 nao grava
        return {"error": f"Write failed: {e}"}

    rel = dest.relative_to(cfg.vault).as_posix()
    folder = rel.split("/")[0]
    if vault.index_note(content, {"title": dest.stem, "path": rel, "folder": folder}):
        vault.stamp_indexed([rel])
    try:
        from .config import vault_health_cache
        vault_health_cache().unlink(missing_ok=True)
    except Exception:
        pass
    # Deliberately no post_write_links here: appending a "## Related" block to
    # text the user just typed would edit their note behind them on every save.
    from .codificacao import hash_texto
    # Do disco: no Windows a gravacao troca a quebra de linha, e o hash do texto recebido nao seria o do arquivo.
    gravado = dest.read_bytes()
    r = {"status": "ok", "path": rel, "bytes": len(gravado), "hash": hash_texto(gravado)}
    if cobertos:
        r["secrets_redacted"] = cobertos
    return r


# `[[target]]`, `[[target#section]]`, `[[target|display]]`, `[[target#s|d]]`.
# 71 links in this vault carry a section or display part, so a rewriter that
# replaced whole links would silently discard them.
_LINK_RE = re.compile(r"\[\[([^\]|#]+)((?:#[^\]|]+)?(?:\|[^\]]+)?)\]\]")


def _retarget(content: str, old_stem: str, new_stem: str, old_rel: str = "", curto: str = "") -> str:
    """Point every `[[old_stem…]]` at new_stem, keeping section and display parts.

    With `old_rel` (the note's vault-relative path, with or without `.md`), a link
    written with the folder, `[[Reference/old_stem]]`, is repointed too, keeping
    the folder as it was written. Until 11/12/2026 only the bare stem matched. On
    the delegation-core-agents server vault there were 39,156 folder-prefixed
    links to existing notes (208 distinct targets, one of them cited 36,911
    times), and renaming any of those notes left every such link pointing at a
    file that no longer existed, with `links_rewritten` counting only the bare
    ones. A folder-prefixed link to the same stem in another folder names
    another file and is left alone.

    `curto` is the stem without its date, when only this note answers to it: `[[Diag]]` reaches
    `2026-08-22-Diag.md` everywhere else, and the rename left it broken. In a table the bar comes escaped,
    `[[Diag\\|label]]`, and the backslash is not part of the name.
    """
    target = nome_de_link(old_stem)
    caminho = nome_de_link(old_rel)
    if caminho.endswith(".md"):
        caminho = caminho[:-3]

    def sub(m):
        # Both sides stripped: safe_filename used to leave a trailing space on a
        # truncated stem, so five notes in this vault are named "…for the .md"
        # and 85 links spell the target with that space. Comparing a stripped
        # link target against an unstripped stem matched none of them.
        alvo, resto = m.group(1).strip(), m.group(2)
        if alvo.endswith("\\") and resto.startswith("|"):
            alvo, resto = alvo[:-1].rstrip(), "\\" + resto
        baixo = nome_de_link(alvo)
        if baixo == target or (curto and baixo == curto):
            return f"[[{new_stem}{resto}]]"
        if caminho and "/" in alvo:
            com_md = baixo.endswith(".md")
            if (baixo[:-3] if com_md else baixo) == caminho:
                pasta = alvo.rsplit("/", 1)[0]
                return f"[[{pasta}/{new_stem}{alvo[-3:] if com_md else ''}{resto}]]"
        return m.group(0)
    return _LINK_RE.sub(sub, content)


def _e_a_propria_nota(src: Path, dest: Path) -> bool:
    """Se `dest`, que existe, e a propria `src` vista por um disco que nao distingue a caixa do nome.

    Num disco assim, renomear "plano" para "Plano" achava `Plano.md` existindo, porque o nome novo
    resolve para o arquivo de sempre, e a renomeacao era recusada com "already exists" (medido em
    29/12/2026 num tmpfs montado com casefold). As duas condicoes juntas: a pasta nao lista o nome
    novo com essa grafia exata, e os dois caminhos sao o mesmo arquivo. So a segunda nao basta: num
    disco que distingue a caixa, dois nomes ligados ao mesmo arquivo (hard link) tambem sao "o mesmo
    arquivo", e ali o nome novo ja tem dono.
    """
    try:
        if dest.name in os.listdir(dest.parent):
            return False
        return os.path.samefile(src, dest)
    except OSError:
        return False


def _renomear_em_dois_passos(src: Path, dest: Path) -> None:
    """Troca so a grafia do nome, passando por um nome intermediario.

    O `rename` direto entre duas grafias do mesmo nome nao mudou nada no disco em que isto foi medido
    (tmpfs com casefold, Linux, 29/12/2026: `os.rename("sonda.md", "Sonda.md")` devolveu sem erro e a
    pasta seguiu listando `sonda.md`). Pelo nome intermediario sao duas renomeacoes entre nomes
    diferentes, que nao dependem de como o sistema trata a caixa. Se a segunda falha, a nota volta
    ao nome de antes.
    """
    meio = src.with_name(f".{uuid.uuid4().hex}.tmp")
    src.rename(meio)
    try:
        meio.rename(dest)
    except OSError:
        meio.rename(src)
        raise


def _com_titulo(texto: str, titulo: str) -> str:
    """O texto com a linha `title:` do frontmatter trocada; sem frontmatter ou sem a linha, igual.

    A troca e por funcao: num texto de substituicao, a contrabarra dobrada que o YAML pede chegava ao
    arquivo como uma so, e um titulo com caminho do Windows deixava um frontmatter que nao abre
    (29/12/2026). E so dentro do bloco: uma linha `title:` no corpo e texto do autor.
    """
    bloco = re.match(r"---[ \t]*\n.*?^---[ \t]*$", texto, flags=re.MULTILINE | re.DOTALL)
    if bloco is None:
        return texto
    novo = re.sub(r"^title:.*$(?:(?:\n[ \t]*)*\n[ \t]+\S.*$)*", lambda _: f"title: {yaml_quote_scalar(titulo)}", bloco.group(0),
                  count=1, flags=re.MULTILINE)
    return novo + texto[bloco.end():]


def rename_note(vault, rel_path: str, new_title: str, retitle: bool = True) -> dict:
    """Rename a note and repoint every wikilink that referenced it.

    Renaming without this is silent corruption: a stem is a note's link
    identity, so moving it breaks every `[[stem]]` aimed at it and nothing
    reports the break until someone clicks. It happened during this branch's own
    work — a note renamed by hand left two links dangling — and the blast radius
    here reaches 33 files for the most-referenced note.

    Writes are staged and applied together; if any write fails the files already
    written are restored, so a half-renamed vault is not a reachable state.
    """
    cfg = vault.cfg
    # A grafia do disco: num disco que nao distingue caixa, `decisions/plano.md` abre a nota, e era essa
    # grafia que ia para o indice, com as linhas da grafia certa sobrando la.
    from .nome_de_nota import grafia_do_disco
    src = resolve_in_vault(cfg.vault, grafia_do_disco(cfg.vault, rel_path) or rel_path)
    if src is None:
        return {"error": f"Path outside the vault: {rel_path}"}
    if not src.is_file() or src.suffix != ".md":
        return {"error": f"Not a note: {rel_path}"}
    new_title = re.sub(r"[\x00-\x1f\x7f]+", " ", new_title or "").strip()
    if not new_title:
        return {"error": "new_title is required"}
    new_title, cobertos = _proteger(cfg, new_title)  # e nome de arquivo, link em outras notas e titulo no indice

    old_stem = src.stem
    try:
        src_rel = src.relative_to(cfg.vault.resolve()).as_posix()
    except ValueError:
        src_rel = rel_path
    # Keep a leading YYYY-MM-DD-: the note's creation date does not change
    # because its title did.
    date_prefix = ""
    m = re.match(r"^(\d{4}-\d{2}-\d{2}-)(.*)$", old_stem)
    if m:
        date_prefix = m.group(1)
    new_stem = f"{date_prefix}{safe_filename(new_title)}"
    if new_stem == old_stem:
        return {"error": "New title resolves to the same filename"}
    dest = src.with_name(f"{new_stem}.md")
    so_a_caixa = False
    if dest.exists():
        so_a_caixa = _e_a_propria_nota(src, dest)
        if not so_a_caixa:
            return {"error": f"A note named {dest.name} already exists"}

    # Stage every file this touches before writing any of them.
    staged: list[tuple[Path, str, str]] = []          # (path, before, after)
    try:
        own = src.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        return {"error": f"Could not read {rel_path}: {e}"}
    # The frontmatter title is what readers see; leaving the old one normally
    # shows a note whose displayed name disagrees with its filename. retitle=False
    # is for repairing a filename alone — a stem carrying a trailing space from
    # the old safe_filename must not drag the note's real title down to the
    # truncated form the filename happens to hold.
    own_new = own
    if retitle:
        own_new = _com_titulo(own, new_title)
    own_new = _retarget(own_new, old_stem, new_stem, src_rel, "")  # `[[#Secao]]` com o proprio nome
    staged.append((src, own, own_new))

    referrers = []
    skipped_unreadable: list[str] = []
    # As pastas do config e as notas da raiz: o MEMORY.md ficava com o link quebrado. Pasta fora do config nao e gerida
    # daqui (um `node_modules` era reescrito), nem o arquivo de fora do vault que um atalho na raiz aponta.
    raiz_real = cfg.vault.resolve()
    todas = {f.name: f for f in cfg.vault.glob("*.md") if f.resolve().is_relative_to(raiz_real)}
    for folder in cfg.vault_folders:
        todas |= {f.relative_to(cfg.vault).as_posix(): f for f in (cfg.vault / folder).rglob("*.md")}
    todas.pop(src_rel, None)
    curto = next(iter(link_names_for_stem(old_stem) - {nome_de_link(old_stem)}), "")
    # Outra nota tambem atende por esse nome? Vale o que o resolvedor de links ve: as pastas do config (uma delas pode
    # ser um atalho, que o `rglob` da raiz nao segue) e o resto do vault, menos pasta oculta (`.trash` do Obsidian).
    fora = (f for f in cfg.vault.rglob("*.md") if (r := f.relative_to(cfg.vault)).as_posix() != src_rel
            and not any(p.startswith(".") for p in r.parts))
    if curto and any(curto in link_names_for_stem(f.name[:-3]) for f in (*todas.values(), *fora)):
        curto = ""
    for rel, f in todas.items():
        if f == src:
            continue
        try:
            text = f.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        except UnicodeDecodeError:
            # Nota que nao e UTF-8 (rascunhos em Windows-1252, visto em 2026-11-04: dez no vault).
            # Reescreve-la corromperia o arquivo, e deixar a excecao subir bloqueava toda renomeacao.
            skipped_unreadable.append(rel)
            logger.warning("rename_note: %s is not UTF-8; its links, if any, were not repointed", f)
            continue
        retargeted = _retarget(text, old_stem, new_stem, src_rel, curto)
        if retargeted != text:
            staged.append((f, text, retargeted))
            referrers.append(rel)

    written: list[tuple[Path, str, str]] = []
    sumiram: set[Path] = set()
    try:
        for i, (path, before, after) in enumerate(staged):
            try:
                atual = path.read_text(encoding="utf-8-sig")
            except FileNotFoundError:
                if i == 0:
                    raise
                sumiram.add(path)  # apagada enquanto o vault era lido: nao volta
                continue
            if atual != before:  # mudou enquanto o vault era lido: refeito sobre o texto de agora
                before = atual
                after = _retarget(_com_titulo(atual, new_title) if i == 0 and retitle else atual,
                                  old_stem, new_stem, src_rel, curto if i else "")
                staged[i] = (path, before, after)
            gravar_nota(path, after)
            written.append((path, before, after))
        if so_a_caixa:
            _renomear_em_dois_passos(src, dest)
        else:
            src.rename(dest)
    except (OSError, UnicodeError) as e:
        for path, before, after in written:
            try:
                if path.read_text(encoding="utf-8-sig") == after:  # editada depois: a edicao vale mais que a volta
                    gravar_nota(path, before)
            except (OSError, UnicodeError):
                logger.error("Rollback failed for %s — vault may be inconsistent", path)
        return {"error": f"Rename failed, changes rolled back: {e}"}

    new_rel = dest.relative_to(cfg.vault).as_posix()
    folder = new_rel.split("/")[0]
    # Carimbar o que indexou, e so o que indexou. Sem isto um rename deixa a
    # nota renomeada E toda referente sem carimbo, e o proximo reindex
    # "incremental" as reembute inteiras mesmo intocadas.
    #
    # Medido em 26/09/2026, e foi a propria operacao que revelou o defeito: um
    # lote de 75 renomeacoes deixou EXATAMENTE 75 notas sem carimbo, e o
    # reindex seguinte passou minutos reembutindo-as com o encoder na CPU.
    # Este era o sexto caminho de escrita a indexar sem carimbar.
    carimbar: list[str] = []
    # A nota renomeada pega os vetores das linhas do caminho antigo, que so sao
    # apagadas depois: o texto dela so muda na linha do titulo. Apagando antes,
    # como ate 11/12/2026, ela era reembutida inteira. No lote de 15 renomeacoes
    # do gss de 10/12 (150,7 s), esse primeiro embutimento de cada uma somou
    # 18,0 s, com o BGE-m3 na CPU.
    if vault.index_note(dest.read_text(encoding="utf-8-sig"),
                        {"title": new_title, "path": new_rel, "folder": folder},
                        reaproveitar_de=src_rel):
        carimbar.append(new_rel)
    vault.delete_notes([src_rel])
    referrers = [rel for (path, _, _), rel in zip(staged[1:], referrers) if path not in sumiram]
    for (path, _, after), rel in zip([s for s in staged[1:] if s[0] not in sumiram], referrers):
        if not any(rel.startswith(f"{p}/") for p in cfg.vault_folders):
            continue  # a nota da raiz tem os links repostos, mas nao e do indice
        if vault.index_note(after, {"title": path.stem, "path": rel,
                                    "folder": rel.split("/")[0]}):
            carimbar.append(rel)
    # Em lote, numa escrita so do arquivo de estado: um rename toca ate dezenas
    # de notas, e carimbar uma a uma reescreveria o arquivo inteiro a cada uma.
    if carimbar:
        vault.stamp_indexed(carimbar)
    try:
        from .config import vault_health_cache
        vault_health_cache().unlink(missing_ok=True)
    except Exception:
        pass

    return {"status": "ok", "path": new_rel, "previous_path": src_rel,
            "links_rewritten": len(referrers), "referrers": referrers,
            "skipped_unreadable": skipped_unreadable,
            **({"secrets_redacted": cobertos} if cobertos else {})}
