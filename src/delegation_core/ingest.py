"""
ingest.py : External folder ingestion (field deployment C).

Index files from any path without moving or modifying them.
Uses embeddings.chunk_text for long documents and persists an ingestion registry
so re-runs are safe (upsert semantics, no duplicates).

New in v0.2.
"""

import fnmatch
import json
import logging
import os
import re
import tempfile
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import erros
from .config import CONFIG_DIR
from .locking import arquivo_travado
from .embeddings import chunk_text, effective_chunk_chars
from .notes import client_from_path
from .arquivos_json import substituir

logger = logging.getLogger("ingest")

_REGISTRY_FILE = CONFIG_DIR / "ingested_sources.json"

#: Extensions that mean "this was a codebase, not a document folder": used only
#: to phrase the hint, not to decide what gets indexed.
_CODE_HINT_EXTS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".kt", ".scala",
    ".lua", ".zig", ".ex", ".exs", ".dart", ".vue", ".svelte", ".sh", ".sql",
})


class RegistroIlegivel(OSError):
    """O ingested_sources.json existe e nao deu para ler. Quem ia gravar para aqui.

    Ate 22/12/2026 quem gravava lia com a mesma leitura de quem so consulta, que devolve `{}` em
    qualquer falha: com o arquivo truncado ou com UMA leitura negada, o `ingest` reembutia a fonte
    inteira e trocava o registro de todas as fontes por uma entrada so, e o `forget` gravava `{}`
    por cima. A mesma classe do `ArmazemIlegivel` do tracker.py; `transitorio` separa a leitura
    negada agora (tentar de novo resolve) do conteudo que nao se le.
    """

    def __init__(self, mensagem: str, transitorio: bool):
        super().__init__(mensagem)
        self.transitorio = transitorio


def _erro_do_registro(e: RegistroIlegivel) -> dict:
    """A resposta de `ingest` e `forget` quando o registro existe e nao da para ler: nada foi feito."""
    return erros.indisponivel(str(e)) if e.transitorio else erros.falha(str(e))


def _load_registry(para_gravar: bool = False) -> dict:
    """O registro de ingestao, ou dicionario vazio quando o arquivo nao serve.

    `para_gravar`: quem vai gravar o registro de volta. Para esse, arquivo que
    existe e nao da para ler levanta `RegistroIlegivel` no lugar de virar
    dicionario vazio. Arquivo ausente ou em branco nao guarda fonte nenhuma e
    segue como dicionario vazio para todo mundo.

    A checagem de TIPO existe porque tratar so "nao parseia" deixa passar o caso
    pior: um JSON valido do tipo errado. MEDIDO antes desta guarda, com todo
    chamador fazendo `registry[caminho] = ...`:

        ["uma","lista"]  -> list  -> TypeError: list indices must be integers
        "uma string"     -> str   -> TypeError: 'str' object does not support
        42               -> int   -> TypeError: 'int' object does not support

    E o TERCEIRO armazem JSON deste projeto a receber a mesma guarda hoje:
    `jobs.py` e `localqueue.py` ja a tinham, `tracker.py` ganhou de manha e este
    ficou de fora da contagem. O `ingested_sources.json` desta maquina tem
    645 KB e 23 caminhos indexados.

    Descarta em voz alta: perder 23 caminhos em silencio faz o proximo
    `ingest_folder` reindexar tudo sem ninguem entender por que.
    """
    if not _REGISTRY_FILE.exists():
        return {}
    try:
        texto = _REGISTRY_FILE.read_text(encoding="utf-8")
        dados = json.loads(texto) if texto.strip() or not para_gravar else {}
    except Exception as e:
        if para_gravar:
            transitorio = isinstance(e, OSError)
            raise RegistroIlegivel(
                f"ingest registry at {_REGISTRY_FILE} exists but could not be read ({e}); nothing was "
                "written. " + ("Try again." if transitorio else "Fix the file or move it aside, then try again."),
                transitorio) from e
        logger.warning("ingest registry unreadable (%s) - starting empty", e)
        return {}
    if not isinstance(dados, dict):
        logger.warning(
            "ingest registry at %s holds %s, not a dict - ignoring it. The file "
            "was not deleted; move it aside if the content matters.",
            _REGISTRY_FILE, type(dados).__name__)
        return {}
    return dados


def _atomic_write_registry(registry: dict):
    target_dir = _REGISTRY_FILE.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=str(target_dir), delete=False, encoding="utf-8") as tf:
            json.dump(registry, tf, indent=2)
            tmp = tf.name
        substituir(tmp, str(_REGISTRY_FILE))
    except Exception as e:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        logger.warning("Could not save ingest registry: %s", e)


def _save_registry(registry: dict):
    _atomic_write_registry(registry)


def _update_source_entry(source_key: str, entry: dict):
    """Acrescenta uma entrada ao registro, sob trava.

    A trava e o que separa este ciclo de um update perdido. `_load_registry`
    seguido de `_atomic_write_registry` ja era atomico NA ESCRITA, e mesmo
    assim duas ingestoes concorrentes em 31/08/2026 apagaram as entradas de
    duas fontes: cada uma leu antes da outra gravar. Escrita atomica
    garante arquivo inteiro, nao garante que quem leu antes ainda esteja nele.
    """
    try:
        with arquivo_travado(_REGISTRY_FILE):
            fresh = _load_registry(para_gravar=True)
            fresh[source_key] = entry
            _atomic_write_registry(fresh)
    except Exception as e:
        logger.warning("Could not update registry entry for %s: %s", source_key, e)


def _caminho_nfc(caminho) -> str:
    """Caminho em NFC.

    O macOS pode devolver nomes de pasta em NFD (o "c" seguido do cedilha
    combinante) e o parametro de quem chama costuma vir em NFC. As duas
    grafias aparecem iguais na tela e sao strings diferentes: medido em
    21/11/2026 num Mac, `ingest_forget` respondia `removed_chunks: 0` com
    30.300 trechos em 1.560 caminhos mortos de uma pasta "Capacitacao".
    """
    return unicodedata.normalize("NFC", str(caminho))


def _remove_source_entry(source_key: str) -> bool:
    """Tira uma entrada do registro, sob a mesma trava do acrescimo.

    Remover sem trava perde update do mesmo jeito que acrescentar: um
    `ingest_forget` correndo junto de um `ingest_folder` pode ressuscitar o
    que acabou de ser removido, ou levar junto o que acabou de ser gravado.

    A chave exata vence. So quando ela nao esta no registro a busca aceita
    outra forma Unicode do mesmo caminho: no Linux e no Windows dois nomes
    que diferem so na forma podem coexistir, e o pedido por um nao deve
    levar o outro.
    """
    try:
        with arquivo_travado(_REGISTRY_FILE):
            fresh = _load_registry(para_gravar=True)
            if source_key in fresh:
                chaves = [source_key]
            else:
                alvo = _caminho_nfc(source_key)
                chaves = [k for k in fresh if _caminho_nfc(k) == alvo]
            had_entry = bool(chaves)
            for chave in chaves:
                del fresh[chave]
            _atomic_write_registry(fresh)
        return had_entry
    except Exception as e:
        logger.warning("Could not remove registry entry for %s: %s", source_key, e)
        return False


