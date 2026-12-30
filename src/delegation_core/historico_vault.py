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
from datetime import datetime
from pathlib import Path
from .codificacao import decodificar
from .arquivos_json import substituir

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


def _estado_do_banco(banco: Path) -> str:
    """"ok", "danificado" ou "ilegivel" (nao deu para ler agora: so na nuvem, travado, sem permissao).

    A diferenca importa: banco ilegivel e tentado de novo na proxima abertura;
    tratado como danificado, ele era deixado de lado para sempre e as versoes
    antigas perdiam o caminho.
    """
    import sqlite3

    try:
        with open(banco, "rb") as f:
            cabecalho = f.read(16)
    except OSError:
        return "ilegivel"
    if cabecalho != b"SQLite format 3\x00":
        return "danificado"
    try:
        con = sqlite3.connect(f"file:{banco}?mode=ro", uri=True, timeout=5)
        try:
            return "ok" if con.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok" else "danificado"
        finally:
            con.close()
    except sqlite3.OperationalError:
        return "ilegivel"
    except sqlite3.DatabaseError:
        return "danificado"


_COLUNAS = "caminho, sha, tamanho, registrado_em, origem, nota"


def _juntar_versoes(antigo: Path, novo: Path) -> int:
    """Poe no banco novo as versoes do antigo que ele nao tem. Devolve quantas.

    O historico ordena as versoes de uma nota pelo `id`; acrescentar as antigas
    no fim as faria parecer as mais novas. Por isso a tabela e reescrita em
    ordem de `registrado_em`, numa transacao so.
    """
    import sqlite3

    o = sqlite3.connect(f"file:{antigo}?mode=ro", uri=True, timeout=10)
    try:
        antigas = o.execute(f"SELECT {_COLUNAS} FROM versoes ORDER BY id").fetchall()
    finally:
        o.close()
    d = sqlite3.connect(str(novo), timeout=30)
    try:
        with d:
            atuais = d.execute(f"SELECT {_COLUNAS} FROM versoes ORDER BY id").fetchall()
            ja = {(r[0], r[1], r[3]) for r in atuais}
            novas = [r for r in antigas if (r[0], r[1], r[3]) not in ja]
            if not novas:
                return 0
            todas = sorted(atuais + novas, key=lambda r: r[3])  # estavel: empate fica na ordem
            d.execute("DELETE FROM versoes")
            d.executemany(f"INSERT INTO versoes ({_COLUNAS}) VALUES (?, ?, ?, ?, ?, ?)", todas)
        return len(novas)
    finally:
        d.close()


def _banco_ja_tratado(nova: Path) -> bool:
    import json

    try:
        banco = json.loads((nova / "trazido-da-pasta-antiga.json").read_text(encoding="utf-8")).get("banco", "")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(banco, str) and bool(banco) and not banco.startswith("ilegivel")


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
    import json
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
                substituir(tmp, destino)
                copiados += 1
            except OSError:
                falhas += 1
    banco_antigo = antiga / "versoes.sqlite3"
    banco_novo = nova / "versoes.sqlite3"
    banco = "nao havia"
    if banco_antigo.is_file() and _banco_ja_tratado(nova):
        banco = json.loads((nova / "trazido-da-pasta-antiga.json").read_text(encoding="utf-8"))["banco"]
    elif banco_antigo.is_file():
        for f in sorted(antiga.glob("versoes.sqlite3*")):
            restante = limite - time.monotonic()
            if restante > 0:
                materialize_if_dataless(f, timeout=min(10.0, restante))
        estado = _estado_do_banco(banco_antigo)
        if estado == "ilegivel":
            banco = "ilegivel agora, tenta de novo na proxima abertura"
        elif estado == "danificado":
            guarda = nova / "banco-da-pasta-antiga"
            guarda.mkdir(exist_ok=True)
            for f in antiga.glob("versoes.sqlite3*"):
                try:
                    shutil.copyfile(f, guarda / f.name)
                except OSError:
                    pass
            banco = "danificado, guardado em banco-da-pasta-antiga/"
        elif not banco_novo.exists():
            origem = sqlite3.connect(f"file:{banco_antigo}?mode=ro", uri=True, timeout=10)
            destino = sqlite3.connect(str(banco_novo))
            try:
                origem.backup(destino)
                banco = "copiado"
            finally:
                destino.close()
                origem.close()
        else:
            # o banco novo ja existe (uma abertura anterior nao conseguiu ler o
            # antigo, ou parou no meio): junta em vez de deixar o antigo de fora
            banco = f"juntado: {_juntar_versoes(banco_antigo, banco_novo)} versoes"
    r = {"de": str(antiga), "para": str(nova), "blobs_copiados": copiados,
         "blobs_que_ja_havia": ja_havia, "blobs_nao_copiados": falhas, "banco": banco}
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
        dados = json.loads(marca.read_text(encoding="utf-8"))
        return (int(dados.get("blobs_nao_copiados", 0)) > 0
                or str(dados.get("banco", "")).startswith("ilegivel"))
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
            _INSTANCIAS[chave] = Historico(pasta, decodificar)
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


def restaurar(vault, rel: str, n: int, versao_id: int = 0) -> dict:
    """Volta a nota `rel` para a versao `n` (1 = a mais nova guardada), ou para a de id `versao_id`.

    A posicao anda quando outra versao entra: entre a lista e o pedido, a foto de hora em hora fazia a `n` ser outra,
    e o texto errado voltava com `status: ok`. O id nao muda.

    Reversivel por construcao: o texto atual e guardado antes, com origem
    "antes de restaurar", entao desfazer uma restauracao e restaurar de novo.
    Uma nota apagada do disco volta a existir no mesmo caminho.
    """
    from .notes import gravar_nota, resolve_in_vault
    from .notewriter import save_note

    cfg = vault.cfg
    h = abrir(cfg)
    if h is None:
        return {"error": "historico desligado (historico_enabled=false)"}
    versoes = h.versoes(rel, limite=10_000)
    escolhida = next((v for v in versoes if (v["id"] == versao_id if versao_id else v["n"] == n)), None)
    n = escolhida["n"] if escolhida else n
    texto = h.texto_da(escolhida) if escolhida else None if versao_id else h.texto(rel, n)
    if texto is None:
        return {"error": f"Version {n} of {rel} not found", "versions": len(versoes)}
    dest = resolve_in_vault(cfg.vault, rel)
    if dest is None:
        return {"error": f"Path outside the vault: {rel}"}
    if dest.is_file():
        h.registrar(rel, dest.read_bytes(), origem="antes de restaurar")
        r = save_note(vault, rel, texto)
    else:
        # a pasta da nota volta aqui; a raiz do vault nao (raiz_vault.py)
        from . import raiz_vault
        if not raiz_vault.presente(cfg.vault):
            return {"error": raiz_vault.mensagem(cfg.vault)}
        dest.parent.mkdir(parents=True, exist_ok=True)
        gravar_nota(dest, texto)
        folder = rel.split("/")[0]
        if vault.index_note(texto, {"title": dest.stem, "path": rel, "folder": folder}):
            vault.stamp_indexed([rel])
        r = {"status": "ok", "path": rel, "bytes": len(texto.encode("utf-8")), "recreated": True}
    if "error" not in r:
        if escolhida:
            r["restored"] = {"id": escolhida["id"], "origin": escolhida["origem"],
                             "saved": datetime.fromtimestamp(escolhida["registrado_em"]).isoformat(timespec="seconds")}
        h.registrar(rel, texto, origem=f"restaurada da versao {n}")
    return r
