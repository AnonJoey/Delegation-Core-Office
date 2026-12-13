"""Sem nome de binario do llama no config, o hook de fim de sessao nao para processo alheio.

`find_pid` separa o llama pelo nome do binario no argv[0] e pela porta no argv. `Path("").name` e "",
que esta em todo nome: com `llama_binary` vazio no config.json, qualquer processo com a porta no argv
passava, e o hook manda SIGTERM, e depois SIGKILL, no pid que ele devolve. Medido em 13/12/2026 contra
o /proc de verdade: um `python -c ... <porta>` alheio voltou. Mesmo defeito do stop do painel
(`dashboard_api._find_llama_process`).
"""
import subprocess
import sys
from pathlib import Path

import pytest

from delegation_core.hooks import llama_session_stop as hook

pytestmark = pytest.mark.skipif(not Path("/proc").is_dir(), reason="find_pid le o /proc")

PORTA = 48735


@pytest.fixture
def alheio():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", str(PORTA)])
    yield p
    p.kill()
    p.wait()


@pytest.mark.parametrize("binario", ["", ".", "/"])
def test_find_pid_sem_nome_de_binario_nao_acha_nada(alheio, binario):
    assert hook.find_pid(binario, PORTA) is None


def test_com_o_binario_o_alheio_continua_de_fora(alheio):
    assert hook.find_pid("/opt/llama/llama-server", PORTA) is None


def test_main_com_llama_binary_vazio_nao_para_ninguem(alheio, tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "LOG", tmp_path / "llama_stop.log")
    monkeypatch.setattr(hook, "SENTRY", tmp_path / "sem-sentinela")
    monkeypatch.setattr(hook, "load_config", lambda: {"llama_port": PORTA, "llama_binary": ""})
    monkeypatch.setattr(hook, "http_json", lambda url, timeout=3.0: {"status": "ok"} if url.endswith("/health") else [])
    monkeypatch.setattr(hook, "other_session_fresh", lambda sid: False)
    parou = []
    monkeypatch.setattr(hook, "stop", lambda pid: parou.append(pid) or "parado")
    assert hook.main("{}") == 0
    assert parou == []
    assert "guarda 5" in (tmp_path / "llama_stop.log").read_text()