def _remove_file_entries(grafias: set) -> int:
    """Tira do mapa `files` de cada fonte os arquivos em `grafias` ou abaixo delas, sob a trava.

    Sem isto, `forget` de um arquivo apagado dentro de uma fonte que existe
    tirava os trechos do indice e deixava o arquivo no carimbo da fonte. O
    `ingest_status` seguia relatando o arquivo como sumido e mandando rodar o
    mesmo `ingest_forget`, que nao mudava nada. Medido no servidor gss em
    10/12/2026: 19 arquivos esquecidos, 1 a 83 trechos removidos de cada, e o
    `missing_file_count` continuou 19. Devolve quantos carimbos sairam.
    """
    # As chaves do `files` sao str(Path): no Windows, com "\\". O fork so roda em Linux e
    # cortava so por "/"; no Office, forget de uma subpasta no Windows deixava os carimbos de dentro.
    seps = {"/", os.sep}
    alvos = {_caminho_nfc(g).rstrip("/" + os.sep) for g in grafias}

    def _alvo(caminho: str) -> bool:
        c = _caminho_nfc(caminho)
        return any(c == a or any(c.startswith(a + s) for s in seps) for a in alvos)

    removidos = 0
    try:
        with arquivo_travado(_REGISTRY_FILE):
            fresh = _load_registry(para_gravar=True)
            for entry in fresh.values():
                files = entry.get("files") if isinstance(entry, dict) else None
                if not isinstance(files, dict):
                    continue
                alcancados = [c for c in files if _alvo(c)]
                for caminho in alcancados:
                    del files[caminho]
                    removidos += 1
                if alcancados:
                    # O arquivo que ficou sem linha por repetir o esquecido volta a ser lido na proxima ingestao.
                    for caminho in [c for c, v in files.items() if isinstance(v, (list, tuple)) and len(v) >= 3]:
                        del files[caminho]
            if removidos:
                _atomic_write_registry(fresh)
    except Exception as e:
        logger.warning("Could not remove file entries for %s: %s", sorted(grafias), e)
    return removidos


def _ids_da_fonte(linhas, grafias, pais, forma) -> list:
    """Ids das linhas que pertencem a fonte, com os caminhos passados por `forma`.

    Pertence quem tem `source_folder` igual a uma das grafias ou `path` igual
    a uma base ou contido nela (contencao por diretorio, nao `startswith`:
    "Capacitacao2" nao e atingida por um pedido sobre "Capacitacao").
    """
    alvos = {forma(g) for g in grafias}
    bases = [Path(forma(b)) for b in pais]
    ids = []
    for doc_id, meta in linhas:
        meta = meta or {}
        if forma(meta.get("source_folder") or "") in alvos:
            ids.append(doc_id)
            continue
        p_str = meta.get("path", "")
        if p_str:
            try:
                p = Path(forma(p_str))
                if any(p == base or base in p.parents for base in bases):
                    ids.append(doc_id)
            except Exception:
                pass
    return ids


def fontes_do_indice(chroma_dir: Path) -> dict[str, dict[str, str]]:
    """As fontes ingeridas que um indice guarda: {fonte: {arquivo: ingested_at}}.

    Lido do `chroma.sqlite3` com o sqlite da biblioteca padrao, em modo so
    leitura, e nao pelo chromadb. E o que permite ler um indice que trava ou
    derruba quem o abre pelo chromadb (o defeito vive no HNSW e no runtime em
    Rust, nao nas tabelas), e ler o indice vivo sem ser um segundo escritor
    ao lado do daemon.

    Cada linha externa carrega `source_folder`, `path` e `ingested_at`
    (ver `ingest`), entao o indice sabe tudo o que o registro sabia, menos
    `recursive` e `exclude`.
    """
    import sqlite3

    sqlite_idx = Path(chroma_dir) / "indice.db"
    if sqlite_idx.exists():
        return _fontes_do_indice_sqlite(sqlite_idx)
    banco = Path(chroma_dir) / "chroma.sqlite3"
    if not banco.exists():
        return {}
    conexao = sqlite3.connect(f"file:{banco}?mode=ro", uri=True, timeout=30)
    try:
        linhas = conexao.execute(
            "SELECT id, key, string_value FROM embedding_metadata "
            "WHERE key IN ('source_folder', 'path', 'ingested_at', 'is_external')"
        ).fetchall()
    finally:
        conexao.close()

    por_linha: dict[int, dict[str, str]] = {}
    for linha_id, chave, valor in linhas:
        por_linha.setdefault(linha_id, {})[chave] = valor
    fontes: dict[str, dict[str, str]] = {}
    for meta in por_linha.values():
        if str(meta.get("is_external", "")).lower() != "true":
            continue
        fonte, arquivo = meta.get("source_folder"), meta.get("path")
        if not fonte or not arquivo:
            continue
        arquivos = fontes.setdefault(fonte, {})
        # Um arquivo em chunks tem uma linha por chunk, todas com o mesmo
        # ingested_at; o maior cobre o caso de reingestao parcial.
        arquivos[arquivo] = max(arquivos.get(arquivo, ""), meta.get("ingested_at") or "")
    return fontes


def _fontes_do_indice_sqlite(banco: Path) -> dict[str, dict[str, str]]:
    """O mesmo que `fontes_do_indice`, para o indice SQLite (indice_sqlite.py)."""
    import sqlite3

    conexao = sqlite3.connect(f"file:{banco}?mode=ro", uri=True, timeout=30)
    try:
        linhas = conexao.execute(
            "SELECT json_extract(meta,'$.source_folder'), json_extract(meta,'$.path'), "
            "json_extract(meta,'$.ingested_at') FROM chunks "
            "WHERE json_extract(meta,'$.is_external')='true'").fetchall()
    finally:
        conexao.close()
    fontes: dict[str, dict[str, str]] = {}
    for fonte, arquivo, em in linhas:
        if not fonte or not arquivo:
            continue
        arquivos = fontes.setdefault(fonte, {})
        arquivos[arquivo] = max(arquivos.get(arquivo, ""), em or "")
    return fontes


