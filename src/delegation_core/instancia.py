"""Who runs this Delegation Core instance, where clients connect, and parent lifecycle watching.

When the desktop app starts the daemon as a child process, it sets DELEGATION_CORE_DONO=app and
DELEGATION_CORE_PAI_PID=<app pid>. If the app exits abruptly without closing the window, the
parent watchdog stops this daemon so it does not hold ports or GPU memory as an orphan.
"""

from __future__ import annotations

import _thread
import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

# Who started the process, when the launcher identifies itself. The desktop app sets "app";
# without the variable, the systemd unit (when present) or "externo" (CLI or another program).
VAR_DONO = "DELEGATION_CORE_DONO"
VAR_PAI = "DELEGATION_CORE_PAI_PID"
# The dashboard copies the MCP client snippet with this placeholder in place of the bearer token
# and substitutes the token it already holds in memory, so the token never leaves the API body.
MARCADOR_TOKEN = "<server_token>"


def unidade_systemd(cgroup: Path = Path("/proc/self/cgroup")) -> str | None:
    """Return the systemd .service unit containing this process, or None outside Linux/systemd."""
    try:
        linhas = cgroup.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for linha in linhas:
        caminho = linha.rsplit(":", 1)[-1]
        partes = [p for p in caminho.split("/") if p]
        # user@1000.service is the user manager, not the unit of this process.
        for parte in reversed(partes):
            if parte.endswith(".service") and not parte.startswith("user@"):
                return parte
    return None


def dono(env: dict | None = None, cgroup: Path = Path("/proc/self/cgroup")) -> str:
    env = os.environ if env is None else env
    declarado = (env.get(VAR_DONO) or "").strip()
    if declarado:
        return declarado
    return "servico" if unidade_systemd(cgroup) else "externo"


def _inicio_do_processo() -> float:
    try:
        import psutil
        return psutil.Process().create_time()
    except Exception:  # noqa: BLE001 - without psutil, fall back to module load time
        return _CARREGADO


_CARREGADO = time.time()


def descrever(cfg: Any, modo: str, porta_painel: int | None, clientes: int,
              servicos: dict | None = None, agora: float | None = None) -> dict:
    """Describe this running instance. `modo` is 'daemon' or 'so_painel'."""
    from . import __version__
    from .config import CONFIG_DIR

    agora = time.time() if agora is None else agora
    inicio = _inicio_do_processo()
    no_daemon = modo == "daemon"
    entrada = None
    if no_daemon:
        entrada = {"type": "http", "url": cfg.server_url,
                   "headers": {"Authorization": f"Bearer {MARCADOR_TOKEN}"}}
    return {
        "modo": modo,
        "dono": dono(),
        "unidade_systemd": unidade_systemd(),
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "versao": __version__,
        "python": sys.version.split()[0],
        "desde": datetime.fromtimestamp(inicio, timezone.utc).isoformat(timespec="seconds"),
        "ha_s": max(0, round(agora - inicio)),
        "mcp_url": cfg.server_url if no_daemon else None,
        "porta_mcp": getattr(cfg, "server_port", None) if no_daemon else None,
        "porta_painel": porta_painel,
        "pasta_config": str(CONFIG_DIR),
        "vault_path": getattr(cfg, "vault_path", "") or None,
        "modo_orcamento": getattr(cfg, "budget_mode", None),
        "servicos": servicos,
        "clientes": clientes,
        "entrada_claude_code": entrada,
        "marcador_token": MARCADOR_TOKEN if entrada else None,
    }


def vigiar_pai(pid: int, ao_sumir: Callable[[], None], intervalo: float = 2.0) -> threading.Thread:
    """Call `ao_sumir` once when process `pid` disappears (or becomes a zombie).

    psutil.Process records the process create_time, so a recycled PID still counts as gone.
    """
    import psutil

    try:
        pai = psutil.Process(pid)
    except (psutil.Error, ValueError):
        pai = None

    def _vigiar():
        while pai is not None:
            try:
                if not pai.is_running() or pai.status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.Error:
                break
            time.sleep(intervalo)
        logger.info("the process that started this instance (pid %s) is gone, shutting down", pid)
        ao_sumir()

    t = threading.Thread(target=_vigiar, daemon=True, name="vigia-do-pai")
    t.start()
    return t


def _e_windows() -> bool:
    return os.name == "nt"


def encerrar_este_processo(espera_s: float = 15.0) -> None:
    """Ask this process for a graceful shutdown (SIGTERM), then force exit after `espera_s`.

    On Windows `os.kill(pid, SIGTERM)` is TerminateProcess: the daemon's handler would not run, nor the
    index checkpoint it does. There the interpreter is asked to run the handler in the main thread
    (`interrupt_main`). It does nothing without a Python handler, so in that case `os.kill` stays. On
    POSIX the real signal is kept: it also wakes a main thread blocked in a system call.
    """
    try:
        if _e_windows() and callable(signal.getsignal(signal.SIGTERM)):
            _thread.interrupt_main(signal.SIGTERM)
        else:
            os.kill(os.getpid(), signal.SIGTERM)
    finally:
        time.sleep(espera_s)
        sys.stderr.flush()
        os._exit(0)


def vigiar_pai_do_ambiente(env: dict | None = None) -> threading.Thread | None:
    """Start the parent watchdog when `DELEGATION_CORE_PAI_PID` is set; return None otherwise."""
    env = os.environ if env is None else env
    bruto = (env.get(VAR_PAI) or "").strip()
    if not bruto:
        return None
    try:
        pid = int(bruto)
    except ValueError:
        logger.warning("%s=%r is not a pid; not watching a parent", VAR_PAI, bruto)
        return None
    return vigiar_pai(pid, encerrar_este_processo)
