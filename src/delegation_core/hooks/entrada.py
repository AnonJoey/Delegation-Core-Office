"""`delegation-core-hook`: um processo por evento de sessao do Claude Code.

    delegation-core-hook session-start   resumo do que mudou no vault e, com
                                         passagem_enabled, a passagem de bastao; dispara
                                         a conferencia das sessoes sem transcricao
    delegation-core-hook session-end     exporta a transcricao, deixa a passagem
                                         automatica e para o modelo local ocioso

O fim de sessao le a entrada do hook uma vez e entrega aos dois passos, em
sequencia, no mesmo processo. Antes eram dois hooks registrados e dois
interpretadores. Um passo que falha nao impede o outro, e nada aqui devolve
erro ao Claude Code: o encerramento da sessao nunca pode quebrar por causa de
um hook.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from . import passagem_hooks

USO = "uso: delegation-core-hook {session-start|session-end|codex-session-start|codex-session-end}"

# The constants are only exposed by subprocess on Windows. Keep their documented
# values here so the stdlib-only hook can be imported and unit-tested on POSIX
# while still creating the intended Windows process flags at runtime.
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _passo(nome: str, fazer: Callable[[], object]) -> None:
    try:
        fazer()
    except Exception as e:  # um passo nunca derruba o outro nem a sessao
        sys.stderr.write(f"delegation-core-hook: {nome} falhou: {type(e).__name__}: {e}\n")


def _pipes_em_utf8() -> None:
    """Le e escreve UTF-8 nos tres fluxos, qualquer que seja a codificacao do pipe.

    O cliente manda o JSON do hook e le a resposta em UTF-8. No Windows, antes
    do Python 3.15 (PEP 686, modo UTF-8 por padrao), um pipe abre na pagina
    ANSI (documentacao de `sys.stdout`: "Non-character devices such as disk
    files and pipes use the system locale encoding (i.e. the ANSI codepage)"),
    com erro estrito na saida. Um titulo
    de processo ou nome de nota com emoji levantava UnicodeEncodeError no
    `print`, o `_passo` engolia o erro e o resumo do inicio de sessao saia
    vazio; acento saia em cp1252, que o cliente le como UTF-8 invalido; e o
    caminho da transcricao com acento chegava trocado ao fim de sessao.

    `errors` vai por extenso porque `reconfigure(encoding=...)` sem ele volta
    ao estrito (documentacao de `io.TextIOWrapper.reconfigure`). Na saida,
    "replace": um nome de arquivo com byte invalido chega do disco como
    substituto solto (PEP 383), e o hook troca o caractere em vez de calar. No
    stderr fica o "backslashreplace" que o interpretador ja usa, e na entrada
    o estrito: payload que nao e UTF-8 continua virando payload vazio em `main`.
    """
    for fluxo, erros in ((sys.stdin, "strict"), (sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            fluxo.reconfigure(encoding="utf-8", errors=erros)
        except Exception:  # fluxo ausente (None) ou trocado por um objeto sem reconfigure
            pass


def _conferir_sessoes_paradas() -> None:
    """Abre noutro processo a conferencia das sessoes paradas sem transcricao em dia, e nao espera por ele.

    O gancho de fim de sessao so roda quando a sessao fecha por bem. Este passo e o que leva ao vault a
    sessao que caiu ou ficou aberta, sem ninguem rodar comando (sessoes_sem_transcricao.disparar).
    """
    from .. import sessoes_sem_transcricao
    sessoes_sem_transcricao.disparar()


def session_start(raw: str = "") -> None:
    from . import session_start_brief
    _passo("session_start_brief", session_start_brief.main)
    _passo("passagem", lambda: passagem_hooks.ao_comecar(raw))
    _passo("sessoes_sem_transcricao", _conferir_sessoes_paradas)


def codex_session_start() -> None:
    """Provide the Delegation Core protocol plus the usual session brief."""
    print(
        "Delegation Core is available in this session. Use its MCP tools for "
        "project context; call heartbeat for lengthy work and export_session "
        "before handoff when a durable project record is useful."
    )
    session_start()


def session_end(raw: str, client: str = "claude") -> None:
    from . import llama_session_stop, session_export
    if client == "claude":
        # Keep the established one-argument hook contract for Claude Code and
        # for third-party wrappers that import this function directly.
        _passo("session_export", lambda: session_export.main(raw))
    else:
        _passo("session_export", lambda: session_export.main(raw, client=client))
    _passo("passagem", lambda: passagem_hooks.ao_terminar(raw))
    _passo("llama_session_stop", lambda: llama_session_stop.main(raw))


def _is_windows() -> bool:
    return os.name == "nt"


def _detached_popen_kwargs() -> dict:
    if _is_windows():
        # CREATE_NO_WINDOW sem DETACHED_PROCESS. Juntos, o Windows ignora o
        # CREATE_NO_WINDOW (documentacao do CreateProcess) e o filho fica SEM
        # console; como o filho e um lancador (o python.exe do venv ou o .exe do
        # console-script) que cria o interpretador de verdade, esse neto e um
        # programa de console sem console para herdar e ganha um novo, visivel.
        # Um console oculto e herdado pelo neto. O filho sobrevive ao pai do
        # mesmo jeito: no Windows isso nao depende de DETACHED_PROCESS.
        return {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def codex_session_end(raw: str) -> None:
    """Return from Codex's three-second SessionEnd hook before export work starts.

    Codex gives hooks a transcript path but limits SessionEnd command handlers to
    three seconds. Persisting the small hook payload and handing it to a detached
    worker keeps closing the client responsive while preserving the documented
    payload for the existing redaction and indexing flow.
    """
    created: list[Path] = []
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return
        from . import session_export
        payload_dir = _payload_dir()
        payload_dir.mkdir(parents=True, exist_ok=True)
        _sweep_stale_payloads(payload_dir)
        transcript = data.get("transcript_path")
        if not session_export.capture_permitted("codex"):
            # The policy says no raw transcript, so nothing may copy one. The
            # worker still runs for the local-model shutdown, but it is never
            # handed a path to read.
            data = {key: value for key, value in data.items() if key != "transcript_path"}
        elif isinstance(transcript, str) and transcript and Path(transcript).is_file():
            # Codex can move the rollout file as soon as SessionEnd returns. Copy
            # it while the hook still owns a live path; the detached worker then
            # reads this private snapshot instead of racing the archive operation.
            with tempfile.NamedTemporaryFile("wb", suffix=".jsonl", prefix="codex-transcript-",
                                             dir=payload_dir, delete=False) as snapshot_file:
                snapshot = Path(snapshot_file.name)
                created.append(snapshot)
                with Path(transcript).open("rb") as source_file:
                    shutil.copyfileobj(source_file, snapshot_file)
            data = dict(data)
            data["transcript_path"] = str(snapshot)
            data["_delegation_core_snapshot_path"] = str(snapshot)
        with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="codex-",
                                         dir=payload_dir, delete=False, encoding="utf-8") as fh:
            payload = Path(fh.name)
            created.append(payload)
            json.dump(data, fh)
        # `-m` poe a pasta corrente na frente dos modulos, e o gancho nasce na pasta do projeto aberto: um
        # json.py de la rodaria no lugar do da biblioteca padrao. `-P` tira essa pasta da busca.
        subprocess.Popen(
            [sys.executable, "-P", "-m", "delegation_core.hooks.entrada", "session-end-file", str(payload)],
            cwd=payload_dir.parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **_detached_popen_kwargs(),
        )
    except Exception as e:
        # No worker will ever clean these up, and one of them holds the raw,
        # unredacted transcript.
        for leftover in created:
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
        sys.stderr.write(f"delegation-core-hook: codex session dispatch failed: {type(e).__name__}: {e}\n")


def _payload_dir() -> Path:
    from ..config import CONFIG_DIR
    return CONFIG_DIR / "session_hook_payloads"


def _inside_payload_dir(path: Path) -> bool:
    try:
        path.resolve().relative_to(_payload_dir().resolve())
        return True
    except (ValueError, OSError):
        return False


#: A worker that never ran (reboot, kill, a failed spawn) leaves its payload and
#: a raw transcript snapshot behind. A live worker finishes in seconds, so
#: anything this old is an orphan.
STALE_PAYLOAD_SECONDS = 24 * 3600


def _sweep_stale_payloads(payload_dir: Path, now: float | None = None) -> None:
    moment = time.time() if now is None else now
    try:
        entries = list(payload_dir.glob("codex-*"))
    except OSError:
        return
    for entry in entries:
        try:
            if moment - entry.stat().st_mtime > STALE_PAYLOAD_SECONDS:
                entry.unlink()
        except OSError:
            pass


def session_end_file(payload: str) -> None:
    path = Path(payload)
    if not _inside_payload_dir(path):
        sys.stderr.write("delegation-core-hook: refusing a session payload outside the payload directory\n")
        return
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        sys.stderr.write(f"delegation-core-hook: cannot read session payload: {e}\n")
        return
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    snapshot_path = data.get("_delegation_core_snapshot_path") if isinstance(data, dict) else None
    try:
        session_end(raw, client="codex")
    finally:
        if isinstance(snapshot_path, str) and _inside_payload_dir(Path(snapshot_path)):
            try:
                Path(snapshot_path).unlink(missing_ok=True)
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    _pipes_em_utf8()
    args = sys.argv[1:] if argv is None else argv
    evento = args[0] if args else ""
    if evento == "session-start":
        try:
            raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        except Exception:
            raw = ""
        session_start(raw)
        return 0
    if evento == "session-end":
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
        session_end(raw)
        return 0
    if evento == "codex-session-start":
        codex_session_start()
        return 0
    if evento == "codex-session-end":
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
        codex_session_end(raw)
        return 0
    if evento == "session-end-file" and len(args) == 2:
        session_end_file(args[1])
        return 0
    sys.stderr.write(USO + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
