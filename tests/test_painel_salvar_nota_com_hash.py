"""Salvar nota pelo editor do painel nao passa por cima do que mudou depois de abrir.

A rota de gravacao chamava `save_note` sem conferir nada: o que um agente anexava pelo MCP entre o
painel abrir a nota e salvar sumia sem aviso (a versao anterior ia para o historico, mas ninguem era
avisado). Agora o GET da nota devolve o hash do arquivo, o mesmo do `vault_note_hash`, e o POST que
manda `expected_hash` recebe 409 com o hash atual quando a nota mudou. Sem o campo a rota grava como
sempre gravou: as telas antigas, embutidas no aplicativo de desktop, nao o mandam.
"""
from __future__ import annotations

import http.client
import json

import pytest

from delegation_core import dashboard_api, historico_vault, memoria
from delegation_core.config import Config
from delegation_core.tracker import ProcessTracker
from tests._dashboard_auth import AUTH, TOKEN

NOTA = "Fixes/a.md"


class VaultFalso:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def painel(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    raiz = tmp_path / "vault"
    (raiz / "Fixes").mkdir(parents=True)
    (raiz / "Fixes" / "a.md").write_text("original\n", encoding="utf-8")
    cfg = Config(vault_path=str(raiz), vault_folders=["Fixes"])
    for nome in ("_cfg", "_vault", "_tracker"):
        monkeypatch.setattr(dashboard_api, nome, None)
    cfg.server_token = TOKEN
    historico_vault._INSTANCIAS.clear()
    servidor = dashboard_api.serve_in_process(cfg, VaultFalso(cfg), ProcessTracker(tmp_path / "p.json"), port=0)
    yield servidor.server_address[1], raiz / "Fixes" / "a.md"
    servidor.shutdown()
    servidor.server_close()
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


def _req(porta, metodo, caminho, corpo=None):
    c = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    dados = json.dumps(corpo).encode() if corpo is not None else None
    c.request(metodo, caminho, body=dados, headers={**AUTH, **({"Content-Type": "application/json"} if dados else {})})
    r = c.getresponse()
    body = json.loads(r.read())
    c.close()
    return r.status, body


def _abrir(porta) -> dict:
    s, nota = _req(porta, "GET", f"/api/vault/note?path={NOTA}")
    assert s == 200
    return nota


def _origens(porta) -> list[str]:
    return [v["origem"] for v in _req(porta, "GET", f"/api/vault/note/history?path={NOTA}")[1]["versions"]]


def test_abrir_a_nota_devolve_o_hash_do_arquivo(painel):
    porta, arq = painel
    nota = _abrir(porta)
    assert nota["content"] == "original\n"
    assert nota["hash"] == memoria.hash_texto(arq.read_bytes())


def test_salvar_com_o_hash_de_antes_da_mudanca_recusa_com_409_e_nao_toca_a_nota(painel):
    porta, arq = painel
    aberta = _abrir(porta)
    # Um agente anexa pelo MCP entre o painel abrir a nota e salvar.
    arq.write_text("original\n\nanexado pelo agente\n", encoding="utf-8")
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "edicao do painel\n", "expected_hash": aberta["hash"]})
    assert s == 409, "a gravacao passou por cima do que o agente anexou, sem aviso"
    assert r["current_hash"] == memoria.hash_texto(arq.read_bytes()) and r["expected_hash"] == aberta["hash"]
    assert "error" in r
    assert arq.read_text(encoding="utf-8") == "original\n\nanexado pelo agente\n"
    assert _origens(porta) == [], "gravacao recusada nao entra no historico"


def test_salvar_com_o_hash_atual_grava_e_devolve_o_hash_novo(painel):
    porta, arq = painel
    aberta = _abrir(porta)
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "primeira edicao\n", "expected_hash": aberta["hash"]})
    assert s == 200 and arq.read_text(encoding="utf-8") == "primeira edicao\n"
    assert r["hash"] == memoria.hash_texto(arq.read_bytes()) != aberta["hash"]
    # O hash devolvido serve para a gravacao seguinte, e o de antes ja nao serve.
    assert _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "x\n", "expected_hash": aberta["hash"]})[0] == 409
    s, r2 = _req(porta, "POST", "/api/vault/note/save",
                 {"path": NOTA, "content": "segunda edicao\n", "expected_hash": r["hash"]})
    assert s == 200 and arq.read_text(encoding="utf-8") == "segunda edicao\n"
    assert _origens(porta).count("editada no painel") == 2


@pytest.mark.parametrize("extra", [{}, {"expected_hash": ""}, {"expected_hash": None}])
def test_salvar_sem_o_hash_grava_como_sempre_gravou(painel, extra):
    porta, arq = painel
    _abrir(porta)
    arq.write_text("mudou por fora\n", encoding="utf-8")
    s, r = _req(porta, "POST", "/api/vault/note/save", {"path": NOTA, "content": "tela antiga\n", **extra})
    assert s == 200 and r["status"] == "ok"
    assert arq.read_text(encoding="utf-8") == "tela antiga\n"


def test_nota_que_nao_existe_continua_400_mesmo_com_hash(painel):
    porta, _ = painel
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": "Fixes/nao-existe.md", "content": "x", "expected_hash": "0123456789abcdef"})
    assert s == 400 and "error" in r
