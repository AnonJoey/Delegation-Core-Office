"""
notes.py — nomes de nota, caminhos e frontmatter. Nada de ChromaDB aqui.

Extraido de vault.py, que tinha 2020 linhas fazendo duas coisas sem relacao:
o ciclo de vida do indice vetorial, e as regras de como uma nota se chama e
como seu frontmatter e montado. As segundas sao funcoes puras, testaveis sem
GPU, sem indice e sem disco, e sao as que o resto do projeto mais importa:
nove modulos pedem `safe_filename`, `yaml_quote_scalar`, `compose_note` ou
`client_from_path` a `vault`, e nenhum deles quer o VaultManager junto.

O corte e onde as dependencias mudam. Tudo aqui depende so da biblioteca
padrao; nada aqui importa chromadb,
embeddings ou gpu. E por isso que o bloco sai inteiro sem tocar em nenhuma
linha do que ficou.

`vault.py` reexporta todos estes nomes, entao `from .vault import
safe_filename` continua funcionando. A reexportacao e deliberada e tem teste:
tira-la quebraria nove modulos e qualquer instalacao de campo que importe
daqui, e o ganho seria zero.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

from .codificacao import decodificar, decodificar_para_gravar
from . import locking
from .arquivos_json import substituir

logger = logging.getLogger("notes")

# `#`, `^`, `[` e `]` valem em arquivo e nao em link: `[[PR #62]]` aponta para `PR `, e a nota nasce sem quem a ache.
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*#^\[\]\x00-\x1f]')
_INVALID_ANTIGOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# v0.12: a vault note is stored as one row per chunk, keyed "<rel path>::chunk_N".
# Anchored at the end because "::" is a legal character in a POSIX filename — an
# unanchored search would mistake a note actually named "notes::chunk_2 draft.md"
# for a chunk of "notes" and, in the orphan sweep, delete it as an orphan of a
# base path that never existed.
_CHUNK_SUFFIX_RE = re.compile(r"::chunk_\d+$")
# The same shape, but only for a *non-zero* chunk: every indexed document has
# exactly one row that this does NOT match (::chunk_0, or a legacy bare path),
# which is what makes counting distinct documents an id-only scan in get_stats().
logger = logging.getLogger("notes")

_EXTRA_CHUNK_SUFFIX_RE = re.compile(r"::chunk_(?!0$)\d+$")

# v6 health de-pollution: `[[...]]` occurs in ingested content that is NOT a
# wikilink — bash `[[ -f "$x" ]]` test syntax, imported Obsidian path-links
# `[[Folder/File.pdf]]`, prose. Counting those made broken_links ~98% false
# positives. These strip code spans and keep only note-like link targets.
# One pass for fenced blocks AND inline spans: a code span opens with a run of N
# backticks and closes with a run of exactly N (CommonMark). The old two-regex
# approach (fences, then inline) desynced on notes that *document* fence syntax —
# a literal ``` inside inline code (`` ` ``` ` ``) left an unpaired fence, which
# shifted inline pairing for the rest of the file and exposed the `[[...]]`
# examples in it as "broken links". Lookarounds pin the run to its exact length so
# ``` never closes against one backtick of a longer run.
#
# Trecho de uma ou duas crases nao atravessa linha em branco: em Markdown o codigo inline fica no paragrafo, e uma
# crase sem par casava com a primeira de outro paragrafo. Tres ou mais (cerca) atravessam.
_CODE_SPAN_RE = re.compile(r"(?<!`)(`{3,})(?!`).*?(?<!`)\1(?!`)"
                           r"|(?<!`)(`{1,2})(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)\2(?!`)", re.DOTALL)
# O alvo so conta se o link FECHA com ]] na mesma linha (medido em 19/10/2026 num vault de
# 39.878 notas: 5 dos 103 "quebrados" nao tinham ocorrencia fechada). O `\|` de tabela
# do Obsidian (`[[a\|b]]`) entrega `a`, nao `a\`.
_WIKILINK_TARGET_RE = re.compile(r"\[\[([^\]\|#\n]+?)\\?(?:#[^\]\|\n]*)?(?:\|[^\]\n]*)?\]\]")


def _countable_wikilinks(content: str) -> list[str]:
    """Return note-like wikilink targets from a note, excluding code spans and
    non-link `[[...]]` artifacts (shell test syntax, path/file references).
    Preserves real note targets containing currency signs or symbols (e.g. `R$13,8M`)."""
    body = _CODE_SPAN_RE.sub(" ", content)
    out = []
    for raw in _WIKILINK_TARGET_RE.findall(body):
        t = raw.strip()
        if not t:
            continue
        # Exclude shell test flags: `[[ -f ... ]]`, `[[ ! ... ]]`
        if t.startswith(("-", "!")):
            continue
        # Exclude shell conditional expressions: `==`, `!=`, `=~`, `&&`, `||`, `-eq`, etc.
        if re.search(r"\s+(==|!=|=~|&&|\|\||-eq|-ne|-lt|-gt|-le|-ge)\s+", t):
            continue
        # Exclude pure shell variable references: `$VAR`, `"$VAR"`, `"${VAR}"`
        if re.fullmatch(r'["\']?\$\{?[A-Za-z_][A-Za-z0-9_]*\}?["\']?', t):
            continue
        if "/" in t or re.search(r"\.(pdf|docx?|md|png|jpe?g|xlsx?|pptx?)$", t, re.I):
            continue                         # imported path/file reference, not a note
        out.append(t)
    return out


#: A note's filename begins with the date it was written — write_note builds
#: `{date}-{safe title}.md`. Nobody writes that date when they link to the note:
#: they write the title. So `[[Diagnóstico — notas do vault]]` never resolved
#: against `2026-08-22-Diagnóstico — notas do vault.md`, and the vault
#: accumulated "broken" links to notes that were sitting right there. Three of
#: the first four broken links audited on this vault were this and nothing else.
_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[-_ ]")


def nome_de_link(nome: str) -> str:
    """O nome de um link ou de uma nota para comparar: sem caixa e com o acento numa forma so.

    Um arquivo vindo de Mac guarda o acento separado da letra, e o `[[link]]` digitado noutra maquina nao:
    comparados crus, o link contava como quebrado e a renomeacao nao o reescrevia (30/12/2026).
    """
    return unicodedata.normalize("NFC", (nome or "").strip()).lower()


def pasta_da_nota(rel: str, pastas) -> str:
    """A pasta configurada que contem a nota (a mais funda), ou a primeira parte do caminho sem nenhuma.

    `vault_folders` aceita `Reference/sub`, e o filtro `folder` da busca e igualdade exata.
    """
    donas = [p.strip("/") for p in pastas or [] if rel.startswith(p.strip("/") + "/")]
    return max(donas, key=len) if donas else rel.split("/", 1)[0]


def link_names_for_stem(stem: str) -> set[str]:
    """Every name a note with this filename stem can be linked by, lowercased.

    The stem itself, plus the stem with its leading date stripped. Both are
    returned so resolution stays additive — stripping the date never removes a
    name, it only adds the one people actually type.

    One function because the health pass and note_links() each built this set
    themselves, and a set built twice is a set that disagrees with itself: the
    backlinks panel called nine live targets missing while the health count did
    not, which is the exact class of drift this centralises away.
    """
    s = nome_de_link(stem)
    if not s:
        return set()
    names = {s}
    stripped = _DATE_PREFIX_RE.sub("", s).strip()
    if stripped:
        names.add(stripped)
    return names


def resolve_vault_folder(cfg, folder: str | None) -> str | None:
    """Resolve a folder name against cfg.vault_folders case-insensitively.

    Vaults configure their own casing (e.g. "Projects" vs "projects"), and
    agents or callers may pass different capitalization or trailing slashes.
    Matches case-insensitively, returning the exact configured string from
    cfg.vault_folders on hit, or None on miss.
    """
    if not folder:
        return None
    target = str(folder).strip().rstrip("/\\").lower()
    folders = getattr(cfg, "vault_folders", None) or []
    for f in folders:
        if str(f).strip().lower() == target:
            return str(f).strip()
    # O nome da pasta padrao em portugues, sem acento: write_note(folder="Decisoes") foi recusado
    # 2 vezes nos transcritos do PC (12/12/2026). So quando nenhuma pasta configurada tem o nome dito.
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", target) if not unicodedata.combining(c))
    padrao = _PASTAS_EM_PORTUGUES.get(sem_acento)
    if padrao:
        for f in folders:
            if str(f).strip().lower() == padrao.lower():
                return str(f).strip()
    return None


_PASTAS_EM_PORTUGUES = {
    "decisoes": "Decisions", "decisao": "Decisions", "correcoes": "Fixes", "correcao": "Fixes",
    "referencia": "Reference", "referencias": "Reference", "sessoes": "Sessions", "sessao": "Sessions",
    "projetos": "Projects", "projeto": "Projects", "procedimentos": "Procedures", "procedimento": "Procedures",
}



def client_slug(value: str, aliases: dict | None = None) -> str:
    """Normalise a client name to the single form the index is keyed by.

    ChromaDB's `where` is exact equality, so an unnormalised key is a filter
    that silently under-returns: one vault holds `Nortex` on 111 notes and
    `nortex` on 13, and a query for either missed the other's rows without
    saying so. Lowercased, accent-folded, and everything that is not
    alphanumeric collapsed to a single hyphen.

    THE SAME FUNCTION MUST RUN ON BOTH SIDES — promotion and query. A patch
    that normalised only on the way in leaves `client="Nortex"` missing every
    row it just normalised to `nortex`, which looks exactly like "that client
    has no notes".

    Folding cannot merge genuinely different strings: `Campo Incorporadora`
    and `campo` slug apart, and deciding they are one client is a judgement
    about the data, not about text. `aliases` carries those decisions —
    {slug: canonical slug}, from config, empty by default.
    """
    if not value:
        return ""
    folded = unicodedata.normalize("NFKD", str(value))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    if not slug:
        return ""
    return (aliases or {}).get(slug, slug)


def client_from_path(path: str, roots: list[str] | None = None,
                     aliases: dict | None = None) -> str:
    """Derive a client from an external file's path, or "" when unsure.

    92.8% of the rows in one real index are ingested files, so a client filter
    blind to them reaches 7% of the corpus and reads as "almost nothing matched".
    But a WRONG label is worse than none: an unlabelled document still surfaces
    in an unfiltered search, while a mislabelled one is silently excluded from
    the filter that should have found it.

    So this guesses nothing. `roots` is an explicit, configured list of parent
    directories, and the client is the single path segment directly beneath the
    matching root — `/Work/Acme/Nortex/deck.pdf` under root `/Work/Acme`
    gives `nortex`. No configured root matches, no client. Empty by default, so
    an install that has not opted in cannot be mislabelled by this at all.
    """
    if not path or not roots:
        return ""
    try:
        p = PurePosixPath(path)
    except (TypeError, ValueError):
        return ""
    for root in roots:
        if not root:
            continue
        try:
            rel = p.relative_to(PurePosixPath(root))
        except ValueError:
            continue
        parts = rel.parts
        # Only a file *inside* a client directory counts. A file sitting
        # directly in the root has no client segment to read.
        if len(parts) >= 2:
            return client_slug(parts[0], aliases)
    return ""


def resolve_in_vault(vault_root: Path, rel_path: str) -> Path | None:
    """Resolve *rel_path* under *vault_root*, or None if it escapes.

    Containment is checked with Path.relative_to, never a string prefix: a
    sibling directory whose name merely starts with the vault's own name
    (vault at .../vault, and .../vault-old exists) passes a prefix test while
    resolving outside. That exact bug was fixed twice in this codebase before —
    in relink_folder and in the dashboard's note route — so the check lives in
    one place now rather than being re-typed at each new call site.
    """
    # O `resolve()` fica DENTRO do try. Ele levanta por conta propria para
    # entradas que nao chegam a ser um caminho -- um `\x00` no meio da string da
    # ValueError("embedded null character"), e um componente absurdamente longo
    # da OSError -- e o contrato desta funcao promete None, nao excecao.
    #
    # MEDIDO ponta a ponta contra o dashboard, que passa `dir` da query string
    # direto para list_notes_in:
    #     dir=../../etc      -> HTTP 400  "Path outside the vault"
    #     dir=Proc%00edures  -> HTTP 500  "lstat: embedded null character in path"
    # A mesma pergunta com duas respostas, e a segunda vaza detalhe de
    # implementacao. Um caminho com byte nulo nao e mais utilizavel que um
    # `../../etc` e merece a mesma resposta limpa.
    try:
        target = (vault_root / rel_path).resolve()
        target.relative_to(vault_root.resolve())
    except (ValueError, OSError):
        return None
    return target


#: Nomes de dispositivo do Windows. La, um arquivo cujo nome ate o primeiro ponto e um destes, sem contar
#: a caixa nem espaco no fim, nao e um arquivo comum: "NUL.md" e o dispositivo NUL. Fonte: documentacao do
#: Python, `os.path.isreserved` ("DOS device names such as NUL, CON, CONIN$, CONOUT$, AUX, PRN, COM1, and
#: LPT1"). O vault e sincronizado entre maquinas, entao o nome e evitado em qualquer sistema.
_NOMES_RESERVADOS_WINDOWS = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + [f"COM{i}" for i in range(1, 10)]
    + [f"LPT{i}" for i in range(1, 10)]
)


def safe_filename(title: str, max_len: int = 50, antigo: bool = False) -> str:
    """Sanitize a title into a filesystem-safe filename stem.

    Truncation cuts on a word boundary when one is available, then strips
    punctuation the cut can strand. A raw slice used to leave stems like
    "... da arquitetura (" — a dangling opening paren that reads as a broken
    filename in Obsidian and labels the note's graph node with it.

    Um titulo que e nome de dispositivo do Windows ("CON", "nul", "COM1", com ou sem
    extensao) ganha um `_` depois do nome: "CON" vira "CON_" (ver `_NOMES_RESERVADOS_WINDOWS`).
    """
    # `antigo` da o nome de antes de 30/12/2026, que guardava `# ^ [ ]`: quem procura nota ja escrita usa os dois.
    safe = (_INVALID_ANTIGOS if antigo else _INVALID_FILENAME_CHARS).sub("_", title)
    safe = re.sub(r"_+", "_", safe).strip().rstrip(" .")
    if len(safe) > max_len:
        safe = safe[:max_len]
        # Only back up to a word boundary if that keeps the stem recognisable;
        # a title with no spaces in range (or a very late first space) keeps
        # the hard slice rather than collapsing to a stub.
        cut = safe.rfind(" ")
        if cut >= max_len // 2:
            safe = safe[:cut]
        safe = safe.rstrip(" .,;:-_([{<\"'—–")
    cabeca, ponto, resto = safe.partition(".")
    if cabeca.rstrip(" ").upper() in _NOMES_RESERVADOS_WINDOWS:
        safe = f"{cabeca.rstrip(' ')}_{ponto}{resto}"
    return safe or "untitled"


def unique_note_path(dest: Path) -> Path:
    """Disambiguate a note destination that already exists on disk.

    write_note/export_session/maintenance-classify all derive the filename
    from just {date}-{safe title}.md — two notes with the same title on the
    same day would otherwise silently overwrite the first note's file *and*
    its ChromaDB index row, permanently losing its content. Appends -2, -3,
    ... before the suffix until a free path is found.
    """
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    n = 2
    while True:
        candidate = dest.with_name(f"{stem}-{n}{suffix}")
        if not candidate.exists():
            return candidate
        n += 1


#: Teto de sufixos que `criar_nota` tenta. So existe para a funcao terminar se o sistema de arquivos
#: responder "ja existe" para todo nome; um dia com dez mil notas do mesmo titulo nao e caso real.
_MAX_SUFIXO_DE_NOTA = 10_000


def criar_nota(dest: Path, texto: str) -> Path:
    """Cria a nota em `dest`, ou em `dest` com -2, -3, ... se o nome ja tem dono, e devolve o caminho criado.

    O nome e tomado pela propria criacao (`open(..., "x")`), e nao por um `exists()` perguntado antes
    da escrita, como com `unique_note_path` seguido de `write_text`. Entre a pergunta e a escrita cabia
    outro escritor: medido em 29/12/2026 com a janela alargada em 50 ms, duas criacoes do mesmo titulo
    no mesmo dia respondiam ok com o mesmo caminho e sobrava um arquivo so. A trava das ferramentas MCP
    nao cobre o painel, a agenda, o hook de sessao nem outro processo.

    O modo "x" falha com FileExistsError se o arquivo existe, em qualquer plataforma (documentacao do
    Python, funcao embutida `open`: "open for exclusive creation, failing if the file already exists").
    Codificacao e fim de linha sao os de `Path.write_text(texto, encoding="utf-8")`, que era a escrita
    de antes. Se a escrita falha, o arquivo pela metade sai: o nome foi criado por esta chamada.
    """
    dest = Path(dest)
    stem, suffix = dest.stem, dest.suffix
    for n in range(1, _MAX_SUFIXO_DE_NOTA + 1):
        candidato = dest if n == 1 else dest.with_name(f"{stem}-{n}{suffix}")
        try:
            fh = open(candidato, "x", encoding="utf-8")
        except FileExistsError:
            continue
        try:
            with fh:
                fh.write(texto)
        except BaseException:
            try:
                candidato.unlink()
            except OSError:
                pass
            raise
        return candidato
    raise FileExistsError(f"no free name for {dest.name} up to -{_MAX_SUFIXO_DE_NOTA}")


def _copiar_atributos(origem: Path, destino: str) -> None:
    """Leva os atributos estendidos (etiquetas do gerenciador de arquivos, ACL) para o temporario.

    Melhor esforco: um atributo que o sistema recusa fica de fora. O Python so expoe essas chamadas no
    Linux; no macOS a copia e do `copyfile(3)` da libc, so com atributos e ACL (nem datas nem texto).
    No Windows nada e copiado.
    """
    if sys.platform == "darwin":
        import ctypes
        try:
            copyfile = ctypes.CDLL(None).copyfile
            copyfile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
            copyfile(os.fsencode(origem), os.fsencode(destino), None, (1 << 0) | (1 << 2))  # COPYFILE_ACL | _XATTR
        except (OSError, AttributeError):
            pass
        return
    if not hasattr(os, "listxattr"):
        return
    try:
        nomes = os.listxattr(origem)
    except OSError:
        return
    for nome in nomes:
        try:
            os.setxattr(destino, nome, os.getxattr(origem, nome))
        except OSError:
            continue


def gravar_nota(dest: Path, texto: str) -> None:
    """Grava o texto inteiro da nota em `dest` sem que ela passe por um estado truncado.

    `Path.write_text` abre em modo "w", que trunca, e so depois escreve: uma falha no meio (disco
    cheio, cota, processo morto) deixava a nota cortada e sem o texto de antes. Medido em 29/12/2026
    com RLIMIT_FSIZE de 4096 num processo filho, gravando 10.000 bytes sobre uma nota de 10.000: o
    arquivo final ficava com 4096 bytes e nenhum do texto original.

    Aqui o texto vai para um temporario de nome unico na mesma pasta (`tempfile.mkstemp`), com fsync,
    e a troca e feita por `arquivos_json.substituir`. Se um passo falha, a nota fica como estava e o
    temporario sai. O nome do temporario comeca com ponto e termina em `.tmp`, entao nenhum `*.md` da
    varredura do vault casa com ele, e nao leva o nome da nota, para nao passar do limite de nome de
    arquivo numa nota de nome longo.

    O que fica igual a `write_text(texto, encoding="utf-8")`: a codificacao, o fim de linha (o padrao
    de `open` em modo texto), o modo de permissao da nota (`mkstemp` cria o arquivo legivel e gravavel
    so pelo dono, segundo a documentacao do modulo `tempfile`, entao o modo da nota e copiado para o
    temporario antes da troca) e o destino de um atalho simbolico (a troca cai no arquivo apontado).
    Seis casos seguem pela escrita direta, a de antes, porque a troca mudaria o comportamento ou nao
    tem como ser feita: nota que ainda nao existe (nao ha texto de antes a perder; nasce com "x" e sai
    se a escrita falha), nota com mais de um nome no disco (hard link: a troca separaria os nomes),
    pasta em que o processo nao pode criar arquivo, nota que o processo nao pode gravar (somente
    leitura: medido em Linux, a troca passava por cima dela, porque so pede permissao na pasta; pela
    escrita direta ela continua recusando) e troca negada com PermissionError (`substituir` ja insistiu
    o que tinha de insistir; ver o comentario dele sobre destino aberto no Windows) e nota de outro dono
    ou grupo (o arquivo novo nasceria com os deste processo).
    """
    from . import arquivos_json  # pelo modulo, e nao pelo nome importado no topo: o teste que troca
    #                              `arquivos_json.substituir` por uma falha precisa ser obedecido aqui

    alvo = Path(os.path.realpath(dest))
    try:
        st = os.stat(alvo)
    except FileNotFoundError:
        st = None
    if st is None:
        try:
            fh = open(alvo, "x", encoding="utf-8")
        except FileExistsError:
            st = os.stat(alvo)  # nasceu entre a pergunta e a criacao: segue pela troca
        else:
            try:
                with fh:
                    fh.write(texto)
            except BaseException:
                try:
                    alvo.unlink()
                except OSError:
                    pass
                raise
            return
    if st.st_nlink > 1 or not os.access(alvo, os.W_OK):
        _gravar_no_lugar(alvo, texto)
        return
    try:
        fd, nome_tmp = tempfile.mkstemp(prefix=".nota-", suffix=".tmp", dir=alvo.parent)
    except PermissionError:
        _gravar_no_lugar(alvo, texto)
        return
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(texto)
            fh.flush()
            os.fsync(fh.fileno())
        novo = os.stat(nome_tmp)
        if (novo.st_uid, novo.st_gid) != (st.st_uid, st.st_gid):
            _gravar_no_lugar(alvo, texto)
            return
        os.chmod(nome_tmp, stat.S_IMODE(st.st_mode))
        _copiar_atributos(alvo, nome_tmp)
        try:
            arquivos_json.substituir(nome_tmp, alvo)
        except PermissionError:
            # A troca nao foi permitida. A escrita direta e o que havia antes desta funcao: onde ela
            # tambem nao pode, levanta o erro dela, como antes.
            _gravar_no_lugar(alvo, texto)
    finally:
        try:
            os.unlink(nome_tmp)
        except OSError:
            pass  # depois da troca o temporario ja nao existe


def _gravar_no_lugar(alvo: Path, texto: str) -> None:
    """A escrita de antes (trunca e escreve), para os casos em que `gravar_nota` nao pode trocar o arquivo."""
    with open(alvo, "w", encoding="utf-8") as fh:
        fh.write(texto)


#: Caracteres que um escalar YAML entre aspas duplas NAO aceita literais e que
#: por isso saem como `\xNN`. Medido varrendo os 256 primeiros codepoints: 64
#: deles quebram ou deformam o bloco, e sao exatamente estes mais o `\x85`.
_CONTROLE_YAML = {c for c in range(0x20)} | {0x7f} | set(range(0x80, 0xa1))


def yaml_quote_scalar(value: str) -> str:
    """Double-quote a string for safe use as a YAML frontmatter scalar value.

    An unquoted scalar containing ": " (colon-space) is ambiguous/invalid YAML
    (Obsidian and any strict frontmatter parser will choke on it), so this quotes
    unconditionally.

    E escapa os caracteres de CONTROLE, que a versao anterior nao escapava
    apesar de a docstring prometer seguranca "regardless of content". Achado por
    teste de propriedade em 04/09/2026: a propriedade

        yaml.safe_load("titulo: " + yaml_quote_scalar(s))["titulo"] == s

    caiu com `\x1f` em poucas dezenas de exemplos. Varrendo os 256 primeiros
    codepoints, SESSENTA E QUATRO quebram ou deformam o bloco, entre eles `\n` e
    `\r`. Um controle solto dentro de aspas duplas faz o leitor de YAML recusar
    o documento INTEIRO, que e o mesmo desfecho das duas notas deste vault com
    frontmatter ilegivel -- e esta funcao existe para impedir exatamente isso.

    Exposicao medida no vault na data: ZERO das 8.596 notas. Corrigido assim
    mesmo porque `create_note(title=...)` aceita qualquer string de qualquer
    chamador MCP, e `synthesize`/`classify` derivam titulo do CONTEUDO de
    documentos ingeridos: o zero de hoje e sobre o que ja entrou.

    Acento, travessao e emoji seguem literais: escapar controle nao pode virar
    escapar tudo, num vault escrito em portugues.
    """
    saida = []
    for ch in value:
        if ch == "\\":
            saida.append("\\\\")
        elif ch == '"':
            saida.append('\\"')
        elif ord(ch) in _CONTROLE_YAML:
            saida.append(f"\\x{ord(ch):02x}")
        else:
            saida.append(ch)
    return '"' + "".join(saida) + '"'


def yaml_unquote_scalar(value: str) -> str:
    """Reverse yaml_quote_scalar() for frontmatter values read back with naive line parsing.

    Decodifica na MESMA ordem em que a citacao escapou, e nao em passadas
    independentes: `\\\\x41` e uma barra invertida literal seguida de "x41", e nao
    a letra A. A versao anterior fazia dois `.replace()` encadeados e ja tinha
    esse problema para `\\\\"`; com `\\xNN` no meio ele fica visivel.
    """
    value = value.strip()
    if not (len(value) >= 2 and value[0] == '"' and value[-1] == '"'):
        return value
    corpo = value[1:-1]
    saida = []
    i = 0
    while i < len(corpo):
        ch = corpo[i]
        if ch != "\\" or i + 1 >= len(corpo):
            saida.append(ch)
            i += 1
            continue
        seguinte = corpo[i + 1]
        if seguinte == "x" and i + 3 < len(corpo):
            try:
                saida.append(chr(int(corpo[i + 2:i + 4], 16)))
                i += 4
                continue
            except ValueError:
                pass
        saida.append(seguinte)
        i += 2
    return "".join(saida)


_LEADING_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def _aliases_em_ordem(content: str) -> list:
    """Os `aliases:` do frontmatter, na ordem em que estao escritos.

    Tenta primeiro um leitor de YAML de verdade. A leitura antiga cortava as
    aspas com `.strip('"')`, que arranca tambem a aspa que faz parte do texto
    (o alias `A: "b"` voltava como `A: "b`) e nao desfazia o escape, que dobrava
    a cada nova gravacao. O resultado era um alias com aspa aberta, gravado de
    volta como linha solta (62 notas do vault com frontmatter ilegivel, medido
    em 04/11/2026). Se o bloco nao abre (nota ja quebrada), cai na leitura por
    linha de antes. Sem a palavra `aliases` no bloco nem chega a interpretar
    YAML: a varredura de saude chama isto para o vault inteiro.
    """
    if not content.startswith("---\n"):
        return []
    close = content.find("\n---\n", 4)
    if close == -1:
        return []
    fm = content[4:close]
    if "aliases" not in fm:
        return []
    try:
        import yaml
        dados = yaml.safe_load(fm)
    except Exception:  # noqa: BLE001 - bloco ilegivel: leitura por linha
        dados = None
    else:
        if not isinstance(dados, dict):
            return []
        v = dados.get("aliases")
        if v is None:
            return []
        itens = [v] if isinstance(v, str) else list(v) if isinstance(v, (list, tuple)) else []
        vistos: list = []
        for x in itens:
            t = str(x).strip() if x is not None else ""
            if t and t not in vistos:
                vistos.append(t)
        return vistos
    # [^\S\n]* = horizontal whitespace only, so it never crosses the newline into
    # the first block-list item (the bug that swallowed `- item` into group 1).
    m = re.search(r"^aliases:[^\S\n]*(.*)$", fm, re.MULTILINE)
    if not m:
        return []
    out: list = []
    inline = m.group(1).strip()
    if inline.startswith("["):                       # aliases: [a, b]
        out += [x.strip().strip('"').strip("'") for x in inline[1:-1].split(",")]
    else:                                            # block list under aliases:
        for line in fm[m.end():].splitlines():
            lm = re.match(r"[^\S\n]*-\s+(.*\S)", line)
            if lm:
                out.append(lm.group(1).strip().strip('"').strip("'"))
            elif line.strip() and not line[:1].isspace():
                break                                # next top-level key → stop
    return [a for i, a in enumerate(out) if a and a not in out[:i]]


def frontmatter_aliases(content: str) -> set:
    """Return the set of Obsidian `aliases:` declared in a note's frontmatter.
    Supports both block-list and inline `[a, b]` forms. Empty set if none."""
    return set(_aliases_em_ordem(content))


def _frontmatter_parses(content: str) -> bool:
    """Does this note's frontmatter block survive a real YAML parser?

    True for a note with no frontmatter at all: an absent block is not a broken
    one, and counting it would invent a defect in every plain note.

    PyYAML is a declared dependency of this package (pyproject: pyyaml>=6.0) and
    already imported lazily by sidecar.py and graph/manifest_ingest.py, so this
    adds no new requirement. Imported inside the function for the same reason
    they do it: the health scan is the only caller and it is not on the import
    path of the daemon's startup.
    """
    if not content.startswith("---"):
        return True
    # The same regex compose_note uses to find a caller's block, so "what counts
    # as frontmatter" has one definition here and is not re-guessed.
    m = _LEADING_FRONTMATTER_RE.match(content)
    if m is None:
        # Opens a block and never closes it. Not something YAML can be asked
        # about, and not something to report as a parse failure either: the
        # existing `truncated` metric is what covers a note cut off mid-write.
        return True
    try:
        import yaml
    except ImportError:      # pragma: no cover - declared dependency
        return True
    try:
        yaml.safe_load(m.group(1))
    except Exception:
        return False
    return True


def compose_note(title: str, content: str, date_str: str,
                 ai_generated: bool = True, extras: tuple = ()) -> str:
    """Build note text carrying exactly one YAML frontmatter block.

    Callers routinely include a full frontmatter block at the top of `content` —
    the AGENT_GUIDE's own "Content guidelines" section shows one — while this
    function also has generated fields to add. Concatenating both produced two
    stacked blocks, and since Obsidian parses only the first, every key the
    author actually wrote (subtitle, tags, aliases) silently became literal body
    text rendered after a horizontal rule.

    The caller's block is preserved verbatim rather than re-serialized, so block
    lists (`aliases:` with `- ` items) and any YAML this module doesn't model
    survive untouched. Generated keys are appended only where the caller did not
    already supply them — so an explicit `title:` in the content wins, which is
    what lets a note carry a short display title independent of its filename.
    """
    body = content.lstrip("\n")
    # `ai_generated` is a parameter rather than the constant "true" it was,
    # because the CLI's `note write` takes its content from a person — stdin or
    # --file — and stamped "false" by hand-rolling its own frontmatter instead
    # of coming through here. That divergence was what stopped `note write` from
    # being routed through the daemon like every other index write, and routing
    # it is the whole point: the CLI was opening ChromaDB as a second writer.
    #
    # This grants no new power. A caller supplying its own `ai_generated:` in
    # `content` already wins over the generated key by the merge rule below, so
    # the value was reachable; the parameter only makes it legible.
    generated = [
        ("title", yaml_quote_scalar(title)),
        ("date", date_str),
        ("ai_generated", "true" if ai_generated else "false"),
    ]
    # Proveniencia (memoria.py): quem escreveu, como pares ja serializados.
    generated.extend(extras)

    # An alias carrying the untruncated title, when the filename could not.
    # safe_filename cuts the stem at 50 characters, so a note titled "Palworld —
    # mapa completo dos locais de mods no sistema" lands on disk as
    # "...-Palworld — mapa completo dos locais de mods no.md" and a link written
    # with the real title finds nothing. Stripping the date prefix at resolution
    # time handles the common case; it cannot restore characters the filename
    # never held. Added only when truncation actually happened, so the ordinary
    # note does not carry an alias identical to its own name.
    if len(safe_filename(title)) < len(safe_filename(title, max_len=10**6)):
        # Duas formas, porque links reais aparecem nas duas e a comparacao e
        # literal: get_health_summary faz `key = link.lower()` e procura em
        # `resolvable`, sem tirar prefixo de data do ALVO. link_names_for_stem
        # tira a data do STEM, o que cobre o link sem data para uma nota nao
        # truncada, e nao ajuda em nada aqui.
        #
        # Medido neste vault: dos seis alvos quebrados que apontam para notas
        # reais, SEIS usam a forma com data ("2026-08-07-Dailies Sotéria ...").
        # Um alias so com o titulo nu nao resolveria nenhum deles, que era o
        # defeito da primeira versao desta correcao.
        aliases = [f"{date_str}-{title}", title]
        generated.append(("aliases",
                          "".join("\n  - " + yaml_quote_scalar(a) for a in aliases)))

    # A block-list value carries its own newline, so it must not get the space a
    # scalar needs after the colon — "aliases: \n" leaves trailing whitespace on
    # a line that every YAML linter and half the diff tools flag.
    def _emit(k, v):
        return f"{k}:{v}" if v.startswith("\n") else f"{k}: {v}"

    m = _LEADING_FRONTMATTER_RE.match(body)
    if not m:
        block = "\n".join(_emit(k, v) for k, v in generated)
        return f"---\n{block}\n---\n\n{body}"

    supplied = m.group(1)
    # Top-level keys only: indented lines and `- ` items belong to a block list.
    have = {
        line.split(":", 1)[0].strip().lower()
        for line in supplied.splitlines()
        if ":" in line and line[:1] not in (" ", "\t", "-")
    }
    additions = [_emit(k, v) for k, v in generated if k not in have]
    merged = supplied + ("\n" + "\n".join(additions) if additions else "")

    # `aliases` is the one generated key that must MERGE rather than defer.
    #
    # For every other key, "the caller wins" is right: an explicit `title:` is
    # how a note carries a short display name independent of its filename. But
    # the generated alias is not an opinion about naming, it is the bridge back
    # to a title the filename could not hold. Deferring to the caller's list
    # dropped it entirely, and the note became unlinkable by its own title.
    #
    # Measured on a real vault: two notes whose titles run past the 50-character
    # filename limit each supplied two descriptive aliases of their own, so
    # neither got the truncation alias, and both are linked-to by their full
    # titles from other notes. Those links resolve to nothing.
    if "aliases" in have:
        for chave, valor in generated:
            if chave == "aliases":
                for item in valor.strip().split("\n"):
                    item = item.strip().lstrip("- ").strip()
                    if item:
                        merged = _merge_alias(merged, item)
                break

    return f"---\n{merged}\n---\n\n{body[m.end():].lstrip(chr(10))}"


def _merge_alias(frontmatter: str, alias: str) -> str:
    """Add `alias` to an existing `aliases:` value, block-list or inline.

    The caller's block is preserved verbatim everywhere else in compose_note, so
    this inserts a line (or one bracket entry) rather than re-serialising YAML
    that this module does not model.
    """
    # O alias chega das duas formas: cru de um chamador, e JA CITADO quando vem
    # do bloco que `compose_note` gerou com yaml_quote_scalar. A funcao ja sabia
    # disso -- despia as aspas para COMPARAR -- e inseria a forma crua assim
    # mesmo. Citar os dois casos sem despir produziu `"\"Titulo\""`, alias
    # duplamente citado que nao resolve, e a suite existente pegou na hora.
    # Despir com yaml_unquote_scalar, que e o inverso exato de quem cita.
    cru = yaml_unquote_scalar(alias.strip())
    despido = cru.strip("'").lower()
    linhas = frontmatter.split("\n")
    for i, linha in enumerate(linhas):
        if not linha.lower().startswith("aliases:"):
            continue

        inline = linha.split(":", 1)[1].strip()
        if inline.startswith("[") and inline.endswith("]"):
            # aliases: [A, B]
            dentro = inline[1:-1].strip()
            existentes = {x.strip().strip('"').strip("'").lower()
                          for x in dentro.split(",") if x.strip()}
            if despido in existentes:
                return frontmatter
            # Citado, e nao interpolado cru. Um alias com virgula virava DOIS
            # aliases, um com `]` invalidava o bloco inteiro, e um com ": "
            # virava um dicionario dentro da lista. `yaml_quote_scalar` esta
            # quinze linhas acima neste mesmo arquivo e diz no docstring que
            # existe para isto.
            citado = yaml_quote_scalar(cru)
            novo_inline = f"[{dentro}, {citado}]" if dentro else f"[{citado}]"
            linhas[i] = f"aliases: {novo_inline}"
            return "\n".join(linhas)

        # aliases:\n  - "A"\n  - "B"
        j = i + 1
        while j < len(linhas) and (linhas[j].startswith((" ", "\t"))
                                   or linhas[j].lstrip().startswith("- ")):
            item = linhas[j].strip().lstrip("- ").strip().strip('"').strip("'").lower()
            if item == despido:
                return frontmatter
            j += 1
        # O ramo de bloco e imune a virgula e nao aos outros dois: ": " fazia o
        # item virar mapa, e `#` truncava no comentario ("Sprint #3 do time"
        # virava "Sprint"). Mesma citacao, pelos mesmos motivos.
        linhas.insert(j, f"  - {yaml_quote_scalar(cru)}")
        return "\n".join(linhas)
    return frontmatter


def ingested_link_stems(registro: dict) -> set[str]:
    """Nomes pelos quais um arquivo ingerido de fora do vault pode ser linkado.

    Le o registro de ingestao em vez de varrer disco: o registro ja guarda o
    caminho de cada arquivo indexado, entao a resposta sai sem tocar em 1.700
    arquivos espalhados por 23 fontes.

    O registro reflete a ULTIMA ingestao, nao o disco de agora, e isso e o
    comportamento correto: se um arquivo ainda nao foi ingerido, o
    `search_vault(scope='external')` tambem nao o encontra, entao o link
    realmente aponta para algo que o servidor nao serve. A checagem se cura
    sozinha quando a pasta e reingerida.

    Recebe o registro em vez de le-lo: quem le e o `vault`, que fica acima do
    `ingest` na hierarquia de modulos. Ler daqui fazia o `notes`, a camada mais
    baixa, depender do `ingest`, e fechava um ciclo de import.
    """

    nomes: set[str] = set()
    for entrada in registro.values():
        if not isinstance(entrada, dict):
            continue
        for caminho in (entrada.get("files") or {}):
            stem = Path(caminho).stem
            if stem:
                nomes.update(link_names_for_stem(stem))
    return nomes


def contar_notas_markdown(vault: Path, excluir: Path | None = None) -> int:
    """Quantos `.md` existem sob `vault`, ignorando a arvore de `excluir`.

    Mora aqui e nao no `VaultManager` por duas razoes. Contar arquivo de nota e
    assunto de identidade de nota, que e o que este modulo ja faz; e o
    `VaultManager` estava em exatamente 1800 linhas, o teto que
    `test_o_modulo_de_indice_encolheu_de_verdade` guarda, entao qualquer coisa
    que nao precise estar la nao deve estar.

    `excluir` existe para o indice ChromaDB, que vive dentro do vault e guarda
    `.md` proprios. Contar os dele infla a contagem com arquivo que nunca foi
    nota de ninguem.

    Custo medido em 25/09/2026 sobre o vault real, 8.967 arquivos: 0,164s a
    frio e 0,106s a quente. Quem chamar isto a cada `get_stats()` esta pagando
    esse preco por chamada, e `get_stats()` e chamado pelo `heartbeat`.
    """
    return sum(1 for caminho in vault.rglob("*.md")
               if excluir is None or excluir not in caminho.parents)


def external_link_targets(dirs) -> dict[str, "Path"]:
    """Nomes linkaveis de documentos que vivem FORA do vault.

    As memorias do Claude Code ficam em `~/.claude/projects/<projeto>/memory/`
    e sao linkadas das notas do vault. Sem isto elas contam como link quebrado
    para sempre: medido em 26/09/2026, eram **9 dos 9** links quebrados deste
    vault, todos apontando para quatro arquivos de memoria que existem e estao
    corretos.

    Mora aqui, e nao no `vault.py`, porque este modulo ja e o dono das regras de
    wikilink: `link_names_for_stem` e `_countable_wikilinks` estao nele. E
    porque o `vault.py` tem guarda de tamanho em 1800 linhas, que existe para
    impedir que ele volte a crescer, e essa guarda ja pegou esta mudanca.

    Diretorio inexistente e pulado sem levantar: um caminho velho no config nao
    pode derrubar a saude do vault.
    """
    from pathlib import Path

    alvos: dict[str, Path] = {}
    for bruto in (dirs or []):
        try:
            raiz = Path(bruto).expanduser()
            if not raiz.is_dir():
                continue
            for f in raiz.rglob("*.md"):
                for nome in link_names_for_stem(f.name[:-3]):
                    alvos.setdefault(nome, f)
        except OSError as e:
            logger.warning("external_link_dirs: %s ignorado (%s)", bruto, e)
    return alvos


def ler_nota(caminho) -> str:
    """O texto da nota: UTF-8, e cp1252 quando o arquivo nao e UTF-8.

    Nota salva por editor antigo do Windows chega em cp1252. Lida so como UTF-8, ela nunca entrava no
    indice (o reindex avisava e tentava de novo a cada rodada), sumia da saude sem aviso e derrubava o
    `alias_link_targets`, e com ele os links de todas as notas. cp1252 decodifica as aspas (0x92) e os
    acentos (0xe3) que estavam la; os 5 bytes que ele nao define viram o caractere de troca. A nota em UTF-8 com
    um byte estragado segue UTF-8 (ver `codificacao.decodificar`).
    """
    return decodificar(Path(caminho).read_bytes()).replace("\r\n", "\n").replace("\r", "\n")  # como no read_text


def ler_nota_para_gravar(caminho) -> str:
    """`ler_nota` de quem vai gravar o texto de volta: levanta ValueError se ele sairia trocado."""
    return decodificar_para_gravar(Path(caminho).read_bytes())


def ler_texto_de_fora(caminho) -> str:
    """O texto de um arquivo do usuario (do `_inbox` ou de uma pasta ingerida), na codificacao em que ele esta.

    Lido so como UTF-8 com `errors="replace"`, um `.txt` em cp1252 virava "Reuni\ufffdo" na nota e no indice, e um
    em UTF-16 (o "Unicode" do Bloco de Notas) gravava um NUL entre as letras, os dois sem erro (30/12/2026).
    """
    dados = Path(caminho).read_bytes()
    if dados[:2] in (b"\xff\xfe", b"\xfe\xff"):
        texto = dados.decode("utf-16", errors="replace")
    else:
        texto = decodificar(dados)
    return texto.replace("\r\n", "\n").replace("\r", "\n")


def nota_do_indice(vault_root, rel) -> "Path | None":
    """O arquivo da nota que um resultado de busca aponta, ou None se ele nao e nota deste vault.

    O arquivo ingerido fica no indice pelo caminho absoluto, e `vault / "/caminho"` e o proprio arquivo do
    usuario: a fusao e os backlinks escreviam nele (30/12/2026).
    """
    rel = str(rel or "")
    if not rel or PurePosixPath(rel).is_absolute() or PureWindowsPath(rel).is_absolute():
        return None
    if ".." in rel.replace("\\", "/").split("/"):
        return None
    f = Path(vault_root) / rel
    return f if f.is_file() else None


def mover_sem_sobrescrever(origem: Path, pasta: Path) -> Path:
    """Move `origem` para `pasta`, com -2, -3, ... no nome se ja houver um igual, e devolve onde ficou.

    `shutil.move` troca o que esta la: o segundo `relatorio.txt` do `_inbox` apagava o primeiro de `_processed`.
    """
    destino = Path(pasta) / origem.name
    n = 1
    while destino.exists() or destino.is_symlink():
        n += 1
        destino = Path(pasta) / f"{origem.stem}-{n}{origem.suffix}"
    try:
        shutil.move(str(origem), str(destino))
    except OSError:
        # Sem poder renomear, o `move` copia e so depois apaga a origem. Se ela ficou, a copia sai: ficava mais uma
        # em `_processed` a cada rodada.
        if origem.exists():
            destino.unlink(missing_ok=True)
        raise
    return destino


#: Uma chave de primeiro nivel do frontmatter, com ou sem aspas.
_CHAVE_YAML = re.compile(r"([^\s:#-][^:]*):(?:\s|$)")


def _blocos_do_frontmatter(fm: str) -> dict[str, str]:
    """{chave: linhas dela como estao escritas}, com as listas e textos de varias linhas junto da chave.

    O comentario tem um bloco so dele, e a linha antes da primeira chave tambem: nada do que esta entre as cercas
    some quando os blocos sao juntados de novo.
    """
    blocos: dict[str, str] = {}
    chave = ""
    linhas = fm.splitlines()
    for i, linha in enumerate(linhas):
        m = _CHAVE_YAML.match(linha)
        nova = m.group(1).strip().strip("\"'") if m else ""
        if linha.startswith("#"):
            # Comentario no meio de uma lista e da chave da lista: separado, ele levava os itens embora.
            depois = next((x for x in linhas[i + 1:] if x.strip() and not x.startswith("#")), "")
            nova = linha if not depois or _CHAVE_YAML.match(depois) else ""
        if nova and nova not in blocos:
            chave = nova
            blocos[chave] = linha
        else:
            blocos[chave] = f"{blocos[chave]}\n{linha}" if chave in blocos else linha
    return blocos


def partir_frontmatter(texto: str) -> tuple[str, str]:
    """(frontmatter sem as cercas, corpo); frontmatter vazio se a nota nao tem um.

    Texto entre duas reguas `---` no comeco do arquivo nao e frontmatter: a primeira linha dele nao e uma chave.
    Tomado por um, ele sumia da nota sem erro nenhum (30/12/2026).
    """
    if texto.startswith("---\n"):
        fim = texto.find("\n---\n", 3)
        linhas = [x for x in texto[4:max(fim, 3) + 1].splitlines() if x.strip()]
        primeira = next((x for x in linhas if not x.startswith("#")), "")
        if fim != -1 and (not linhas or _CHAVE_YAML.match(primeira)):
            return texto[4:fim + 1].rstrip("\n"), texto[fim + 5:]
    return "", texto


def herdar_frontmatter(texto: str, fm_origem: str, *, vence: bool = False, fora=()) -> str:
    """`texto` com as chaves de `fm_origem` que lhe faltam; com `vence`, a de origem troca a que ja existe."""
    fm, corpo = partir_frontmatter(texto)
    blocos = _blocos_do_frontmatter(fm)
    antes = dict(blocos)
    for chave, linhas in _blocos_do_frontmatter(fm_origem).items():
        if chave not in fora and (vence or chave not in blocos):
            blocos[chave] = linhas
    if blocos == antes:
        return texto
    return "---\n" + "\n".join(blocos.values()) + "\n---\n" + (corpo if fm else "\n" + corpo)


def alias_link_targets(vault_root, folders) -> dict[str, "Path"]:
    """Nomes declarados em `aliases:` no frontmatter das notas gerenciadas.

    Uma nota que declara `aliases: [Command Center]` e alcancavel por esse
    nome, e ignorar isso produz link quebrado falso. Mora aqui pelo mesmo
    motivo de `external_link_targets`: resolucao de wikilink e assunto deste
    modulo, e o `vault.py` tem guarda de tamanho que existe para nao deixa-lo
    voltar a crescer.

    Arquivo ilegivel e pulado: um `.md` com byte invalido nao pode derrubar a
    contagem de saude do vault inteiro.
    """
    from pathlib import Path

    alvos: dict[str, Path] = {}
    for pasta in folders:
        raiz = Path(vault_root) / pasta
        if not raiz.exists():
            continue
        for f in raiz.rglob("*.md"):
            try:
                conteudo = ler_nota(f)
            except OSError:
                continue
            for alias in frontmatter_aliases(conteudo):
                alvos.setdefault(nome_de_link(alias), f)
    return alvos


def problemas_declarados(fm: dict) -> list[str]:
    """Os `quality_issues` que o proprio organizer gravou no frontmatter.

    O `organizer` ja marca defeito de conteudo ali desde sempre, e nada lia.
    Medido no vault em 26/09/2026: duas notas com `quality_issues:
    ["prompt_leak"]` cujo corpo E o template de prompt, sob titulos que
    prometem conteudo ("Relatorio do job noturno", "Validacao tecnica dos
    Agentes PMO"). As duas passavam por **saudaveis** no passe de saude, porque
    declaram `quality_score: 0.7`, acima do corte de 0,5, e `needs_review:
    false`.

    O detector marcava e ninguem lia. Esta funcao e a leitura.

    O valor no frontmatter e uma lista em JSON dentro de uma string, porque o
    `_parse_frontmatter` deste projeto divide a linha no primeiro dois-pontos e
    nao interpreta tipo. Formato que nao abre vira lista vazia: um frontmatter
    torto nao pode derrubar o passe de saude do vault inteiro, que e a mesma
    regra que o resto deste modulo segue.
    """
    import json as _json

    bruto = (fm or {}).get("quality_issues")
    if not bruto:
        return []
    if isinstance(bruto, list):
        return [str(x).strip() for x in bruto if str(x).strip()]
    texto = str(bruto).strip()
    try:
        carga = _json.loads(texto)
        if isinstance(carga, list):
            return [str(x).strip() for x in carga if str(x).strip()]
        return [str(carga).strip()] if str(carga).strip() else []
    except Exception:
        # `[a, b]` sem aspas, ou texto solto: ainda da para nomear o problema.
        limpo = texto.strip("[]").replace('"', "").replace("'", "")
        return [p.strip() for p in limpo.split(",") if p.strip()]


ESTADO_DO_INDICE = ".chroma_index.json"


def caminho_do_estado(vault: Path) -> Path:
    return Path(vault) / ESTADO_DO_INDICE


def carregar_estado(caminho: Path) -> dict:
    """Devolve {} para arquivo ausente ou ilegivel, avisando no segundo caso.

    Responder {} e correto: toda nota parece sem carimbo e o proximo passe a
    reembute, o que e lento e nao errado. O que nao pode e ser silencioso, que
    era o comportamento antes, porque o SINTOMA e um reindex "incremental" que
    roda por minutos sem nada dizendo por que.
    """
    caminho = Path(caminho)
    if caminho.exists():
        try:
            return json.loads(caminho.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(
                "estado do indice em %s ilegivel (%s): toda nota sera tratada "
                "como sem carimbo e reembutida no proximo reindex", caminho, e)
    return {}


def gravar_estado(caminho: Path, estado: dict) -> None:
    """Escrita atomica, com temporario UNICO por processo e thread.

    O nome fixo `.json.tmp` era compartilhado: sob trava isso nao morde, mas o
    temporario e a ultima linha de defesa de quem grave este arquivo por um
    caminho que a trava nao cubra, e um nome unico custa uma linha.
    """
    caminho = Path(caminho)
    tmp = caminho.with_suffix(f".json.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(estado, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        substituir(tmp, caminho)
    except Exception as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        logger.warning("nao foi possivel gravar o estado do indice: %s", e)


def atualizar_estado(caminho: Path, modificar) -> dict:
    """Ler, modificar e gravar sob UMA trava, que e o ponto desta funcao.

    `modificar` recebe o estado em disco e devolve o que vai ser gravado.

    Quando a trava nao sai no tempo de espera, o ciclo roda sem ela e avisa: um
    carimbo perdido custa reembutir a nota, e derrubar a escrita da nota (ou o
    fim de uma sessao) por causa de um carimbo seria pior que o defeito.
    """
    caminho = Path(caminho)
    try:
        return locking.ler_modificar_escrever(
            caminho,
            ler=lambda: carregar_estado(caminho),
            escrever=lambda novo: gravar_estado(caminho, novo),
            modificar=modificar,
        )
    except locking.TravaIndisponivel as e:
        logger.warning("%s: seguindo sem trava, um carimbo pode se perder", e)
        novo = modificar(carregar_estado(caminho))
        gravar_estado(caminho, novo)
        return novo


# ── classificacao por caminho (antes em VaultManager) ────────────────────────

#: Segmento do caminho sob o qual o graph_build arquiva os artigos gerados.
GENERATED_SEGMENT = "graphs"

#: "<data>-Code Graph Report - <grafo>.md", escrito pelo graphbridge. Aceita
#: hifen e travessao, nessa ordem: o produtor passou a escrever hifen em
#: 26/09/2026 (a regra da casa proibe travessao em nota), e as 13 notas ja
#: gravadas tem travessao no nome. Aceitar so a forma nova faria essas 13
#: cairem no `scope='notes'` e poluirem a busca padrao com relatorio de grafo.
#: O travessao sai daqui quando nao houver mais nota antiga: e um contrato com
#: dado ja gravado, nao preferencia de estilo.
REPORT_STEM_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-Code Graph Report [-\u2014] (?P<graph>.+)\.md$")

#: Transcricao de reuniao em portugues: `...-transcricao.md` e `... (transcricao).md`.
#: Medido em 27/09 sobre o indice real: 56 notas, 684 linhas, estavam como
#: "curated" e escapavam do peso de transcricao. Ancorado no FIM do nome, para
#: uma nota curada que so fala de uma transcricao continuar curada.
TRANSCRICAO_NO_NOME = re.compile(r"(^|[-_ (])transcri[cç][aã]o\)?$", re.IGNORECASE)


def classificar_caminho(rel_path: str) -> tuple[str, str]:
    """(kind, nome do grafo) de uma nota pelo caminho relativo ao vault.

    Artigo gerado mora em ``<pasta>/graphs/<grafo>/<stem>.md``. O relatorio do
    graph_build fica no topo da pasta de proposito (e a porta de entrada que o
    graphbridge cria), entao e reconhecido pelo nome: antes dava 5 relatorios
    como notas escritas a mao no grafo de conhecimento do painel.
    """
    parts = [p for p in str(rel_path).replace("\\", "/").split("/") if p]
    if len(parts) >= 3 and parts[1] == GENERATED_SEGMENT:
        return "generated", parts[2]
    if len(parts) == 2:
        m = REPORT_STEM_RE.match(parts[1])
        if m:
            return "generated", m.group("graph")
    return "note", ""


def classificar_subtipo(rel_path: str, content: str = "") -> str:
    """'transcript', 'chat', 'generated' ou 'curated'."""
    kind, _ = classificar_caminho(rel_path)
    if kind == "generated":
        return "generated"
    p_lower = str(rel_path).lower()
    if "transcript-" in p_lower or "session-transcript" in content[:600]:
        return "transcript"
    if TRANSCRICAO_NO_NOME.search(Path(str(rel_path)).stem):
        return "transcript"
    if "chat-" in p_lower or "claude-ai-export" in content[:600]:
        return "chat"
    return "curated"