def reconstruir_registro_do_indice(chroma_dir: Path, carimbar_arquivos: bool) -> dict:
    """Devolve as fontes do indice em `chroma_dir` somadas ao registro atual.

    Existe porque em 29/09/2026 um teste gravou por cima do registro real em
    duas maquinas (ver tests/test_guarda_de_estado.py), e o registro e a unica
    coisa que diz quais fontes reingerir. O indice diz a mesma coisa, e estava
    intacto: a reconstrucao le a lista dele, sem restaurar backup nenhum.

    Entradas que o registro ja tem ficam como estao: e nelas que moram
    `recursive` e `exclude`, que o indice nao guarda. Fonte que so o indice
    conhece entra com `recursive: True`, o padrao de `ingest`.

    `carimbar_arquivos`: True quando `chroma_dir` e o indice que vai continuar
    em uso. Cada arquivo presente que nao mudou desde o `ingested_at` recebe o
    carimbo de mtime e tamanho, e o proximo `ingest` o pula; um arquivo que
    mudou fica sem carimbo e e reembutido. False quando o indice esta em
    quarentena: as linhas dele nao existem no indice novo, entao nenhum
    carimbo pode dizer que existem.
    """
    registro = _load_registry()
    fontes = fontes_do_indice(chroma_dir)
    novas = 0
    for fonte, arquivos in fontes.items():
        entrada = registro.get(fonte)
        if not isinstance(entrada, dict):
            entrada = {"recursive": True, "exclude": None, "files": {},
                       "reconstruido_do_indice": True}
            registro[fonte] = entrada
            novas += 1
        if not carimbar_arquivos:
            continue
        carimbos = entrada.setdefault("files", {})
        for arquivo, ingerido_em in arquivos.items():
            if arquivo in carimbos:
                continue
            try:
                st = Path(arquivo).stat()
                momento = datetime.fromisoformat(ingerido_em).timestamp()
            except (OSError, ValueError):
                continue
            if st.st_mtime <= momento:
                carimbos[arquivo] = [st.st_mtime, st.st_size]
    logger.info("Registro de ingestao reconstruido de %s: %d fontes no indice, %d novas",
                chroma_dir, len(fontes), novas)
    return registro


def _paged_get(collection, limit: int = 5000, **kwargs) -> dict:
    """Safely get rows from ChromaDB in batches to prevent SQLite 'too many SQL variables'."""
    offset = 0
    all_ids = []
    all_metas = []
    try:
        while True:
            chunk = collection.get(limit=limit, offset=offset, **kwargs)
            ids = chunk.get("ids") or []
            if not ids:
                break
            all_ids.extend(ids)
            if "metadatas" in kwargs.get("include", []):
                all_metas.extend(chunk.get("metadatas") or [])
            if len(ids) < limit:
                break
            offset += len(ids)
        return {"ids": all_ids, "metadatas": all_metas}
    except TypeError:
        # Fallback for test mocks or collection wrappers that don't support limit/offset
        return collection.get(**kwargs)


def is_excluded(path: Path, source: Path, patterns: list[str]) -> bool:
    """Whether a glob pattern from `exclude` keeps this file out.

    Matched against three shapes, because callers reach for all three and a
    pattern that quietly matches nothing looks exactly like a clean folder:
    the path relative to source (`Logs/*`), the file name (`*.log`), and any
    single path component (`Logs`).
    """
    if not patterns:
        return False
    try:
        rel = path.relative_to(source).as_posix()
    except ValueError:
        rel = path.name
    parts = rel.split("/")
    for p in patterns:
        if fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(path.name, p):
            return True
        if any(fnmatch.fnmatch(part, p) for part in parts):
            return True
    return False


#: O aviso que o `extractor` poe na tabela cortada (500 linhas de CSV, 200 de cada aba).
_CORTADO = re.compile(r"\*\((?:table|sheet) truncated at \d+ rows\)\*")


def _excluido_por_dentro(path: Path, source: Path, patterns: list[str]) -> bool:
    """`is_excluded` do arquivo ou de uma pasta acima dele, dentro de `source`: a varredura corta a pasta inteira."""
    if not patterns or source not in path.parents:
        return False
    return any(is_excluded(p, source, patterns) for p in (path, *path.parents) if source in p.parents)


def raizes_de_sessao_de_agentes() -> list[Path]:
    """Pastas onde Claude Code e Codex guardam a transcricao bruta de cada sessao.

    O hook de fim de sessao ja leva um resumo e a transcricao para `Sessions/`
    no vault. Ingerir estas pastas como fonte externa duplica o conteudo e
    enche a busca de arquivos de configuracao e de ferramenta, medido em
    2026-11-04 num Mac com 1.824 trechos assim no indice.
    """
    casa = Path.home()
    return [casa / ".claude" / "projects", casa / ".codex" / "sessions"]


def _raiz_de_sessao_que_contem(caminho: Path) -> Path | None:
    """A raiz de sessao de agente que contem `caminho` (ou e ele), se houver."""
    alvo = caminho.resolve()
    for raiz in raizes_de_sessao_de_agentes():
        raiz = raiz.resolve()
        if alvo == raiz or raiz in alvo.parents:
            return raiz
    return None


def _source_paths(entry: dict) -> list[dict]:
    """Expand one logical source into its physical paths.

    ``path`` remains the backwards-compatible shorthand. ``paths`` lets one
    named source group multiple roots, with per-path options overriding the
    source defaults while exclusions remain additive.
    """
    if not isinstance(entry, dict):
        return []
    if str(entry.get("path", "")).strip():
        return [{"path": str(entry["path"]), "recursive": entry.get("recursive", True),
                 "exclude": entry.get("exclude", [])}]
    raw_paths = entry.get("paths", [])
    if not isinstance(raw_paths, list):
        return []
    result = []
    for item in raw_paths:
        if not isinstance(item, dict) or not str(item.get("path", "")).strip():
            continue
        result.append({
            "path": str(item["path"]),
            "recursive": item.get("recursive", entry.get("recursive", True)),
            "exclude": _merge_patterns(entry.get("exclude", []), item.get("exclude", [])),
        })
    return result


def _configured_sources(cfg) -> list[dict]:
    """Return source entries having at least one usable physical path."""
    raw = getattr(cfg, "ingest_sources", [])
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict) and _source_paths(entry)]


def _has_source_policy(cfg) -> bool:
    """A non-empty configured list is an allow-list even if an entry is malformed."""
    raw = getattr(cfg, "ingest_sources", [])
    return isinstance(raw, list) and bool(raw)


def _merge_patterns(*groups) -> list[str]:
    """Combine configured and per-run patterns without changing their order."""
    merged = []
    for group in groups:
        if not isinstance(group, list):
            continue
        for pattern in group:
            if isinstance(pattern, str) and pattern.strip() and pattern not in merged:
                merged.append(pattern)
    return merged


def _soltar_dependentes_de_outras_fontes(caminhos: set[str], esta: str) -> dict[str, list[str]]:
    """Nas outras fontes que tambem tem estes arquivos, tira o carimbo deles e das copias que contavam com o texto deles.

    Devolve {fonte: [copias]}. Com o carimbo "duplicate" a copia nao seria relida nunca mais, e o texto dela sumia da busca.
    """
    soltos = {}
    try:
        with arquivo_travado(_REGISTRY_FILE):  # ler e gravar sob a mesma trava: outra ingestao pode estar no meio
            registro = _load_registry(para_gravar=True)
            for fonte, meta in registro.items():
                arquivos = meta.get("files") if isinstance(meta, dict) else None
                if fonte == esta or not isinstance(arquivos, dict) or not caminhos & arquivos.keys():
                    continue
                copias = [k for k, c in arquivos.items() if isinstance(c, (list, tuple)) and len(c) >= 3]
                meta["files"] = {k: c for k, c in arquivos.items() if k not in caminhos and k not in copias}
                soltos[fonte] = copias
            if soltos:
                _atomic_write_registry(registro)
    except Exception as e:  # noqa: BLE001 - como em _update_source_entry: a ingestao ja terminou
        logger.warning("Could not release the copies in other sources: %s", e)
        return {}
    return {fonte: copias for fonte, copias in soltos.items() if copias}


