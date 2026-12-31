"""Exportar e importar uma instalacao, e backup com rotacao.

Trazido do Paperclip (`company export/import` e `db-backup`). A troca de
computador de um colega em 28 e 29/09 foi feita a mao, arquivo por arquivo;
este modulo e esse roteiro em codigo.

## O que vai no pacote (um .zip)

- `config.json` **sem segredo**: `server_token` e `client_tokens` saem vazios, e
  qualquer chave com cara de segredo tambem. A maquina nova gera o proprio token.
- Os estados pequenos que nao se reconstroem do vault: registro de ingestao, de
  grafos, processos, workspaces, calibracao, afericao de busca, consultas de
  avaliacao, cartoes de status. Lista em `ESTADOS`.
- `manifest.json` com versao, data, caminhos de origem e o sha256 de cada arquivo.

## O que NAO vai

O indice (ChromaDB): se reconstroi das fontes, como a recuperacao de indice ja
faz. Os modelos: se baixam de novo. O vault: e Markdown, copia-se como pasta
(ou `--with-vault`, que o poe no pacote).

## Importar

Sem `--apply`, so mostra o plano. Com `--apply`, todo arquivo que ja existe no
destino vai antes para `import_backup/<data>/`: importar nunca apaga estado.
`--map ANTIGO=NOVO` troca prefixo de caminho no config e nos registros.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from .arquivos_json import substituir

#: Estados pequenos, relativos a CONFIG_DIR. Arquivo que nao existir e pulado.
ESTADOS = (
    "ingested_sources.json",
    "graphs_registry.json",
    "processes.json",
    "mcp_workspaces.json",
    "calibracao.json",
    "afericao_busca.json",
    "job_durations.json",
    "status_cards.json",
    "open_questions.json",
    "avaliacao/consultas.json",
)

def _cfg_dir() -> Path:
    from . import config
    return config.CONFIG_DIR


def limpar_config(dados: dict) -> tuple[dict, list[str]]:
    """Config sem segredo, e a lista das chaves esvaziadas."""
    from .revisoes_config import chave_secreta
    saida, tiradas = {}, []
    for k, v in dados.items():
        if chave_secreta(k) and v not in ("", None, {}, []):
            saida[k] = type(v)() if isinstance(v, (str, dict, list)) else None
            tiradas.append(k)
        else:
            saida[k] = v
    return saida, tiradas


def _limpar_janelas(dados: bytes) -> tuple[bytes | None, list[str]]:
    """`mcp_workspaces.json` sem os valores de `env` e `headers`, e a lista do que saiu.

    Ali ficam os tokens dos servidores MCP, e o pacote os levava em claro (30/12/2026). As chaves ficam, vazias,
    para quem importa saber o que preencher. None se o arquivo nao se le: nao da para saber o que ha nele.
    """
    from .segredos import redigir
    try:
        reg = json.loads(dados.decode("utf-8-sig"))
        tiradas = []
        for nome, spec in reg.get("servers", {}).items():
            for parte in ("env", "headers"):
                for k, v in (spec.get(parte) or {}).items():
                    if v:
                        spec[parte][k] = ""
                        tiradas.append(f"mcp_workspaces.json:{nome}.{parte}.{k}")
            for parte in ("args", "url", "command"):
                if parte in spec:
                    limpo, achados = redigir(json.dumps(spec[parte], ensure_ascii=False))
                    if achados:
                        spec[parte] = json.loads(limpo)
                        tiradas.append(f"mcp_workspaces.json:{nome}.{parte}")
        return json.dumps(reg, indent=2, ensure_ascii=False).encode("utf-8"), tiradas
    except (ValueError, AttributeError, TypeError):
        return None, ["mcp_workspaces.json (unreadable, left out)"]


def _segredos_daqui(novo: bytes, atual: Path) -> bytes:
    """O registro de janelas do pacote com o que o export tirou ou cobriu preenchido pelo desta maquina."""
    try:
        reg, daqui = json.loads(novo), json.loads(atual.read_text(encoding="utf-8-sig"))
        for nome, spec in reg["servers"].items():
            meu = daqui["servers"].get(nome) or {}
            for parte in ("env", "headers"):
                for k, v in (spec.get(parte) or {}).items():
                    if v == "":
                        spec[parte][k] = (meu.get(parte) or {}).get(k, "")
            for parte in ("args", "url", "command"):
                if parte in meu and "[REDIGIDO" in json.dumps(spec.get(parte), ensure_ascii=False):
                    spec[parte] = meu[parte]
        return json.dumps(reg, indent=2, ensure_ascii=False).encode("utf-8")
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return novo


def _sha(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def exportar(destino: Path, com_vault: bool = False) -> dict:
    from . import __version__, config
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    base = _cfg_dir()
    arquivos: dict[str, bytes] = {}
    tiradas: list[str] = []
    cfg_dados = {}
    if config.CONFIG_FILE.is_file():
        cfg_dados = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8-sig"))
        limpo, tiradas = limpar_config(cfg_dados)
        arquivos["config.json"] = json.dumps(limpo, indent=2).encode("utf-8")
    for rel in ESTADOS:
        p = base / rel
        if p.is_file():
            b = p.read_bytes()
            if rel == "mcp_workspaces.json":
                b, fora = _limpar_janelas(b)
                tiradas += fora
                if b is None:
                    continue
            arquivos[f"state/{rel}"] = b
    vault_n = 0
    # `vault_path` vazio ou ausente nao vira Path(""): isso e a pasta de onde o
    # comando rodou, e os .md dela iam para o pacote como se fossem o vault.
    vault_txt = str(cfg_dados.get("vault_path") or "").strip()
    vault = Path(vault_txt) if vault_txt else None
    vault_fora = ""
    ilegiveis: list[str] = []
    if com_vault and vault is None:
        vault_fora = "vault_path is not set in config.json"
    if com_vault and vault is not None and vault.is_dir():
        for p in sorted(vault.rglob("*.md")):
            rel = p.relative_to(vault)
            if any(parte.startswith(".") for parte in rel.parts):
                continue
            try:
                arquivos[f"vault/{rel.as_posix()}"] = p.read_bytes()
            except OSError as e:  # atalho sem destino ou nota sem permissao: o resto do vault vai
                ilegiveis.append(f"{rel.as_posix()}: {e.strerror or e}")
                continue
            vault_n += 1
    manifesto = {
        "format": "delegation-core-export/1",
        "version": __version__,
        "created": datetime.now().isoformat(timespec="seconds"),
        "source_config_dir": str(base),
        "source_vault": vault_txt,
        "scrubbed_keys": tiradas,
        "files": {nome: _sha(b) for nome, b in arquivos.items()},
    }
    tmp = destino.with_suffix(destino.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifesto, indent=2))
        for nome, b in arquivos.items():
            z.writestr(nome, b)
    substituir(tmp, destino)
    return {"path": str(destino), "files": len(arquivos), "vault_notes": vault_n,
            "vault_skipped": vault_fora, "vault_unreadable": ilegiveis,
            "scrubbed_keys": tiradas, "bytes": destino.stat().st_size}


def _sem_barra_no_fim(caminho: str) -> str:
    return caminho.rstrip("/\\")


def _trocar_caminho(valor: str, antigo: str, novo: str) -> str | None:
    """`valor` com o comeco `antigo` trocado por `novo`, ou None se ele nao comeca por esse caminho.

    A barra no fim de um dos lados nao muda o resultado, e o resto leva o separador do destino: com
    `C:\\Users\\me=/home/me`, `C:\\Users\\me\\a\\b` vira `/home/me/a/b`.
    """
    base = _sem_barra_no_fim(antigo)
    if valor == antigo or (base and valor == base):
        return _sem_barra_no_fim(novo) if _sem_barra_no_fim(novo) and not re.fullmatch(r"[A-Za-z]:[/\\]", novo) else novo
    if not valor.startswith((base + "/", base + "\\")):
        return None
    resto = valor[len(base):]
    de_windows, para_windows = (bool(re.match(r"[A-Za-z]:|\\\\", c)) for c in (antigo, novo))
    if de_windows and novo.startswith("/"):
        resto = resto.replace("\\", "/")
    elif para_windows and antigo.startswith("/"):
        resto = resto.replace("/", "\\")
    return _sem_barra_no_fim(novo) + resto


def _trocar(valor, mapa: list[tuple[str, str]]):
    if isinstance(valor, str):
        for antigo, novo in mapa:
            trocado = _trocar_caminho(valor, antigo, novo)
            if trocado is not None:
                return trocado
        return valor
    if isinstance(valor, dict):
        return {_trocar(k, mapa): _trocar(v, mapa) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_trocar(v, mapa) for v in valor]
    return valor


def ler_pacote(origem: Path) -> tuple[dict, dict[str, bytes]]:
    """Manifesto e arquivos, conferindo o sha256 de cada um."""
    with zipfile.ZipFile(origem) as z:
        manifesto = json.loads(z.read("manifest.json"))
        if manifesto.get("format") != "delegation-core-export/1":
            raise ValueError(f"not a delegation-core export: {manifesto.get('format')!r}")
        arquivos = {}
        for nome, sha in manifesto["files"].items():
            if ".." in Path(nome).parts or Path(nome).is_absolute():
                raise ValueError(f"unsafe path in package: {nome}")
            b = z.read(nome)
            if _sha(b) != sha:
                raise ValueError(f"checksum mismatch for {nome}: the package is damaged")
            arquivos[nome] = b
    return manifesto, arquivos


def importar(origem: Path, mapa: list[tuple[str, str]] | None = None, aplicar: bool = False,
             vault_destino: Path | None = None) -> dict:
    from . import config
    manifesto, arquivos = ler_pacote(Path(origem))
    mapa = list(mapa or [])
    base = _cfg_dir()
    plano = []
    conteudo: dict[Path, bytes] = {}

    for nome, b in arquivos.items():
        if nome == "config.json":
            novo = _trocar(json.loads(b), mapa)
            if config.CONFIG_FILE.is_file():
                atual = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8-sig"))
                for k in ("server_token", "client_tokens"):
                    if atual.get(k):
                        novo[k] = atual[k]  # o segredo desta maquina fica
            conteudo[config.CONFIG_FILE] = json.dumps(novo, indent=2).encode("utf-8")
        elif nome.startswith("state/"):
            rel = nome[len("state/"):]
            texto = b
            if rel.endswith(".json") and mapa:
                try:
                    texto = json.dumps(_trocar(json.loads(b), mapa), indent=2).encode("utf-8")
                except ValueError:
                    pass
            if rel == "mcp_workspaces.json":
                texto = _segredos_daqui(texto, base / rel)
            conteudo[base / rel] = texto
        elif nome.startswith("vault/"):
            if vault_destino is None:
                continue
            conteudo[Path(vault_destino) / nome[len("vault/"):]] = b

    for alvo, b in sorted(conteudo.items()):
        plano.append({"target": str(alvo), "action": "replace" if alvo.exists() else "create",
                      "bytes": len(b)})

    resultado = {"manifest": {k: manifesto[k] for k in ("version", "created", "source_vault", "scrubbed_keys")},
                 "plan": plano, "applied": False, "backup_dir": ""}
    if not aplicar:
        return resultado

    backup = base / "import_backup" / datetime.now().strftime("%Y%m%dT%H%M%S")
    for alvo, b in conteudo.items():
        if alvo.exists():
            try:
                rel = alvo.relative_to(base)
            except ValueError:
                # Nota do vault: o caminho dentro do vault, nao so o nome. Com o nome
                # so, duas notas iguais em pastas diferentes dividiam uma copia.
                try:
                    rel = Path("vault") / alvo.relative_to(Path(vault_destino))
                except (ValueError, TypeError):
                    rel = Path("vault") / alvo.name
            copia = backup / rel
            copia.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(alvo, copia)
        alvo.parent.mkdir(parents=True, exist_ok=True)
        tmp = alvo.with_name(alvo.name + ".import.tmp")
        tmp.write_bytes(b)
        if alvo in (config.CONFIG_FILE, base / "mcp_workspaces.json"):
            tmp.chmod(0o600)
        substituir(tmp, alvo)
    resultado["applied"] = True
    resultado["backup_dir"] = str(backup) if backup.exists() else ""
    return resultado


# ── backup com rotacao ───────────────────────────────────────────────────────

def _dir_backups() -> Path:
    return _cfg_dir() / "backups"


def backup(manter: int = 10) -> dict:
    """Um export em backups/, e so os `manter` mais novos ficam."""
    d = _dir_backups()
    nome = d / f"backup-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.zip"
    r = exportar(nome)
    removidos = []
    for velho in sorted(d.glob("backup-*.zip"), reverse=True)[max(1, manter):]:
        velho.unlink(missing_ok=True)
        removidos.append(velho.name)
    r["removed"] = removidos
    return r


def estado_backups() -> dict:
    d = _dir_backups()
    todos = sorted(d.glob("backup-*.zip"), reverse=True) if d.is_dir() else []
    if not todos:
        return {"count": 0, "newest": "", "age_days": None}
    novo = todos[0]
    idade = (datetime.now() - datetime.fromtimestamp(novo.stat().st_mtime)).total_seconds() / 86400
    return {"count": len(todos), "newest": novo.name, "age_days": round(idade, 1)}


# ── CLI ──────────────────────────────────────────────────────────────────────

def cmd_export(args) -> int:
    r = exportar(Path(args.path).expanduser(), com_vault=args.with_vault)
    print(f"exported {r['files']} files ({r['bytes']} bytes) to {r['path']}")
    if r["scrubbed_keys"]:
        print(f"secrets left out: {', '.join(r['scrubbed_keys'])}")
    if r["vault_skipped"]:
        print(f"no vault note was packed: {r['vault_skipped']}")
    for nota in r["vault_unreadable"]:
        print(f"not packed, could not be read: {nota}")
    return 0


def cmd_import(args) -> int:
    mapa = []
    for m in args.map or []:
        if "=" not in m:
            print(f"--map needs OLD=NEW, got {m!r}")
            return 1
        a, b = m.split("=", 1)
        mapa.append((a, b))
    try:
        r = importar(Path(args.path).expanduser(), mapa, aplicar=args.apply,
                     vault_destino=Path(args.vault).expanduser() if args.vault else None)
    except (ValueError, KeyError, zipfile.BadZipFile) as e:
        print(f"cannot import: {e}")
        return 1
    m = r["manifest"]
    print(f"package from v{m['version']}, created {m['created']}, vault {m['source_vault'] or '?'}")
    for p in r["plan"]:
        print(f"  {p['action']:8} {p['target']}")
    if r["applied"]:
        print("applied." + (f" Previous files kept in {r['backup_dir']}" if r["backup_dir"] else ""))
        print("Run `delegation-core reindex` so the index matches the imported state.")
    else:
        print("dry run: nothing written. Repeat with --apply.")
    return 0


def cmd_backup(args) -> int:
    if args.status:
        print(json.dumps(estado_backups()))
        return 0
    r = backup(args.keep)
    print(f"backup written: {r['path']} ({r['files']} files)")
    if r["removed"]:
        print(f"rotated out: {', '.join(r['removed'])}")
    return 0


def registrar(sub) -> dict:
    p = sub.add_parser("export", help="Export config (no secrets) and state to a .zip")
    p.add_argument("path", help="where to write the .zip")
    p.add_argument("--with-vault", action="store_true", help="also pack the vault's markdown")
    p = sub.add_parser("import", help="Import an export .zip (dry run unless --apply)")
    p.add_argument("path", help="the .zip to import")
    p.add_argument("--map", action="append", help="OLD=NEW path prefix rewrite, repeatable")
    p.add_argument("--vault", default="", help="where to unpack vault notes, if the package has them")
    p.add_argument("--apply", action="store_true", help="write the changes (without it, only report what would change)")
    p = sub.add_parser("backup", help="Rotating local backup of config and state")
    p.add_argument("--keep", type=int, default=10, help="backups to keep")
    p.add_argument("--status", action="store_true", help="show the existing backups instead of making one")
    return {"export": cmd_export, "import": cmd_import, "backup": cmd_backup}
