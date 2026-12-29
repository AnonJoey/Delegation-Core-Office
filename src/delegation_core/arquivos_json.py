"""Ler e gravar o estado pequeno em JSON que varios modulos guardam em disco.

Seis modulos tinham a propria copia destas duas funcoes (medido em 06/10/2026
por AST). As copias ja divergiam em detalhe: umas aceitavam so lista, outras so
dict, e nem todas criavam a pasta antes de gravar.
"""

from __future__ import annotations

import errno
import json
import os
import secrets
import time
from pathlib import Path

#: Attempts of `os.replace` on Windows, where it is denied (PermissionError, WinError 5) while the
#: destination is open, whatever the sharing mode of whoever opened it (bpo-46003, Eryk Sun). Waits of
#: 0.01 s doubling up to 0.25 s, 1.81 s in all: a reader without the lock holds the file for milliseconds,
#: but an antivirus or the indexer opening a file just written may hold it longer, by an amount not
#: measured (review of fork PR 312). The budget is only spent while the replace keeps being denied.
#: On POSIX a rename does not depend on who has the file open, and a PermissionError there does not go away.
_TENTATIVAS_REPLACE = 12 if os.name == "nt" else 1
_ESPERA_MAX_S = 0.25


def ler_json(caminho: Path, tipo: type = dict):
    """O conteudo, se for do `tipo` pedido; senao um `tipo()` vazio. Nunca levanta."""
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return tipo()
    return dados if isinstance(dados, tipo) else tipo()


_SERVIDOR_NA_THREAD_PRINCIPAL = False


def servidor_na_thread_principal() -> None:
    """`run_server` calls this right before `mcp.run`: from then on, the main thread's loop is the
    server's. Without the mark (the CLI also runs `asyncio.run` on the main thread), `gravar_json`
    always retries."""
    global _SERVIDOR_NA_THREAD_PRINCIPAL
    _SERVIDOR_NA_THREAD_PRINCIPAL = True


def _no_laco_de_eventos() -> bool:
    """Whether this is the server's main thread with its loop running, where sleeping stalls every
    session. A background thread with its own `asyncio.run` (maintenance, `_bg` jobs) may wait, sync
    tools and prompts run in the threadpool, with no loop (measured on fastmcp 3.4.11), and the CLI
    does not set the mark (third review of fork PR 313)."""
    import asyncio
    import threading

    if not _SERVIDOR_NA_THREAD_PRINCIPAL or threading.current_thread() is not threading.main_thread():
        return False
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def substituir(origem: str | Path, alvo: str | Path) -> None:
    """`os.replace` that, on Windows, retries while the destination is open (see above).

    Every file replace in the core goes through here (tests/test_replace_pelo_helper.py, with the
    exceptions and the reason for each). On the server's loop, one attempt only: sleeping there would
    stall every session for up to 1.81 s, and the caller already handles the failure (reviews of fork
    PR 313)."""
    tentativas = 1 if _no_laco_de_eventos() else _TENTATIVAS_REPLACE
    espera = 0.01
    for tentativa in range(tentativas):
        try:
            os.replace(origem, alvo)
            return
        except PermissionError:
            if tentativa == tentativas - 1:
                raise
            time.sleep(espera)
            espera = min(espera * 2, _ESPERA_MAX_S)


#: Como o `tempfile.mkstemp` abre o temporario dele: so cria, nunca abre um arquivo que ja existe.
_SO_CRIAR = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)


def gravar_por_temporario(caminho: Path, texto: str, prefixo: str = "") -> None:
    """Escreve `texto` num temporario de nome unico, na pasta de `caminho`, e troca.

    Nome unico porque dois escritores com o mesmo `<arquivo>.tmp` dividiam o temporario: a troca de um
    levava o texto do outro, talvez pela metade, e a do outro dava FileNotFoundError (medido em
    25/12/2026 com o `proposals.tmp`). O nome e `<prefixo><arquivo>.<8 hex>.tmp`: termina em `.tmp`,
    que e o que as varreduras ja pulam, e `prefixo="."` o esconde de quem lista a pasta de notas.

    Faz o que o `mkstemp` faz, menos o modo: o `mkstemp` cria 0600 e a troca levaria esse modo ao
    arquivo final. Aqui o temporario nasce como o `write_text` de antes o criava, 0o666 menos a umask,
    que so o sistema conhece sem troca-la. Qualquer falha apaga o temporario: com nome unico, a
    gravacao seguinte nao passa por cima do que sobrou.
    """
    caminho = Path(caminho)
    for _ in range(100):
        tmp = os.path.join(caminho.parent, f"{prefixo}{caminho.name}.{secrets.token_hex(4)}.tmp")
        try:
            fd = os.open(tmp, _SO_CRIAR, 0o666)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(errno.EEXIST, "no free temporary name next to", str(caminho))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
        substituir(tmp, caminho)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def gravar_json(caminho: Path, dados) -> None:
    """Grava por arquivo temporario e troca, para nunca deixar JSON pela metade."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        substituir(tmp, caminho)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise
