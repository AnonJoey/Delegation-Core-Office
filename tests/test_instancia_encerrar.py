"""`instancia.encerrar_este_processo`: a parada que o vigia do processo pai pede.

A funcao roda numa thread que nao e a principal (a `vigia-do-pai`) e ate
29/12/2026 fazia `os.kill(os.getpid(), SIGTERM)` nos tres sistemas. Pela
documentacao do Python (`os.kill`), no Windows qualquer sinal que nao seja
CTRL_C_EVENT nem CTRL_BREAK_EVENT encerra o processo pela API TerminateProcess,
com o numero do sinal como codigo de saida: o handler de SIGTERM do daemon nao
rodava, e com ele ficavam sem rodar o checkpoint do indice, a parada do worker
e a limpeza do arquivo de sessao.

O que cada teste mede:

- os testes "nesta plataforma" rodam a funcao de verdade num processo filho. No
  Linux e no macOS passam com o codigo antigo e com o novo (la o `os.kill` ja
  entregava o sinal); no Windows sao a medicao do defeito e da correcao, e so o
  CI do Windows os roda;
- os testes "ramo do Windows" forcam, em qualquer sistema, o caminho que o
  Windows segue, com o `os.kill` do filho trocado pelo que a documentacao diz
  que ele faz la (encerra na hora com o codigo do sinal). O caminho novo
  (`_thread.interrupt_main`) e do interpretador, igual nos tres sistemas, entao
  o que se mede aqui e o mesmo mecanismo.

Nenhum teste compara tempo: os prazos do filho so impedem que um defeito
pendure a suite, e o resultado sai do arquivo de marca e do codigo de saida.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import delegation_core
from delegation_core import instancia

#: A pasta que contem o pacote em teste, para o filho importar o mesmo codigo.
SRC = str(Path(delegation_core.__file__).resolve().parents[1])

#: Codigo de saida do filho quando o prazo dele acaba sem ninguem ter pedido a parada.
NADA_ACONTECEU = 7

FILHO = r'''
import asyncio, os, signal, sys, threading, time
from pathlib import Path
from delegation_core import instancia

marca = Path(sys.argv[1])
ramo_do_windows, com_handler, forma = sys.argv[2] == "1", sys.argv[3] == "1", sys.argv[4]

if ramo_do_windows:
    instancia._e_windows = lambda: True

    def _kill_do_windows(pid, sig):
        # Documentacao de os.kill: no Windows, TerminateProcess com o sinal como codigo de saida.
        marca.write_text("TerminateProcess", encoding="utf-8")
        os._exit(int(sig))

    os.kill = _kill_do_windows

estado = {"parar": False}


def handler(signum, frame):
    # Como o do servidor: marca a parada e deixa o laco principal terminar.
    marca.write_text("handler", encoding="utf-8")
    estado["parar"] = True


if com_handler:
    signal.signal(signal.SIGTERM, handler)

# A espera de 300 s nao chega a vencer: quem decide o resultado e o handler, o
# os.kill ou o prazo do laco abaixo.
threading.Thread(target=instancia.encerrar_este_processo, kwargs={"espera_s": 300.0},
                 daemon=True, name="vigia-do-pai").start()

prazo = time.monotonic() + float(sys.argv[5])
if forma == "asyncio":
    async def laco():
        # O laco principal do servidor acorda a cada 0,1 s.
        while not estado["parar"] and time.monotonic() < prazo:
            await asyncio.sleep(0.1)

    asyncio.run(laco())
else:
    while not estado["parar"] and time.monotonic() < prazo:
        time.sleep(0.05)
sys.exit(0 if estado["parar"] else 7)
'''


def _filho(tmp_path, *, ramo_do_windows: bool, com_handler: bool, forma: str = "laco", prazo: float = 60.0):
    marca = tmp_path / "marca.txt"
    env = {**os.environ, "PYTHONPATH": SRC}
    p = subprocess.run([sys.executable, "-c", FILHO, str(marca), "1" if ramo_do_windows else "0",
                        "1" if com_handler else "0", forma, str(prazo)],
                       capture_output=True, env=env, timeout=240)
    texto = marca.read_text(encoding="utf-8") if marca.exists() else None
    return p.returncode, texto, p.stderr.decode("utf-8", "replace")[-800:]


@pytest.mark.parametrize("forma", ["laco", "asyncio"])
def test_nesta_plataforma_o_handler_de_sigterm_roda_e_o_processo_sai_limpo(tmp_path, forma):
    codigo, marca, erro = _filho(tmp_path, ramo_do_windows=False, com_handler=True, forma=forma)
    assert (codigo, marca) == (0, "handler"), erro


@pytest.mark.parametrize("forma", ["laco", "asyncio"])
def test_ramo_do_windows_roda_o_handler_em_vez_de_matar_o_processo(tmp_path, forma):
    codigo, marca, erro = _filho(tmp_path, ramo_do_windows=True, com_handler=True, forma=forma)
    assert marca != "TerminateProcess", "chamou os.kill, que no Windows mata sem rodar o handler"
    assert (codigo, marca) == (0, "handler"), erro


def test_ramo_do_windows_sem_handler_python_encerra_na_hora(tmp_path):
    """`interrupt_main` nao faz nada sem handler Python: ai o caminho continua o de antes,
    em vez de o processo ficar a espera inteira sem ninguem para atender o pedido."""
    codigo, marca, erro = _filho(tmp_path, ramo_do_windows=True, com_handler=False, prazo=10.0)
    assert codigo != NADA_ACONTECEU, "ninguem encerrou o processo: " + erro
    assert (codigo, marca) == (int(signal.SIGTERM), "TerminateProcess"), erro


# ── o caminho escolhido, sem processo filho ─────────────────────────────────

@pytest.fixture
def chamadas(monkeypatch):
    """`encerrar_este_processo` com tudo o que encerra de verdade trocado por registro."""
    feitas: list[tuple] = []
    monkeypatch.setattr(instancia.os, "kill", lambda pid, sig: feitas.append(("os.kill", pid, int(sig))))
    monkeypatch.setattr(instancia.os, "_exit", lambda codigo: feitas.append(("os._exit", codigo)))
    monkeypatch.setattr(instancia._thread, "interrupt_main",
                        lambda *a: feitas.append(("interrupt_main", *[int(x) for x in a])))
    return feitas


def _com_handler(monkeypatch, handler):
    monkeypatch.setattr(instancia.signal, "getsignal", lambda sig: handler)


def test_fora_do_windows_continua_o_os_kill(chamadas, monkeypatch):
    """No POSIX o sinal dirigido ao processo interrompe a thread principal parada numa chamada
    do sistema; `raise_signal` e `interrupt_main`, vindos de outra thread, nao (ver instancia.py)."""
    monkeypatch.setattr(instancia, "_e_windows", lambda: False)
    _com_handler(monkeypatch, lambda s, f: None)
    instancia.encerrar_este_processo(espera_s=0)
    assert chamadas == [("os.kill", os.getpid(), int(signal.SIGTERM)), ("os._exit", 0)]


def test_no_windows_com_handler_python_pede_ao_interpretador(chamadas, monkeypatch):
    monkeypatch.setattr(instancia, "_e_windows", lambda: True)
    _com_handler(monkeypatch, lambda s, f: None)
    instancia.encerrar_este_processo(espera_s=0)
    assert chamadas == [("interrupt_main", int(signal.SIGTERM)), ("os._exit", 0)]


@pytest.mark.parametrize("handler", [signal.SIG_DFL, signal.SIG_IGN, None], ids=["SIG_DFL", "SIG_IGN", "None"])
def test_no_windows_sem_handler_python_continua_o_os_kill(chamadas, monkeypatch, handler):
    monkeypatch.setattr(instancia, "_e_windows", lambda: True)
    _com_handler(monkeypatch, handler)
    instancia.encerrar_este_processo(espera_s=0)
    assert chamadas == [("os.kill", os.getpid(), int(signal.SIGTERM)), ("os._exit", 0)]


def test_a_saida_forcada_vem_mesmo_se_o_pedido_falhar(chamadas, monkeypatch):
    """O `finally` de antes continua: um erro ao pedir a parada nao deixa o processo orfao no ar."""
    monkeypatch.setattr(instancia, "_e_windows", lambda: False)

    def _falha(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(instancia.os, "kill", _falha)
    with pytest.raises(PermissionError):
        instancia.encerrar_este_processo(espera_s=0)
    assert chamadas == [("os._exit", 0)]
