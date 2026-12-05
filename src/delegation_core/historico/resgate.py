"""Devolver, numa pasta separada, as notas que o vault perdeu e o historico guardou.

## Por que existe

O historico guarda cada versao de cada nota como blob (zlib, endereçado pelo
sha256 do conteudo) e um banco que diz de qual caminho veio cada blob. Em
03/12/2026, num Mac com o vault no OneDrive, as notas anteriores a uma data
sumiram do disco e o banco do historico se corrompeu e foi recriado vazio. Os
blobs podem ter ficado. Sem o banco, ninguem sabia ler de volta.

## O que faz

- Le os blobs de uma ou mais pastas de historico (a atual, a antiga de dentro
  do vault, uma copia feita a mao) e o banco de cada uma, se der para ler.
- Blob com caminho conhecido: a versao mais nova de cada caminho que nao
  existe mais no vault volta para `<destino>/<caminho>`.
- Blob sem caminho (banco vazio ou ilegivel): agrupa pelo titulo (frontmatter,
  primeiro `#`, ou primeira linha) e devolve so a versao mais nova de cada
  titulo, pela data do proprio arquivo do blob, em `<destino>/_sem_caminho/`.
  Titulo que ainda existe no vault conta como versao antiga e fica de fora.
- Sem `gravar`, so conta. Nunca escreve dentro do vault e nunca sobrescreve
  nada no destino: quem decide o que volta para o vault e a pessoa.

## Criterio de lego

Recebe pastas. Nao sabe o que e config, indice ou MCP. So biblioteca padrao.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
import zlib
from pathlib import Path

_TITULO_FM = re.compile(r"^title:\s*[\"']?(.+?)[\"']?\s*$", re.M)
_CABECALHO = re.compile(r"^#\s+(.+?)\s*$", re.M)
_INSEGURO = re.compile(r"[^\w\s.-]", re.UNICODE)


def _objetos(origem: Path) -> Path | None:
    if (origem / "objetos").is_dir():
        return origem / "objetos"
    if origem.name == "objetos" and origem.is_dir():
        return origem
    return None


def _versoes_do_banco(origem: Path) -> list[tuple[str, str, float]]:
    """(caminho, sha, registrado_em) de cada banco legivel da pasta. Banco ilegivel e pulado."""
    base = origem.parent if origem.name == "objetos" else origem
    saida: list[tuple[str, str, float]] = []
    for banco in (base / "versoes.sqlite3", base / "banco-da-pasta-antiga" / "versoes.sqlite3"):
        if not banco.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{banco}?mode=ro", uri=True, timeout=5)
            try:
                saida += [(c, s, float(t)) for c, s, t in
                          con.execute("SELECT caminho, sha, registrado_em FROM versoes")]
            finally:
                con.close()
        except sqlite3.Error:
            continue
    return saida


def _titulo(texto: str) -> str:
    m = _TITULO_FM.search(texto[:2000]) if texto.startswith("---") else None
    if m is None:
        m = _CABECALHO.search(texto[:4000])
    if m is not None:
        return m.group(1).strip()
    for linha in texto.splitlines():
        if linha.strip() and linha.strip() != "---":
            return linha.strip()[:80]
    return ""


def _chave(titulo: str) -> str:
    t = unicodedata.normalize("NFKD", titulo).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


_DATA_FM = re.compile(r"^(?:date|created|criado|data):\s*[\"']?([^\"'\n]+?)[\"']?\s*$", re.M)


def _chave_da_nota(texto: str) -> str:
    """Titulo normalizado mais a data do frontmatter, quando ha.

    So o titulo juntava notas diferentes com o mesmo cabecalho (40 boletins
    `# Boletim` viravam um). As versoes de uma mesma nota guardam a mesma data
    de criacao; notas diferentes com o mesmo titulo, em geral, nao. Titulo que
    nao sobra nada depois de normalizar (escrita nao latina) usa o titulo cru.
    """
    titulo = _titulo(texto)
    chave = _chave(titulo) or titulo.strip().lower()
    if not chave:
        return ""
    m = _DATA_FM.search(texto[:2000]) if texto.startswith("---") else None
    return f"{chave}|{m.group(1).strip()[:10]}" if m else chave


def _nome(titulo: str, sha: str) -> str:
    limpo = re.sub(r"\s+", " ", _INSEGURO.sub(" ", unicodedata.normalize("NFC", titulo))).strip()[:80]
    return f"{limpo or 'sem titulo'} {sha[:8]}.md"


def _estado_do_vault(vault: Path | None) -> tuple[set[str], set[str], set[str]]:
    """(shas, caminhos, chaves de titulo) das notas que existem hoje."""
    shas: set[str] = set()
    caminhos: set[str] = set()
    titulos: set[str] = set()
    if vault is None or not vault.is_dir():
        return shas, caminhos, titulos
    for f in vault.rglob("*.md"):
        rel = f.relative_to(vault)
        # pasta oculta fica de fora, menos a lixeira: nota apagada de proposito
        # (vault_forget_note, varredura) nao e nota que a nuvem perdeu
        # (`.lixeira/<data>/<caminho original>`, como memoria.esquecer grava)
        ocultas = [p for p in rel.parts if p.startswith(".")]
        if ocultas and (ocultas != [".lixeira"] or rel.parts[0] != ".lixeira" or len(rel.parts) < 3):
            continue
        na_lixeira = bool(ocultas)
        if not na_lixeira:
            caminhos.add(rel.as_posix())
        try:
            dados = f.read_bytes()
        except OSError:
            continue
        shas.add(hashlib.sha256(dados).hexdigest())
        chave = _chave_da_nota(dados.decode("utf-8", errors="replace"))
        if chave:
            titulos.add(chave)
        if na_lixeira:
            caminhos.add(Path(*rel.parts[2:]).as_posix())
    return shas, caminhos, titulos


def resgatar(origens: list[Path], destino: Path | None = None, vault: Path | None = None,
             gravar: bool = False, amostra: int = 20) -> dict:
    """Conta (e com `gravar`, escreve em `destino`) as notas que o historico guardou e o vault perdeu."""
    if gravar:
        if destino is None:
            raise ValueError("gravar pede um destino")
        if vault is not None:
            d = Path(destino).expanduser().resolve()
            v = Path(vault).expanduser().resolve()
            if d == v or v in d.parents:
                raise ValueError("o destino nao pode ficar dentro do vault: revise e copie voce")
    blobs: dict[str, Path] = {}
    versoes: list[tuple[str, str, float]] = []
    lidas = []
    for origem in origens:
        origem = Path(origem).expanduser()
        objs = _objetos(origem)
        if objs is None:
            continue
        lidas.append(str(origem))
        for sub in objs.iterdir():
            if sub.is_dir():
                for arq in sub.iterdir():
                    if not arq.name.endswith(".tmp"):
                        blobs.setdefault(sub.name + arq.name, arq)
        versoes += _versoes_do_banco(origem)

    atuais_shas, atuais_caminhos, atuais_titulos = _estado_do_vault(vault)

    def ler_bytes(sha: str) -> bytes | None:
        # bytes como foram guardados: decodificar e regravar como texto dobrava
        # o CRLF no Windows e jogava fora nota que nao era UTF-8 valido
        try:
            return zlib.decompress(blobs[sha].read_bytes())
        except (OSError, zlib.error, KeyError):
            return None

    def ler(sha: str) -> str | None:
        dados = ler_bytes(sha)
        return None if dados is None else dados.decode("utf-8", errors="replace")

    r = {"pastas_lidas": lidas, "blobs": len(blobs), "versoes_no_banco": len(versoes),
         "com_caminho": 0, "sem_caminho": 0, "ja_existem": 0, "versoes_antigas": 0,
         "ilegiveis": 0, "ja_no_destino": 0, "gravadas": 0, "amostra": []}
    escolhas: list[tuple[str, str]] = []  # (caminho relativo no destino, sha)

    mais_nova: dict[str, tuple[float, str]] = {}
    for caminho, sha, t in versoes:
        partes = Path(caminho).parts
        if not partes or Path(caminho).is_absolute() or ".." in partes:
            continue
        if sha in blobs and (caminho not in mais_nova or t > mais_nova[caminho][0]):
            mais_nova[caminho] = (t, sha)
    for caminho, (_, sha) in sorted(mais_nova.items()):
        if caminho in atuais_caminhos or sha in atuais_shas:
            r["ja_existem"] += 1
            continue
        escolhas.append((caminho, sha))
        r["com_caminho"] += 1

    conhecidos = {s for _, s, _ in versoes}
    por_titulo: dict[str, tuple[float, str, str]] = {}
    for sha, arq in blobs.items():
        if sha in conhecidos or sha in atuais_shas:
            continue
        texto = ler(sha)
        if texto is None:
            r["ilegiveis"] += 1
            continue
        titulo = _titulo(texto)
        chave = _chave_da_nota(texto) or sha
        if chave in atuais_titulos:
            r["versoes_antigas"] += 1
            continue
        try:
            t = arq.stat().st_mtime
        except OSError:
            t = 0.0
        if chave not in por_titulo or t > por_titulo[chave][0]:
            if chave in por_titulo:
                r["versoes_antigas"] += 1
            por_titulo[chave] = (t, sha, titulo)
        else:
            r["versoes_antigas"] += 1
    for _, sha, titulo in sorted(por_titulo.values(), key=lambda x: x[2]):
        escolhas.append((f"_sem_caminho/{_nome(titulo, sha)}", sha))
        r["sem_caminho"] += 1

    r["amostra"] = [c for c, _ in escolhas[:amostra]]
    if not gravar:
        return r
    destino = Path(destino).expanduser()
    for rel, sha in escolhas:
        alvo = destino / rel
        if alvo.exists():
            r["ja_no_destino"] += 1
            continue
        dados = ler_bytes(sha)
        if dados is None:
            r["ilegiveis"] += 1
            continue
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_bytes(dados)
        r["gravadas"] += 1
    r["destino"] = str(destino)
    return r