def _fonte_pai_registrada(source: Path, registry: dict) -> str | None:
    """Se `source` e um arquivo contido numa pasta ja registrada, devolve a pasta mais especifica.

    Evita que ingerir um arquivo avulso (ex.: reingerir um PDF especifico com `--force`)
    crie uma fonte separada de arquivo unico no registro e troque o `source_folder`
    dos chunks no indice, o que fazia a pasta pai e o arquivo disputarem a posse.
    """
    if not source.is_file() or not isinstance(registry, dict):
        return None
    source_str = str(source)
    if source_str in registry:
        return None
    melhor: tuple[int, str] | None = None
    for chave in registry:
        try:
            pasta = Path(chave).expanduser().resolve()
        except (OSError, ValueError):
            continue
        if pasta != source and pasta in source.parents:
            profundidade = len(pasta.parts)
            if melhor is None or profundidade > melhor[0]:
                melhor = (profundidade, chave)
    return melhor[1] if melhor is not None else None


# Rewind e retomada de sessao: o app grava de novo, num arquivo novo ou no mesmo,
# um trecho que ja estava gravado. Medido em 28/10/2026 numa maquina de colega:
# 62 de 222 transcricoes tinham 90% ou mais das linhas repetidas de outra. A
# repeticao raramente cai alinhada com os trechos de chunk_text (a sobreposicao
# desloca as fronteiras), entao comparar trechos inteiros descartava 0 de uma
# copia integral. A comparacao e por janela de linhas seguidas, antes de cortar.
_DEDUP_JANELA_CHARS = 200
# So texto corrido. CSV e HTML repetem linhas por natureza (cabecalho, menu), e
# PDF e Office vem de extracao, onde a duplicata nao e de rewind.
_DEDUP_SUFIXOS = frozenset({".md", ".markdown", ".mdx", ".txt", ".text"})


def _janelas_de_linhas(normas: list[str], janela_chars: int):
    """Para cada linha inicial, a menor sequencia de linhas seguidas com `janela_chars` ou mais.

    Devolve (inicio, fim_exclusivo, chave). Texto mais curto que uma janela nao
    gera janela nenhuma, entao frases curtas que se repetem de verdade ("ok",
    "Sim.") nunca contam como duplicata sozinhas.
    """
    import hashlib
    n = len(normas)
    fim = 0
    soma = 0
    for ini in range(n):
        while fim < n and soma < janela_chars:
            soma += len(normas[fim]) + 1
            fim += 1
        if soma < janela_chars:
            return
        chave = hashlib.blake2b("\n".join(normas[ini:fim]).encode("utf-8"), digest_size=8).digest()
        yield ini, fim, chave
        soma -= len(normas[ini]) + 1


def _linhas_de(texto: str) -> set[str]:
    """As linhas do texto como o deduplicador as compara."""
    return set(DeduplicadorDeTexto._linhas(texto)[2])


def _perdeu_linhas(indexado: str, novo: str) -> bool:
    """Alguma linha que o indice guarda deste arquivo saiu dele? Pedaco de linha (o corte dos trechos) nao conta."""
    faltam = _linhas_de(indexado) - _linhas_de(novo)
    if not faltam:
        return False
    corrido = " ".join(novo.split()).casefold()
    return any(linha not in corrido for linha in faltam)


class DeduplicadorDeTexto:
    """Tira de um texto as sequencias de linhas que ja apareceram antes na mesma fonte.

    Uma instancia vale para uma chamada de ingest(): os arquivos passam em ordem
    de modificacao, e a primeira copia de cada trecho fica. Linhas em branco e
    espacos nao contam, e maiusculas e minusculas sao iguais.
    """

    def __init__(self, janela_chars: int = _DEDUP_JANELA_CHARS):
        self._janela = janela_chars
        self._vistas: set[bytes] = set()

    @staticmethod
    def _linhas(conteudo: str) -> tuple[list[str], list[int], list[str]]:
        linhas = conteudo.splitlines(keepends=True)
        idx = []
        normas = []
        for i, linha in enumerate(linhas):
            norma = " ".join(linha.split()).casefold()
            if norma:
                idx.append(i)
                normas.append(norma)
        return linhas, idx, normas

    def semear(self, conteudo: str) -> None:
        """Registra um texto ja indexado (arquivo pulado por nao ter mudado)."""
        _linhas, _idx, normas = self._linhas(conteudo)
        for _ini, _fim, chave in _janelas_de_linhas(normas, self._janela):
            self._vistas.add(chave)

    def filtrar(self, conteudo: str) -> tuple[str, int]:
        """Devolve o texto sem as linhas repetidas e quantas linhas sairam."""
        linhas, idx, normas = self._linhas(conteudo)
        repetida = [False] * len(normas)
        for ini, fim, chave in _janelas_de_linhas(normas, self._janela):
            if chave in self._vistas:
                for k in range(ini, fim):
                    repetida[k] = True
            else:
                self._vistas.add(chave)
        removidas = sum(repetida)
        if not removidas:
            return conteudo, 0
        fora = {idx[k] for k, r in enumerate(repetida) if r}
        return "".join(l for i, l in enumerate(linhas) if i not in fora), removidas


