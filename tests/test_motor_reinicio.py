"""Servidor travado com `comando_reinicio_servidor`: o daemon reinicia o servidor e repete o pedido.

No Mac de 11/12/2026 o mlx_lm.server travou as 22h36 (0% de CPU, 17 MB de memoria). A digestao
percebeu em 15 minutos e parou, como devia, mas ninguem reiniciou o servidor ate as 09h41: 11 horas
paradas. O `launchctl kickstart -k` do launchd trouxe o servidor de volta, e um pedido de 5 tokens
respondeu em 8 s.
"""
from __future__ import annotations

import asyncio
import subprocess

import httpx
import pytest

from delegation_core import engine as eng_mod
from delegation_core.config import Config
from delegation_core.engine import _PRAZO_TETO_S, DelegationEngine, ServidorTravado

KICK = ["launchctl", "kickstart", "-k", "gui/501/com.local.mlx-server"]


class _R:
    status_code = 200

    def __init__(self, texto="ok"):
        self._texto = texto

    def json(self):
        return {"choices": [{"message": {"content": self._texto}, "finish_reason": "stop"}]}


@pytest.fixture(autouse=True)
def _sem_reinicio_anterior(monkeypatch):
    monkeypatch.setattr(eng_mod, "_ultimo_reinicio", None)
    monkeypatch.setattr(eng_mod, "_REINICIO_PASSO_S", 0.0)


def _motor(tmp_path, monkeypatch, respostas, comando=KICK, rc=0):
    engine = DelegationEngine(Config(vault_path=str(tmp_path), comando_reinicio_servidor=comando))
    pedidos, comandos = [], []

    async def _post(url, json=None, timeout=None, **kw):     # noqa: A002
        pedidos.append({"max_tokens": (json or {}).get("max_tokens"),
                        "leitura": timeout.read if timeout is not None else None})
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def _ensure(force=False):
        return True

    def _run(cmd, **kw):
        comandos.append(cmd)
        return subprocess.CompletedProcess(cmd, rc, stdout="", stderr="Could not find service" if rc else "")

    monkeypatch.setattr(eng_mod.calibracao, "ler", lambda *a, **k: 20.0)
    monkeypatch.setattr(engine, "ensure_running", _ensure)
    monkeypatch.setattr(engine._async_client, "post", _post)
    monkeypatch.setattr(eng_mod.subprocess, "run", _run)
    return engine, pedidos, comandos


def _pedir(engine, max_retries=3):
    return asyncio.run(engine.invoke("resuma isto", max_tokens=500, task="digestao", force_local=True,
                                     retry_delay=0, max_retries=max_retries))


def test_reinicia_e_repete_o_pedido(tmp_path, monkeypatch):
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch, [
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"),  # o pedido e a sonda
        _R("."),                                                    # a sonda depois do reinicio
        _R("o resumo"),                                             # o pedido de novo
    ])
    assert _pedir(engine) == "o resumo"
    assert comandos == [KICK]
    assert [p["max_tokens"] for p in pedidos] == [500, 1, 1, 500]
    # o pedido repetido volta ao prazo calculado, e nao ao teto de um servidor so lento
    assert pedidos[3]["leitura"] == pedidos[0]["leitura"] < _PRAZO_TETO_S


def test_espera_o_servidor_subir_depois_do_comando(tmp_path, monkeypatch):
    """Logo depois do kickstart a porta ainda nao aceita conexao: a primeira sonda falha na hora."""
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch, [
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"),
        httpx.ConnectError("recusada"), httpx.ConnectError("recusada"), _R("."),
        _R("o resumo"),
    ])
    assert _pedir(engine) == "o resumo"
    assert comandos == [KICK]


def test_reinicio_na_ultima_tentativa_ainda_tenta_uma_vez(tmp_path, monkeypatch):
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch, [
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"), _R("."), _R("o resumo"),
    ])
    assert _pedir(engine, max_retries=1) == "o resumo"


def test_sem_comando_so_avisa_e_diz_como_ligar(tmp_path, monkeypatch):
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch,
                                       [httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado")], comando=[])
    with pytest.raises(ServidorTravado, match="comando_reinicio_servidor"):
        _pedir(engine)
    assert comandos == []
    assert [p["max_tokens"] for p in pedidos] == [500, 1]


def test_comando_que_falha_para_com_a_saida_dele(tmp_path, monkeypatch):
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch,
                                       [httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado")], rc=113)
    with pytest.raises(ServidorTravado, match="exited with 113: Could not find service"):
        _pedir(engine)
    assert comandos == [KICK] and len(pedidos) == 2


def test_servidor_que_nao_volta_para_depois_da_espera(tmp_path, monkeypatch):
    monkeypatch.setattr(eng_mod, "_REINICIO_ESPERA_S", 0.2)
    monkeypatch.setattr(eng_mod, "_REINICIO_PASSO_S", 0.05)
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch,
                                       [httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado")]
                                       + [httpx.ConnectError("recusada")] * 100)
    with pytest.raises(ServidorTravado, match="did not answer within"):
        _pedir(engine)
    assert comandos == [KICK]


def test_no_maximo_um_reinicio_por_meia_hora(tmp_path, monkeypatch):
    """Se o servidor trava de novo logo depois, reiniciar em laco nao ajuda: a segunda vez so avisa."""
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch, [
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"), _R("."), _R("primeiro"),
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"),
    ])
    assert _pedir(engine) == "primeiro"
    with pytest.raises(ServidorTravado, match="at most once every 1800s"):
        _pedir(engine)
    assert comandos == [KICK]


def test_comando_escrito_numa_linha_so_vira_lista(tmp_path, monkeypatch):
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch, [
        httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"), _R("."), _R("ok"),
    ], comando="launchctl kickstart -k gui/501/com.local.mlx-server")
    assert _pedir(engine) == "ok"
    assert comandos == [KICK]


def test_servidor_so_lento_nao_e_reiniciado(tmp_path, monkeypatch):
    """Controle: a sonda responde, entao nao ha trava e o comando nao roda."""
    engine, pedidos, comandos = _motor(tmp_path, monkeypatch,
                                       [httpx.ReadTimeout("lento"), _R("."), _R("o resumo")])
    assert _pedir(engine) == "o resumo"
    assert comandos == []
