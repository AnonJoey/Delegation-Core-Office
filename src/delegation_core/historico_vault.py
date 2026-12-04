"""Liga o pacote `historico` ao vault: onde fica, o que varre, e quando.

O pacote `historico` nao sabe o que e vault. Este modulo sabe, e e o unico que
precisa saber: le o `cfg`, lista as notas, e embrulha as operacoes em lote.

## Quando fotografa

- **Antes e depois** de cada passe em lote (relink, manutencao, rename), por
  `sob_historico`. O antes guarda o estado que o passe vai mudar; o depois
  marca a versao nova com o nome da operacao, para que a pergunta "quem
  mexeu nesta nota" tenha resposta.
- **Sob demanda**, por `fotografar`, que e o que um agendamento chama.

Falha no historico nunca derruba a operacao: guardar a versao anterior e
protecao, e uma protecao que impede o trabalho de acontecer e pior que nenhuma.
Por isso `sob_historico` engole e registra excecao do proprio historico, mas
nunca a da operacao embrulhada.

`historico_enabled = false` na config desliga tudo, e entao nenhuma linha do
pacote roda.
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger("historico_vault")

_INSTANCIAS: dict[str, object] = {}
_TRAVA = threading.Lock()


def ligado(cfg) -> bool:
    return bool(getattr(cfg, "historico_enabled", True))


def raiz(cfg) -> Path:
    """Onde o historico deste vault mora (`Config.historico_path`)."""
    from .config import raiz_do_historico
    return raiz_do_historico(cfg)


def pasta_antiga(cfg) -> Path | None:
    """A `.historico` de dentro do vault, quando o historico mora em outro lugar e ela existe."""
    from .config import pasta_antiga_do_historico
    return pasta_antiga_do_historico(cfg)


def _integro(banco: Path) -> bool:
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{banco}?mode=ro", uri=True, timeout=5)
        try:
            return con.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        finally:
            con.close()
    except sqlite3.Error:
        return False


def trazer_da_pasta_antiga(antiga: Path, nova: Path, prazo_s: float = 60.0) -> dict:
    """Copia as versoes de `antiga` (dentro do vault) para `nova`. Nunca apaga nada em `antiga`.

    - Blob e endereçado pelo conteudo: copia o que falta, e copiar de novo nao
      muda nada. Blob que a nuvem deixou so na nuvem e nao baixou fica contado
      em `blobs_nao_copiados`, e a proxima abertura tenta de novo.
    - `prazo_s` limita a abertura inteira: quem abre o historico (a tarefa
      horaria, o boletim, as ferramentas de historico) espera no maximo isso.
      Sem o limite, cada blob so na nuvem podia segurar a abertura por 5 s, e
      a abertura seguinte repetia a espera. O que sobra fica para a proxima.
    - Banco integro vem pela API de backup do SQLite, que le um retrato
      consistente mesmo com `-wal` ao lado. Banco danificado nao e usado: os
      arquivos vao para `nova/banco-da-pasta-antiga/`, para um `.recover` a mao,
      e o banco novo nasce vazio. Os blobs continuam todos la, e o resgate
      (`recover-notes`) os le sem o banco.
    """
    import shutil
    import sqlite3

    from .extractor import materialize_if_dataless

    import time

    nova.mkdir(parents=True, exist_ok=True)
    (nova / "objetos").mkdir(exist_ok=True)
    copiados = ja_havia = falhas = 0
    limite = time.monotonic() + prazo_s
    objetos = antiga / "objetos"
    for sub in (sorted(objetos.iterdir()) if objetos.is_dir() else ()):
        if not sub.is_dir():
            continue
        for arq in sub.iterdir():
            if arq.name.endswith(".tmp"):
                continue
            destino = nova / "objetos" / sub.name / arq.name
            if destino.exists():
                ja_havia += 1
                continue
            restante = limite - time.monotonic()
            if restante <= 0:
                falhas += 1  # fica para a proxima abertura
                continue
            try:
                if not materialize_if_dataless(arq, timeout=min(5.0, restante)):
                    raise OSError("so na nuvem")
                destino.parent.mkdir(exist_ok=True)
                tmp = destino.with_name(destino.name + ".tmp")
                shutil.copyfile(arq, tmp)
                tmp.replace(destino)
                copiados += 1
            except OSError:
                falhas += 1
    banco_antigo = antiga / "versoes.sqlite3"
    banco_novo = nova / "versoes.sqlite3"
    banco = "nao havia"
    if banco_antigo.is_file() and not banco_novo.exists():
        if _integro(banco_antigo):
            origem = sqlite3.connect(f"file:{banco_antigo}?mode=ro", uri=True, timeout=10)
            destino = sqlite3.connect(str(banco_novo))
            try:
                origem.backup(destino)
                banco = "copiado"
            finally:
                destino.close()
                origem.close()
        else:
            guarda = nova / "banco-da-pasta-antiga"
            guarda.mkdir(exist_ok=True)
            for f in antiga.glob("versoes.sqlite3*"):
                try:
                    shutil.copyfile(f, guarda / f.name)
                except OSError:
                    pass
            banco = "danificado, guardado em banco-da-pasta-antiga/"
    r = {"de": str(antiga), "para": str(nova), "blobs_copiados": copiados,
         "blobs_que_ja_havia": ja_havia, "blobs_nao_copiados": falhas, "banco": banco}
    import json
    (nova / "trazido-da-pasta-antiga.json").write_text(json.dumps(r, ensure_ascii=False, indent=2),
                                                       encoding="utf-8")
    logger.warning("historico: versoes trazidas de %s para %s: %s", antiga, nova, r)
    return r


def _precisa_trazer(antiga: Path, nova: Path) -> bool:
    import json

    marca = nova / "trazido-da-pasta-antiga.json"
    if not marca.is_file():
        return True
    try:
        return int(json.loads(marca.read_text(encoding="utf-8")).get("blobs_nao_copiados", 0)) > 0
    except (OSError, ValueError, TypeError, AttributeError):
        return True


def abrir(cfg):
    """O Historico deste vault, um por processo. None se desligado.

    Na primeira abertura com o historico fora do vault, traz as versoes da
    `.historico` antiga de dentro dele (`trazer_da_pasta_antiga`).
    """
    if not ligado(cfg):
        return None
    from .historico import Historico

    pasta = raiz(cfg)
    chave = str(pasta)
    with _TRAVA:
        if chave not in _INSTANCIAS:
            antiga = pasta_antiga(cfg)
            if antiga is not None and _precisa_trazer(antiga, pasta):
                try:
                    trazer_da_pasta_antiga(antiga, pasta)
                except Exception as e:  # noqa: BLE001 - trazer e protecao, nao pode impedir abrir
                    logger.warning("historico: nao trouxe as versoes de %s: %s", antiga, e)
            _INSTANCIAS[chave] = Historico(pasta)
        return _INSTANCIAS[chave]


from .listagem_vault import notas_do_vault  # noqa: E402,F401  (nome mantido aqui)


def fotografar(cfg, origem: str = "varredura") -> dict | None:
    h = abrir(cfg)
    if h is None:
        return None
    return h.varrer(cfg.vault, notas_do_vault(cfg), origem=origem)


@contextmanager
def sob_historico(cfg, operacao: str):
    """Fotografa antes e depois da operacao; o historico nunca a derruba."""
    try:
        fotografar(cfg, origem=f"antes de {operacao}")
    except Exception as e:  # noqa: BLE001 - protecao nao pode impedir o trabalho
        logger.warning("historico antes de %s falhou: %s", operacao, e)
    try:
        yield
    finally:
        try:
            fotografar(cfg, origem=operacao)
        except Exception as e:  # noqa: BLE001
            logger.warning("historico depois de %s falhou: %s", operacao, e)


def renomeada(cfg, de: str, para: str) -> None:
    """Leva o historico da nota para o caminho novo. Nunca levanta."""
    try:
        h = abrir(cfg)
        if h is not None:
            h.renomear(de, para)
    except Exception as e:  # noqa: BLE001
        logger.warning("historico nao acompanhou o rename %s -> %s: %s", de, para, e)


def restaurar(vault, rel: str, n: int) -> dict:
    """Volta a nota `rel` para a versao `n` (1 = a mais nova guardada).

    Reversivel por construcao: o texto atual e guardado antes, com origem
    "antes de restaurar", entao desfazer uma restauracao e restaurar de novo.
    Uma nota apagada do disco volta a existir no mesmo caminho.
    """
    from .notes import resolve_in_vault
    from .notewriter import save_note

    cfg = vault.cfg
    h = abrir(cfg)
    if h is None:
        return {"error": "historico desligado (historico_enabled=false)"}
    texto = h.texto(rel, n)
    if texto is None:
        return {"error": f"Version {n} of {rel} not found", "versions": len(h.versoes(rel, limite=10_000))}
    dest = resolve_in_vault(cfg.vault, rel)
    if dest is None:
        return {"error": f"Path outside the vault: {rel}"}
    if dest.is_file():
        h.registrar(rel, dest.read_bytes(), origem="antes de restaurar")
        r = save_note(vault, rel, texto)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(texto, encoding="utf-8")
        folder = rel.split("/")[0]
        if vault.index_note(texto, {"title": dest.stem, "path": rel, "folder": folder}):
            vault.stamp_indexed([rel])
        r = {"status": "ok", "path": rel, "bytes": len(texto.encode("utf-8")), "recreated": True}
    if "error" not in r:
        h.registrar(rel, texto, origem=f"restaurada da versao {n}")
    return r