class IngestManager:
    """Index external files into the vault's search index without touching them on disk.

    External results are tagged folder='_external' so search_vault can distinguish
    them from vault notes. Each file's absolute path is the ChromaDB document ID,
    so re-indexing the same path is safe.
    """

    def __init__(self, vault_manager):
        self._vault = vault_manager
        self._cfg = vault_manager.cfg

    def _arquivos_no_indice(self, source_key: str) -> set[str] | None:
        """Os arquivos desta fonte que o indice tem de fato, ou None se nao der para saber.

        None mantem o comportamento antigo (confiar no carimbo): uma consulta que
        falha nao pode ser o motivo de uma ingestao nao rodar.
        """
        try:
            self._vault._ensure_ready()
            collection = getattr(self._vault, "collection", None)
            if collection is None:
                return None
            linhas = _paged_get(collection, where={"source_folder": source_key},
                                include=["metadatas"])
            return {m.get("path") for m in (linhas.get("metadatas") or []) if isinstance(m, dict)}
        except Exception as e:
            logger.warning("Nao consegui conferir o indice para %s (%s); confiando no carimbo", source_key, e)
            return None

    def _tem_linha(self, f_str: str) -> bool:
        """O indice tem linha deste arquivo, por qualquer fonte (duas fontes, uma dentro da outra)?"""
        try:
            return bool(self._vault.collection.get(where={"path": f_str}, include=["metadatas"]).get("ids"))
        except Exception:  # noqa: BLE001 - na duvida, reindexa
            return False

    def _texto_no_indice(self, f_str: str) -> str:
        """O texto que o indice guarda deste arquivo, ou vazio se nao der para ler."""
        try:
            linhas = self._vault.collection.get(where={"path": f_str}, include=["documents"])
            return "\n".join(d for d in (linhas.get("documents") or []) if d)
        except Exception as e:  # noqa: BLE001
            logger.warning("Dedup: could not read the indexed text of %s: %s", f_str, e)
            return ""

    def _apagar_trechos_que_sobraram(self, f_str: str, manter: set[str], levantar: bool = False) -> int:
        """Apaga as linhas externas de `f_str` cujo id nao esta em `manter`. Com `levantar`, a falha chega a quem chamou."""
        collection = getattr(self._vault, "collection", None)
        if collection is None or not hasattr(collection, "delete"):
            return 0
        try:
            rows = collection.get(where={"path": f_str}, include=["metadatas"])
            velhos = [
                doc_id for doc_id, meta in zip(rows.get("ids") or [], rows.get("metadatas") or [])
                if doc_id not in manter and (meta or {}).get("is_external") == "true"
            ]
            if velhos:
                collection.delete(ids=velhos)
            return len(velhos)
        except Exception as e:
            if levantar:
                raise
            logger.warning("Could not remove stale chunks of %s: %s", f_str, e)
            return 0

    def _configured_source_for(self, source: Path) -> tuple[dict, dict] | None:
        """Find the logical source and physical path that authorize ``source``."""
        for entry in _configured_sources(self._cfg):
            for item in _source_paths(entry):
                try:
                    configured_path = Path(item["path"]).expanduser().resolve()
                except (OSError, ValueError):
                    continue
                if configured_path == source:
                    return entry, item
        return None

    def ingest(self, source_path: str, recursive: bool = True, force: bool = False,
               exclude: list[str] | None = None, _refazer: bool = True) -> dict:
        """Index all supported files under source_path.

        source_path: absolute path to a file or directory.
        recursive: walk subdirectories (default True).
        force: re-index even if file mtime and size are unchanged (default False).
        exclude: glob patterns for paths to leave out (default none).

        On exclude: without it the only control over what gets indexed is which
        directory you point at, so a folder holding one useful document and a
        build log costs you the log in the index. Measured on a real vault: a
        `Logs/` subdirectory of MD5 manifests and file listings, 188 thousand
        lines of hashes and paths, took 19.5 minutes to embed and answered no
        question anybody would ask. The caller could only avoid it by ingesting
        each useful subfolder separately, which is a workaround, not a control.
        """
        from .extractor import DatalessFileError, SUPPORTED, UnreadableFileError, extract
        from .imagens import EXTENSOES as _IMAGENS, markdown_tem_texto as _tem_texto

        source = Path(source_path).expanduser().resolve()
        if not source.exists():
            return {"error": f"Path not found: {source_path}"}

        configured = _has_source_policy(self._cfg)
        configured_match = self._configured_source_for(source)
        if configured and configured_match is None:
            return {
                "error": (
                    f"Source is not configured: {source}. Add it to ingest_sources "
                    "before ingesting it."
                )
            }
        configured_source, configured_path = configured_match or ({}, {})
        if configured_match is not None and not configured_source.get("enabled", True):
            return {"error": f"Configured source is disabled: {configured_source.get('name') or source}"}

        # Uma pasta declarada em ingest_sources vence a regra: quem escreveu o
        # caminho na configuracao quer aquele conteudo.
        if configured_match is None:
            dentro_de = _raiz_de_sessao_que_contem(source)
            if dentro_de is not None:
                return {
                    "error": (
                        f"{source} guarda transcricoes brutas de sessoes de agentes. "
                        "Elas ja chegam ao vault em Sessions/ pelo hook de fim de sessao, "
                        "e ingeri-las de novo duplica o conteudo e polui a busca. "
                        "Se quiser mesmo assim, declare o caminho em ingest_sources."
                    )
                }
        raizes_a_pular = [] if configured_match is not None else [
            r.resolve() for r in raizes_de_sessao_de_agentes()]
        sessoes_puladas: list[str] = []

        candidates: list[Path]
        unsupported: Counter[str] = Counter()

        patterns = _merge_patterns(
            getattr(self._cfg, "ingest_exclude_patterns", []),
            configured_path.get("exclude", []) if configured_match else [],
            exclude or [],
        )
        excluded: list[str] = []

        def _keep(f: Path) -> bool:
            if f.name.startswith("~$"):
                return False
            if is_excluded(f, source, patterns):
                excluded.append(f.name)
                return False
            if f.suffix.lower() in SUPPORTED:
                return True
            unsupported[f.suffix.lower() or "(sem extensão)"] += 1
            return False

        if source.is_file():
            candidates = [source] if _keep(source) else []
        else:
            candidates = []
            if recursive:
                # Prune excluded directories before visiting their children. A
                # post-filter still has to enumerate every path in
                # node_modules or a virtualenv, which defeats the operational
                # point of configuring those directories in the first place.
                for root, directories, filenames in os.walk(source):
                    root_path = Path(root)
                    kept_directories = []
                    for directory in directories:
                        candidate_dir = root_path / directory
                        if candidate_dir.resolve() in raizes_a_pular:
                            sessoes_puladas.append(str(candidate_dir))
                        elif is_excluded(candidate_dir, source, patterns):
                            excluded.append(candidate_dir.relative_to(source).as_posix())
                        else:
                            kept_directories.append(directory)
                    directories[:] = kept_directories
                    for filename in filenames:
                        candidate = root_path / filename
                        if _keep(candidate):
                            candidates.append(candidate)
            else:
                candidates = [f for f in source.iterdir() if f.is_file() and _keep(f)]

        indexed: list[str] = []
        skipped_empty: list[str] = []
        skipped_unreadable: list[str] = []
        skipped_dataless: list[str] = []
        skipped_unchanged: list[str] = []
        errors: list[str] = []
        now = datetime.now().isoformat()

        max_chars = effective_chunk_chars(
            self._cfg.bge_model,
            self._cfg.ingest_chunk_size,
            self._cfg.embed_max_seq_length,
        )
        overlap = self._cfg.ingest_chunk_overlap

        try:
            # Antes de embutir qualquer coisa: com o registro ilegivel todo arquivo pareceria novo, a
            # fonte inteira seria reembutida e o registro das outras fontes trocado por esta entrada.
            registry = _load_registry(para_gravar=True)
        except RegistroIlegivel as e:
            return _erro_do_registro(e)
        fonte_pai = _fonte_pai_registrada(source, registry) if configured_match is None else None
        source_key = fonte_pai or str(source)
        source_meta = registry.get(source_key, {})
        cached_files = source_meta.get("files", {})
        new_cached_files = {}
        # O carimbo do registro diz que o ARQUIVO nao mudou, nao que o INDICE tem
        # as linhas dele. Com o indice recriado, esvaziado ou trocado, pular so pelo
        # carimbo devolve "0 files" sem reembutir nada, e o proximo passo e achar
        # que a ingestao rodou. Por isso o indice e consultado uma vez por fonte.
        presentes = None if force else self._arquivos_no_indice(source_key)
        reingeridos_sem_linhas: list[str] = []
        sairam_com_texto = False
        skipped_duplicate: list[str] = []
        linhas_repetidas = 0
        trechos_velhos = 0
        # O mesmo `redigir_segredos` que cobre a nota antes de gravar (notewriter._proteger): o trecho
        # ingerido tambem vira resultado de busca. Medido no servidor gss em 09/12/2026: o texto de um
        # client_secret OAuth do Google, de um .json de ~/Downloads, estava no indice, e a ingestao era
        # o unico caminho que escreve no indice sem passar pelo pacote `segredos`.
        # `proteger` le o `redigir_segredos` e devolve o texto como esta quando ele esta desligado.
        from .segredos import proteger
        segredos_cobertos: dict[str, int] = {}
        dedup = DeduplicadorDeTexto() if getattr(self._cfg, "ingest_dedup_repeated_text", True) else None
        # Arquivos de texto pulados por nao terem mudado ainda contam como "ja visto"
        # para os que vierem depois. So sao lidos quando algum arquivo de texto
        # precisa ser indexado, para que uma fonte sem mudanca nao custe leitura.
        a_semear: list[Path] = []
        # Um arquivo ja indexado perdeu linhas: elas podem ter ficado fora de outro por serem repetidas.
        perdeu_linhas = False
        esvaziados: set[str] = set()
        cortados: list[str] = []
        # A primeira copia de um trecho repetido e a mais antiga: a retomada de
        # sessao grava a copia depois do original.
        def _mtime(f: Path) -> float:
            try:
                return f.stat().st_mtime
            except OSError:
                return 0.0
        candidates.sort(key=lambda f: (_mtime(f), str(f)))

        for f in candidates:
            f_str = str(f)
            try:
                st = f.stat()
                f_mtime = st.st_mtime
                f_size = st.st_size
            except OSError as e:
                logger.warning("Stat failed for %s: %s", f.name, e)
                skipped_unreadable.append(f.name)
                errors.append(f"{f.name}: {e}")
                continue

            # Incremental skip: check if file has already been indexed and is unmodified
            if not force and f_str in cached_files:
                c_info = cached_files[f_str]
                if isinstance(c_info, (list, tuple)) and len(c_info) >= 2:
                    # Copia integral de texto ja indexado nao tem linha no indice de
                    # proposito; sem esta marca ela seria relida a cada rodada.
                    duplicata = len(c_info) >= 3 and c_info[2] == "duplicate"
                    if c_info[0] == f_mtime and c_info[1] == f_size and duplicata:
                        skipped_unchanged.append(f_str)
                        new_cached_files[f_str] = list(c_info[:3])
                        continue
                    if (c_info[0] == f_mtime and c_info[1] == f_size and presentes is not None
                            and f_str not in presentes and not self._tem_linha(f_str)):
                        reingeridos_sem_linhas.append(f_str)
                    elif c_info[0] == f_mtime and c_info[1] == f_size:
                        # Counted as unchanged, NOT as indexed. Reporting a skip
                        # as an index made "N arquivos reingeridos" indistinguishable
                        # from "N arquivos already present": the number stayed
                        # plausible on a run that embedded nothing at all, which is
                        # the one case where the operator needs to know.
                        skipped_unchanged.append(f_str)
                        new_cached_files[f_str] = list(c_info[:3])
                        if dedup is not None and f.suffix.lower() in _DEDUP_SUFIXOS:
                            a_semear.append(f)
                        continue

            removidas = 0
            perdeu_agora = False
            try:
                content = extract(f)
                if not content or not content.strip():
                    skipped_empty.append(f.name)
                    if content is not None and (f_str in cached_files or self._tem_linha(f_str)):
                        # O arquivo foi esvaziado: o texto de antes seguia respondendo busca (30/12/2026).
                        # O carimbo so sai depois da remocao: sem ele ninguem tentaria de novo.
                        tinha = bool(self._texto_no_indice(f_str))
                        new_cached_files[f_str] = list(cached_files.get(f_str) or [0, 0])
                        trechos_velhos += self._apagar_trechos_que_sobraram(f_str, set(), levantar=True)
                        perdeu_linhas = perdeu_linhas or tinha
                        sairam_com_texto = sairam_com_texto or tinha
                        esvaziados.add(f_str)
                    continue
                # Imagem sem texto lido (icone, foto sem legenda, OCR ausente)
                # vira so metadado: no _inbox isso ainda serve, porque alguem pos
                # a imagem la; numa pasta ingerida seria linha sem conteudo.
                if f.suffix.lower() in _IMAGENS and not _tem_texto(content):
                    skipped_empty.append(f.name)
                    continue

                if dedup is not None and f.suffix.lower() in _DEDUP_SUFIXOS:
                    for anterior in a_semear:
                        try:
                            # Do arquivo que entrou sem as linhas repetidas, o que vale e o que o indice guarda:
                            # semear com o texto inteiro dizia "ja indexado" para linha que nao esta la.
                            parcial = len(new_cached_files.get(str(anterior), ())) >= 3
                            dedup.semear(self._texto_no_indice(str(anterior)) if parcial else extract(anterior) or "")
                        except Exception as e:  # o arquivo pulado nao e o que esta sendo indexado
                            logger.warning("Dedup: could not read %s: %s", anterior.name, e)
                    a_semear.clear()
                    if _refazer and f_str in cached_files and not perdeu_linhas:
                        # O indice guarda o texto com os segredos cobertos: comparado cru, todo segredo era linha perdida.
                        perdeu_agora = _perdeu_linhas(self._texto_no_indice(f_str), proteger(self._cfg, content)[0])
                    content, removidas = dedup.filtrar(content)
                    linhas_repetidas += removidas
                    if not content.strip():
                        # Copia integral de texto ja indexado: nada novo para embutir.
                        # O carimbo entra no registro para nao reler a cada rodada.
                        skipped_duplicate.append(f_str)
                        new_cached_files[f_str] = [f_mtime, f_size, "duplicate"]
                        trechos_velhos += self._apagar_trechos_que_sobraram(f_str, set())
                        perdeu_linhas = perdeu_linhas or perdeu_agora
                        continue

                if _CORTADO.search(content[-60:]) or _CORTADO.search(content) and f.suffix.lower() == ".xlsx":
                    cortados.append(f_str)
                content, cobertos = proteger(self._cfg, content)
                for tipo, n in cobertos.items():
                    segredos_cobertos[tipo] = segredos_cobertos.get(tipo, 0) + n

                chunks = chunk_text(content, max_chars=max_chars, overlap=overlap)
                # Ingested files are the bulk of a real index (92.8% of rows on
                # the deployment that asked for client scoping), so a filter that
                # skipped them would reach a fourteenth of the corpus and read as
                # "that client has almost nothing". Derived from the configured
                # roots only; no root, no client, never a guess.
                client = client_from_path(
                    f_str,
                    getattr(self._cfg, "client_path_roots", None),
                    getattr(self._cfg, "client_aliases", None),
                )
                antes = self._texto_no_indice(f_str) if perdeu_agora else ""
                gravou = True
                ids_gravados: set[str] = set()
                for i, chunk in enumerate(chunks):
                    chunk_id = f"{f}::chunk_{i}" if len(chunks) > 1 else str(f)
                    ids_gravados.add(chunk_id)
                    meta = {
                        "title":         f.stem,
                        "path":          f_str,
                        "folder":        "_external",
                        "source_folder": source_key,
                        "ingested_at":   now,
                        "is_external":   "true",
                        "chunk":         str(i),
                        "total_chunks":  str(len(chunks)),
                    }
                    if client:
                        meta["client"] = client
                    # `is False`: um vault que devolve None (dublê, versao antiga) nao falhou.
                    if self._vault.index_note(chunk, meta, doc_id=chunk_id) is False:
                        gravou = False
                if not gravou:
                    # O erro de verdade esta no log do daemon (`index_note ... NOT indexed`).
                    # Sem isto a CLI dizia "indexado, 0 erros" para o arquivo que nao entrou.
                    errors.append(f"{f.name}: not indexed, the index refused the write (see the daemon log)")
                    # Recusado so em parte, os trechos aceitos ja trocaram o texto que os outros arquivos tinham em comum.
                    perdeu_linhas = perdeu_linhas or bool(antes) and _perdeu_linhas(antes, self._texto_no_indice(f_str))
                    continue
                # O id e caminho::chunk_N, entao um arquivo que encolheu deixava os
                # trechos acima do novo total no indice para sempre. Medido em 20/11:
                # um arquivo de 13 trechos reescrito com 1 ficou com 14 linhas.
                trechos_velhos += self._apagar_trechos_que_sobraram(f_str, ids_gravados)
                # So depois de gravado: o arquivo que o indice recusou continua com as linhas la, e contado antes
                # ele mandava reler os dependentes a cada passada, sem fim (30/12/2026).
                perdeu_linhas = perdeu_linhas or perdeu_agora
                indexed.append(f_str)
                new_cached_files[f_str] = [f_mtime, f_size, "partial"] if removidas else [f_mtime, f_size]
            except DatalessFileError as e:
                logger.warning("Dataless file %s: %s", f.name, e)
                skipped_dataless.append(f.name)
                errors.append(f"{f.name}: {e}")
            except UnreadableFileError as e:
                logger.warning("Unreadable file %s: %s", f.name, e)
                skipped_unreadable.append(f.name)
                errors.append(f"{f.name}: {e}")
            except Exception as e:
                logger.warning("Ingest error %s: %s", f.name, e)
                skipped_unreadable.append(f.name)
                errors.append(f"{f.name}: {e}")

        # O padrao de exclusao novo nao tira do indice o que ja estava la: quem excluiu uma pasta precisa saber.
        ainda_na_busca = [k for k in cached_files if k not in esvaziados and list(cached_files[k])[2:] != ["duplicate"]
                          and _excluido_por_dentro(Path(k), source, patterns)]
        dependentes = [k for k, c in {**cached_files, **new_cached_files}.items()
                       if perdeu_linhas and len(c) >= 3 and k not in indexed]
        if fonte_pai is not None:
            merged_files = dict(cached_files)
            merged_files.update(new_cached_files)
            source_entry = dict(source_meta)
            source_entry.update({
                "last_indexed": now,
                "files": merged_files,
            })
        else:
            # Com `force`, so fica o carimbo do arquivo que sumiu do disco: sem ele o `ingest_status` deixava de
            # avisar que o texto do arquivo apagado ainda responde busca.
            merged_files = {k: c for k, c in cached_files.items()
                            if not source.is_file() and (not force or k in ainda_na_busca or not Path(k).exists())}
            merged_files.update(new_cached_files)
            source_entry = {
                "last_indexed":           now,
                "indexed_count":          len(indexed),
                "skipped_unchanged_count": len(skipped_unchanged),
                "skipped_empty_count":     len(skipped_empty),
                "skipped_unreadable_count": len(skipped_unreadable),
                "skipped_dataless_count":  len(skipped_dataless),
                "error_count":            len(errors),
                "recursive":              recursive,
                "exclude":                patterns if patterns else None,
                "files":                  merged_files,
            }
        for k in (*dependentes, *esvaziados):
            merged_files.pop(k, None)
        _update_source_entry(source_key, source_entry)
        if dependentes:
            # Sem o carimbo, estes voltam a ser lidos agora, contra o que o indice tem depois da mudanca.
            segunda = self.ingest(source_path, recursive=recursive, exclude=exclude, _refazer=False)
            indexed.extend([k for k in dependentes if k not in indexed][:segunda.get("indexed", 0)])
            errors.extend(segunda.get("errors", []))

        total_skipped = len(skipped_empty) + len(skipped_unreadable) + len(skipped_dataless)
        result = {
            "source":             source_key,
            "indexed":            len(indexed),
            "skipped":            total_skipped,
            "skipped_empty":      len(skipped_empty),
            "skipped_unreadable": len(skipped_unreadable),
            "skipped_dataless":   len(skipped_dataless),
            "skipped_unchanged":  len(skipped_unchanged),
            "reindexed_missing_from_index": len(reingeridos_sem_linhas),
            "errors":             errors,
        }
        if fonte_pai is not None:
            result["reused_parent_source"] = fonte_pai
        if linhas_repetidas:
            result["deduplicated_lines"] = linhas_repetidas
        if skipped_duplicate:
            # Separado de skipped_empty: o arquivo tinha texto, so que todo ja indexado.
            result["skipped_duplicate"] = len(skipped_duplicate)
            result["duplicate_files"] = skipped_duplicate[:20]
        if trechos_velhos:
            result["stale_chunks_removed"] = trechos_velhos
        if segredos_cobertos:
            # So a contagem por tipo: o segredo nao volta na resposta.
            result["secrets_redacted"] = segredos_cobertos
        if configured_match is not None:
            result["configured_source"] = configured_source.get("name") or source_key
        if excluded:
            # Reported, not silent: a pattern that matches more than the caller
            # meant looks exactly like a folder with fewer files in it.
            result["excluded"] = len(excluded)
            result["excluded_files"] = excluded[:20]
        espera = _soltar_dependentes_de_outras_fontes(esvaziados, source_key) if sairam_com_texto else {}
        if fonte_pai is not None and (fora := [k for k in dependentes if source not in (Path(k), *Path(k).parents)]):
            espera[fonte_pai] = fora
        if espera:
            result["waiting_for_other_sources"] = {
                fonte: ks[:20] + ([f"... and {len(ks) - 20} more"] if len(ks) > 20 else []) for fonte, ks in espera.items()}
            result["waiting_hint"] = ("These files may repeat text that just left the index and are outside this folder. Run "
                                      "ingest_folder on each source named here to put their text back in the search.")
        if ainda_na_busca:
            result["excluded_still_searchable"] = len(ainda_na_busca)
            result["excluded_still_searchable_files"] = ainda_na_busca[:20]
            result["excluded_hint"] = ("These files were ingested before the exclude pattern and still answer searches. "
                                       "Use ingest_forget on the file or folder to take them out.")
        if cortados:
            # O corte so aparecia dentro do texto indexado.
            result["truncated_files"] = cortados[:20]
        if sessoes_puladas:
            # Dito, nao calado: some uma pasta inteira e quem ingeriu a home
            # precisa saber por que as sessoes nao estao la.
            result["skipped_agent_sessions"] = sessoes_puladas
        if skipped_dataless:
            result["dataless_files"] = skipped_dataless
        if unsupported:
            result["unsupported"] = dict(unsupported.most_common(12))
            result["unsupported_total"] = sum(unsupported.values())
            code_like = sum(n for ext, n in unsupported.items() if ext in _CODE_HINT_EXTS)
            if code_like:
                result["hint"] = (
                    f"{code_like} code file(s) were not indexed: ingest_folder handles "
                    "documents only. Use graph_build() to make a codebase searchable."
                )
        return result

    def ingest_configured(self, name: str = "", force: bool = False) -> dict:
        """Ingest one named configured source, or every enabled source when name is empty."""
        configured = _configured_sources(self._cfg)
        if not configured:
            return {"error": "No ingest_sources are configured."}

        selected = [entry for entry in configured if not name or entry.get("name") == name]
        if name and not selected:
            return {"error": f"Configured source not found: {name}"}

        results = []
        for entry in selected:
            if not entry.get("enabled", True):
                continue
            for item in _source_paths(entry):
                result = self.ingest(item["path"], recursive=bool(item.get("recursive", True)), force=force)
                result["name"] = entry.get("name") or item["path"]
                result["configured_path"] = str(Path(item["path"]).expanduser().resolve())
                results.append(result)

        return {
            "sources": results,
            "configured_count": len(results),
            "indexed": sum(result.get("indexed", 0) for result in results),
            "skipped": sum(result.get("skipped", 0) for result in results),
            "errors": [result["error"] for result in results if "error" in result]
                      + [e for result in results for e in result.get("errors", [])],
        }

    def forget(self, source_path: str) -> dict:
        """Drop everything previously ingested from source_path.

        ingest is upsert-by-absolute-path, which is safe for re-runs but leaves
        rows behind forever once the source moves or is deleted: they keep
        answering searches with paths that no longer resolve. Matches the source
        folder strictly or any file contained beneath it.
        """
        # Duas grafias da mesma fonte: a que o chamador escreveu e a resolvida.
        # `resolve()` segue link simbolico, e a chave do registro pode ter sido
        # gravada com o caminho do link. Medido em 04/11/2026 no servidor gss:
        # `/home/joey` e um link para `/home/GrimstoneSolutions`, `forget` so
        # procurava a grafia resolvida e respondia `registry_entry_removed: false`
        # para as 19 fontes mortas.
        bruto = Path(os.path.abspath(os.path.expanduser(source_path)))
        source_p = Path(source_path).expanduser().resolve()
        source_str = str(source_p)
        grafias = {str(bruto), source_str}
        pais = [bruto, source_p]
        collection = getattr(self._vault, "collection", None)
        if collection is None:
            self._vault._ensure_ready()
            collection = getattr(self._vault, "collection", None)
        if collection is None:
            return {"error": "Vault not initialized"}

        try:
            # Antes de apagar do indice: o registro que nao se le nao pode ser acertado depois, e o
            # `forget` gravava `{}` por cima dele mesmo sem achar entrada nenhuma.
            _load_registry(para_gravar=True)
        except RegistroIlegivel as e:
            return _erro_do_registro(e)

        removed = 0
        try:
            rows = _paged_get(collection, where={"is_external": "true"}, include=["metadatas"])
            linhas = list(zip(rows.get("ids") or [], rows.get("metadatas") or []))
            ids = _ids_da_fonte(linhas, grafias, pais, str)
            if not ids:
                # Nada na grafia exata: tenta o mesmo caminho em outra forma
                # Unicode (ver `_caminho_nfc`). Exata primeiro para que, onde
                # o sistema de arquivos aceita os dois nomes lado a lado, o
                # pedido por um nao apague os trechos do outro.
                ids = _ids_da_fonte(linhas, grafias, pais, _caminho_nfc)
            if ids:
                # Delete in batches to avoid SQLite variable limits
                batch_size = 5000
                for i in range(0, len(ids), batch_size):
                    collection.delete(ids=ids[i:i + batch_size])
                removed = len(ids)
        except Exception as e:
            logger.warning("Ingest forget failed for %s: %s", source_str, e)
            return {"error": str(e)}

        had_entry = False
        for chave in sorted(grafias):
            had_entry = _remove_source_entry(chave) or had_entry
        # Um arquivo (ou subpasta) dentro de uma fonte que segue registrada: o
        # carimbo dele mora no `files` da fonte, nao numa entrada propria.
        carimbos = _remove_file_entries(grafias)
        return {"source": source_str, "removed_chunks": removed, "registry_entry_removed": had_entry,
                "registry_files_removed": carimbos}


    def status(self, detalhe: bool = False) -> dict:
        """Return the ingestion registry: which paths have been indexed, file counts and existence.

        Por padrao cada fonte traz `file_count` e nao a lista de arquivos com carimbo:
        numa maquina com 1.269 arquivos numa fonte so, a resposta inteira passava de
        326 mil caracteres e o cliente MCP a recusava (26/10/2026). `detalhe=True`
        devolve a lista, que e o que quem precisa de um arquivo especifico pede."""
        registry = _load_registry()
        sources_status = {}
        missing_sources = []
        missing_files = []
        for src, info in registry.items():
            exists = Path(src).exists()
            entry = dict(info) if isinstance(info, dict) else {"last_indexed": str(info)}
            entry["exists"] = exists
            # Arquivo apagado dentro de uma fonte que existe: reingerir a fonte nao tira as linhas dele (so
            # passa pelos arquivos que ainda estao no disco), e o conteudo segue respondendo buscas. Medido no
            # servidor gss em 09/12/2026: 19 dos 4.842 arquivos das 11 fontes, todas existindo, entao o
            # `missing_sources` nao dizia nada; conferir os 4.842 levou 93 ms. So relata: apagar e do dono.
            if exists and isinstance(entry.get("files"), dict):
                sumidos = [f for f in entry["files"] if not Path(f).exists()]
                if sumidos:
                    entry["missing_file_count"] = len(sumidos)
                    missing_files.extend(sumidos)
            if not detalhe and isinstance(entry.get("files"), dict):
                entry["file_count"] = len(entry.pop("files"))
            if not exists:
                missing_sources.append(src)
            sources_status[src] = entry
        configured_status = []
        for entry in _configured_sources(self._cfg):
            for item in _source_paths(entry):
                raw_path = item["path"]
                try:
                    path = Path(raw_path).expanduser().resolve()
                    exists = path.exists()
                    path_text = str(path)
                except (OSError, ValueError):
                    exists = False
                    path_text = raw_path
                configured_status.append({
                    "name": entry.get("name") or path_text,
                    "path": path_text,
                    "recursive": bool(item.get("recursive", True)),
                    "enabled": bool(entry.get("enabled", True)),
                    "exists": exists,
                })

        res = {
            "sources": sources_status,
            "count": len(registry),
            "configured_sources": configured_status,
            "configured_source_count": len(configured_status),
        }
        dicas = []
        if missing_sources:
            res["missing_sources"] = missing_sources
            dicas.append("Some ingested source folders no longer exist on disk. Run ingest_forget(<source>) to clean them.")
        if missing_files:
            res["missing_file_count"] = len(missing_files)
            res["missing_files"] = missing_files[:20]
            dicas.append(f"{len(missing_files)} ingested files were deleted from sources that still exist; their text "
                         "still answers searches, and re-ingesting the source does not remove it. "
                         "Run ingest_forget(<file>) for each one that should be forgotten.")
        if dicas:
            res["hint"] = " ".join(dicas)
        return res
