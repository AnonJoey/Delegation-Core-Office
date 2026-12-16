"""Primeira abertura: o app num computador sem config (primeira_abertura.py e o modo do dashboard_api).

Sem vault configurado, o processo do painel serve apenas /api/first-run (exigindo o token),
faz o passo inicial do vault e recusa sobrescrever o vault de quem ja tem um.
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from delegation_core import config as config_mod
from delegation_core import dashboard_api, wizard
from delegation_core.config import Config
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH

RAIZ = Path(__file__).resolve().parents[1]


def _pedir(port, metodo, caminho, corpo=None, cabecalhos=AUTH):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    dados = json.dumps(corpo).encode() if corpo is not None else None
    h = dict(cabecalhos)
    if dados is not None:
        h["Content-Type"] = "application/json"
    conn.request(metodo, caminho, body=dados, headers=h)
    res = conn.getresponse()
    corpo_resp = json.loads(res.read() or b"null")
    conn.close()
    return res.status, corpo_resp


@pytest.fixture
def servidor(monkeypatch):
    cfg = Config()
    cfg.server_token = "token-que-ja-estava"
    monkeypatch.setattr(dashboard_api, "_cfg", cfg)
    monkeypatch.setattr(dashboard_api, "_modo", "primeira_abertura")
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], cfg
    srv.shutdown()
    srv.server_close()


def test_sem_vault_so_a_rota_da_primeira_abertura_responde(servidor):
    port, _ = servidor
    status, corpo = _pedir(port, "GET", "/api/status")
    assert status == 503 and corpo["error_type"] == "disabled" and "first-run" in corpo["error"]
    status, corpo = _pedir(port, "GET", "/api/first-run")
    assert status == 200 and corpo["configured"] is False and corpo["vault_path"] == ""
    assert corpo["suggested_vault"].endswith(str(Path("Documents") / "Delegation Core"))
    # Sem token continua 401: o modo nao abre porta.
    assert _pedir(port, "GET", "/api/first-run", cabecalhos={})[0] == 401


def test_pasta_nova_vira_o_vault_com_as_pastas_padrao_e_modo_agente(servidor, tmp_path):
    port, cfg = servidor
    alvo = tmp_path / "notas" / "vault"
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(alvo)})
    assert status == 200, corpo
    assert corpo["configured"] is True and corpo["created"] is True and corpo["vault_path"] == str(alvo.resolve())
    assert corpo["folders"] == list(wizard.PASTAS_PADRAO)
    assert all((alvo / nome).is_dir() for nome in wizard.PASTAS_PADRAO)
    gravado = json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))
    assert gravado["vault_path"] == str(alvo.resolve()) and gravado["engine_mode"] == "agent"
    assert gravado["server_token"] == "token-que-ja-estava"
    assert Config.load().is_configured()


def test_pasta_com_subpastas_fica_com_as_da_pessoa(servidor, tmp_path):
    port, _ = servidor
    alvo = tmp_path / "vault"
    for nome in ("Trabalho", ".obsidian", "_inbox"):
        (alvo / nome).mkdir(parents=True)
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(alvo)})
    assert status == 200 and corpo["created"] is False and corpo["folders"] == ["Trabalho"]
    assert not (alvo / wizard.PASTAS_PADRAO[0]).exists()


@pytest.mark.parametrize("caso", ["vazio", "relativo", "arquivo", "dentro_da_config"])
def test_recusas(servidor, tmp_path, caso):
    port, cfg = servidor
    arquivo = tmp_path / "uma-nota.md"
    arquivo.write_text("x", encoding="utf-8")
    caminho = {"vazio": "  ", "relativo": "Documents/Vault", "arquivo": str(arquivo),
               "dentro_da_config": str(config_mod.CONFIG_DIR / "vault")}[caso]
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": caminho})
    assert status == 400 and corpo["error_type"] == "invalid_input", corpo
    assert cfg.vault_path == "" and not config_mod.CONFIG_FILE.exists()


def test_nao_troca_o_vault_de_quem_ja_tem_um(servidor, tmp_path):
    port, cfg = servidor
    assert _pedir(port, "POST", "/api/first-run", {"vault_path": str(tmp_path / "primeiro")})[0] == 200
    status_re, estado_re = _pedir(port, "GET", "/api/first-run")
    assert status_re == 200 and estado_re["configured"] is True and estado_re["restart_required"] is True
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(tmp_path / "segundo")})
    assert status == 400 and "already has a vault" in corpo["error"]
    assert cfg.vault_path == str((tmp_path / "primeiro").resolve()) and not (tmp_path / "segundo").exists()


def test_config_ilegivel_nao_e_sobrescrita(servidor, tmp_path):
    port, cfg = servidor
    cfg._ilegivel = "JSONDecodeError: Expecting value"
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(tmp_path / "v")})
    assert status == 400 and "could not be read" in corpo["error"] and not (tmp_path / "v").exists()


def test_vault_em_pasta_sincronizada_deixa_o_indice_fora(servidor, tmp_path):
    port, _ = servidor
    alvo = tmp_path / "OneDrive" / "Vault"
    status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(alvo)})
    assert status == 200
    assert corpo["index_path"] == str(config_mod.CONFIG_DIR / "indice")


def test_o_processo_do_painel_sem_config_sobe_e_serve_a_primeira_abertura(tmp_path):
    """O processo que o app sobe (`python -m delegation_core.dashboard_api --port 0`), numa HOME vazia: tem de
    imprimir a linha da porta, que o app le, em vez de sair com "not configured"."""
    casa = tmp_path / "casa"
    casa.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("DELEGATION_CORE_")}
    env.update(HOME=str(casa), USERPROFILE=str(casa), PYTHONPATH=str(RAIZ / "src"), HF_HUB_OFFLINE="1",
               FASTMCP_DISABLE_UPDATE_CHECK="1")
    proc = subprocess.Popen([sys.executable, "-m", "delegation_core.dashboard_api", "--port", "0"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        linha = proc.stdout.readline()
        assert "listening on http://127.0.0.1:" in linha, (linha, proc.poll(), proc.stderr.read() if proc.poll() is not None else "")
        port = int(linha.rsplit(":", 1)[1])
        token = json.loads((casa / ".delegation_core" / "config.json").read_text(encoding="utf-8"))["server_token"]
        auth = {"Authorization": f"Bearer {token}"}
        assert _pedir(port, "GET", "/api/first-run", cabecalhos=auth)[1]["configured"] is False
        assert _pedir(port, "GET", "/api/processes?status=active", cabecalhos=auth)[0] == 503
        status, corpo = _pedir(port, "POST", "/api/first-run", {"vault_path": str(casa / "Vault")}, cabecalhos=auth)
        assert status == 200 and corpo["configured"] is True
        gravado = json.loads((casa / ".delegation_core" / "config.json").read_text(encoding="utf-8"))
        assert gravado["vault_path"] == str((casa / "Vault").resolve()) and gravado["server_token"] == token
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def test_a_tela_pergunta_pela_primeira_abertura_antes_de_qualquer_painel():
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    corpo = js[js.index("async function main() {"):]
    corpo = corpo[:corpo.index("\n}\n")]
    pergunta = corpo.index('apiGet("/api/first-run")')
    assert pergunta < corpo.index("refreshStatus();") and pergunta < corpo.index("loadEngineMode();")
    assert "mostrarPrimeiraAbertura(primeira);\n    return;" in corpo
    html = (RAIZ / "dashboard" / "src" / "index.html").read_text(encoding="utf-8")
    for ident in ("primeira-abertura", "primeira-abertura-pasta", "primeira-abertura-usar", "primeira-abertura-saida"):
        assert f'id="{ident}"' in html
