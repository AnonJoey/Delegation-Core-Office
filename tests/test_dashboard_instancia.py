"""A tela Instance e a vigia do processo pai (instancia.py e GET /api/instancia).

Os testes rodam a rota de verdade, por HTTP, com o token, e conferem que o daemon
e o processo so do painel declaram exatamente o que rodam (no Office nao ha
servicos_supervisor, entao `servicos` e sempre None).
"""
from __future__ import annotations

import http.client
import json
import subprocess
import sys
import threading
import time

import pytest

from delegation_core import dashboard_api, instancia
from delegation_core.config import Config
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH, TOKEN


@pytest.fixture
def api(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    cfg = Config(vault_path=str(tmp_path / "vault"), server_port=48765)
    monkeypatch.setattr(dashboard_api, "_cfg", cfg)
    monkeypatch.setenv(instancia.VAR_DONO, "app")
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    porta = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield porta, cfg
    srv.shutdown()
    srv.server_close()


def _get(porta, caminho, cabecalhos=AUTH):
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conn.request("GET", caminho, headers=cabecalhos)
    res = conn.getresponse()
    corpo = res.read()
    conn.close()
    return res.status, corpo


def test_so_painel_nao_promete_mcp(api, monkeypatch):
    porta, _ = api
    monkeypatch.setattr(dashboard_api, "_modo", "so_painel")
    monkeypatch.setattr(dashboard_api, "_porta_painel", porta)
    status, corpo = _get(porta, "/api/instancia")
    d = json.loads(corpo)
    assert status == 200
    assert d["modo"] == "so_painel" and d["dono"] == "app" and d["porta_painel"] == porta
    assert d["mcp_url"] is None and d["porta_mcp"] is None and d["entrada_claude_code"] is None
    assert d["servicos"] is None


def test_no_daemon_traz_o_mcp_sem_o_token(api, monkeypatch):
    porta, cfg = api
    cfg.server_token = TOKEN
    monkeypatch.setattr(dashboard_api, "_modo", "daemon")
    monkeypatch.setattr(dashboard_api, "_porta_painel", porta)
    status, corpo = _get(porta, "/api/instancia")
    d = json.loads(corpo)
    assert status == 200 and d["modo"] == "daemon"
    assert d["mcp_url"] == cfg.server_url and d["porta_mcp"] == 48765
    assert d["entrada_claude_code"]["url"] == cfg.server_url
    assert d["entrada_claude_code"]["headers"]["Authorization"] == f"Bearer {instancia.MARCADOR_TOKEN}"
    assert d["servicos"] is None
    # O token nunca sai na resposta: o cliente ja o tem e troca o marcador por ele.
    assert TOKEN.encode() not in corpo


def test_rota_exige_o_token(api):
    porta, _ = api
    status, _ = _get(porta, "/api/instancia", cabecalhos={})
    assert status == 401


def test_unidade_systemd_do_cgroup(tmp_path):
    cg = tmp_path / "cgroup"
    cg.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/delegation-core.service\n")
    assert instancia.unidade_systemd(cg) == "delegation-core.service"
    cg.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-konsole-1234.scope\n")
    assert instancia.unidade_systemd(cg) is None
    assert instancia.unidade_systemd(tmp_path / "nao-existe") is None


def test_dono_declarado_vence_e_sem_declaracao_olha_o_systemd(tmp_path):
    cg = tmp_path / "cgroup"
    cg.write_text("0::/user.slice/user@1000.service/app.slice/delegation-core.service\n")
    assert instancia.dono({instancia.VAR_DONO: "app"}, cg) == "app"
    assert instancia.dono({}, cg) == "servico"
    cg.write_text("0::/user.slice/user@1000.service/app.slice/app-konsole-1.scope\n")
    assert instancia.dono({}, cg) == "externo"


def test_vigia_chama_quando_o_pai_morre():
    pai = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    sumiu = threading.Event()
    try:
        instancia.vigiar_pai(pai.pid, sumiu.set, intervalo=0.05)
        assert not sumiu.wait(0.3), "chamou com o pai vivo"
        pai.kill()
        pai.wait()
        assert sumiu.wait(5), "nao percebeu o pai morto"
    finally:
        if pai.poll() is None:
            pai.kill()
            pai.wait()


def test_vigia_do_ambiente_so_com_pid_valido():
    assert instancia.vigiar_pai_do_ambiente({}) is None
    assert instancia.vigiar_pai_do_ambiente({instancia.VAR_PAI: "abc"}) is None


def test_daemon_de_verdade_morre_com_o_pai(tmp_path):
    """O processo filho liga a vigia pelo ambiente, como o cmd_run, e sai sozinho quando o pai some."""
    codigo = (
        "import time, os\n"
        "from delegation_core import instancia\n"
        "instancia.encerrar_este_processo.__defaults__ = (1.0,)\n"
        "instancia.vigiar_pai_do_ambiente()\n"
        "time.sleep(60)\n"
    )
    app = subprocess.Popen([sys.executable, "-c",
                            "import subprocess, sys, os, time\n"
                            "env = dict(os.environ, DELEGATION_CORE_PAI_PID=str(os.getpid()))\n"
                            f"f = subprocess.Popen([sys.executable, '-c', {codigo!r}], env=env)\n"
                            "print(f.pid, flush=True)\n"
                            "time.sleep(60)\n"],
                           stdout=subprocess.PIPE, text=True)
    filho = int(app.stdout.readline())
    import psutil
    proc = psutil.Process(filho)
    time.sleep(0.5)
    assert proc.is_running()
    app.kill()
    app.wait()
    try:
        proc.wait(timeout=15)
    except psutil.TimeoutExpired:
        proc.kill()
        pytest.fail("o filho continuou vivo 15 s depois de o pai morrer")


def test_cmd_run_liga_a_vigia_antes_de_servir(monkeypatch, tmp_path):
    """Confere que o cmd_run chama vigiar_pai_do_ambiente antes de subir o servidor."""
    import logging
    import types

    from delegation_core import cli, embeddings, filtro_de_log, hub_local, server
    from delegation_core.config import Config

    ordem = []
    cfg = types.SimpleNamespace(is_configured=lambda: True, bge_model="bge-m3", budget_mode="fixed", tok_sec=0.0,
                                log_path=tmp_path / "server.log")
    monkeypatch.setattr(Config, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(embeddings, "prefer_offline", lambda *a, **k: None)
    monkeypatch.setattr(hub_local, "sem_telemetria", lambda *a, **k: None)
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    monkeypatch.setattr(filtro_de_log, "instalar", lambda *a, **k: None)
    monkeypatch.setenv("FASTMCP_CHECK_FOR_UPDATES", "off")
    monkeypatch.setattr(instancia, "vigiar_pai_do_ambiente", lambda *a, **k: ordem.append("vigia"))
    monkeypatch.setattr(server, "run_server", lambda c: ordem.append(("servir", c)))
    cli.cmd_run(types.SimpleNamespace(recalibrate=False))
    assert ordem == ["vigia", ("servir", cfg)]


def _painel():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1] / "dashboard" / "src"
    return (raiz / "index.html").read_text(encoding="utf-8"), (raiz / "main.js").read_text(encoding="utf-8")


def test_aba_instance_ligada_a_rota():
    html, js = _painel()
    assert 'data-tab="instancia"' in html and 'id="tab-instancia"' in html
    assert 'if (name === "instancia") refreshInstancia();' in js
    assert 'apiGet("/api/instancia")' in js


def test_copia_troca_o_marcador_pelo_token_da_janela():
    _, js = _painel()
    corpo = js[js.index("async function copiarEntradaMcp("):]
    corpo = corpo[:corpo.index("\n}\n")]
    assert ".replaceAll(d.marcador_token, apiToken)" in corpo


def test_app_sobe_o_daemon_inteiro_e_diz_quem_e_o_dono():
    from pathlib import Path
    rs = (Path(__file__).resolve().parents[1] / "dashboard" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
    assert '.args(["-m", "delegation_core", "run"])' in rs
    assert '.env("DELEGATION_CORE_DONO", "app")' in rs and '.env("DELEGATION_CORE_PAI_PID"' in rs
    assert instancia.VAR_DONO == "DELEGATION_CORE_DONO" and instancia.VAR_PAI == "DELEGATION_CORE_PAI_PID"
    assert "get_instance_owner" in rs
