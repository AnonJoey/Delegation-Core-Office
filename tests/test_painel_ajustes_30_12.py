"""Os ajustes e as gravacoes do painel (30/12/2026): valor invalido recusado antes de tocar em algo, e falha que desfaz."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from delegation_core import config, dashboard_api
from delegation_core.config import Config
from delegation_core.tracker import ProcessTracker


@pytest.fixture
def painel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    (tmp_path / "vault").mkdir()
    cfg = Config(vault_path=str(tmp_path / "vault"), llama_ngl=0, llama_ctx=16384, budget_mode="normal", synthesis_lang="pt")
    cfg.save()
    cfg = Config.load()
    monkeypatch.setattr(dashboard_api, "_cfg", cfg)
    respostas = []

    def pedir(rota, corpo):
        h = SimpleNamespace(_read_json_body=lambda: corpo, _send_json=lambda d, status=200: respostas.append((status, d)),
                            _registro_de_processos_desligado=lambda: False,
                            _chamar_tracker=lambda f, **k: f(**k))
        getattr(dashboard_api._Handler, rota)(h)
        return respostas[-1]
    return SimpleNamespace(cfg=cfg, pedir=pedir, disco=lambda: json.loads((tmp_path / "config.json").read_text()))


@pytest.mark.parametrize("ruim", [
    {"max_tokens": 1e999}, {"max_tokens": -5}, {"max_tokens": 1.5}, {"max_tokens": True}, {"search_threshold": float("nan")},
    {"search_threshold": 3}, {"llama_ctx": -1}, {"llama_model": None}, {"engine_mode": "zzz"}, {"llama_ngl": "x"},
    {"synthesis_enabled": "talvez"},
])
def test_um_campo_ruim_nao_aplica_nenhum(painel, ruim):
    antes = painel.disco()
    status, corpo = painel.pedir("_handle_config_update", {"budget_mode": "cpu", **ruim})
    assert status == 400 and next(iter(ruim)) in corpo["error"]
    assert painel.cfg.budget_mode == "normal" and painel.disco() == antes


def test_gravacao_que_falha_devolve_a_memoria_e_a_repeticao_grava(painel, monkeypatch):
    def cheio(self, campos):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(Config, "save_changed", cheio)
        status, corpo = painel.pedir("_handle_config_update", {"synthesis_lang": "en"})
    assert status == 500 and "No space" in corpo["error"] and painel.cfg.synthesis_lang == "pt"
    assert painel.pedir("_handle_config_update", {"synthesis_lang": "en"})[0] == 200
    assert painel.disco()["synthesis_lang"] == "en"


def test_zero_e_valor_valido(painel):
    assert painel.pedir("_handle_config_update", {"llama_ngl": 0, "llama_ctx": 0, "search_threshold": 0})[0] == 200
    assert (painel.cfg.llama_ctx, painel.cfg.search_threshold) == (0, 0.0)


@pytest.mark.parametrize("conteudo", [None, ["x"], {"a": 1}, 3])
def test_nota_so_aceita_texto(painel, conteudo):
    nota = painel.cfg.vault / "a.md"
    nota.write_text("original")
    assert painel.pedir("_handle_note_save", {"path": "a.md", "content": conteudo})[0] == 400
    assert nota.read_text() == "original"


def test_passo_feito_guarda_a_hora_e_o_de_fora_da_faixa_e_recusado(painel, tmp_path, monkeypatch):
    registro = ProcessTracker(tmp_path / "p.json", painel.cfg)
    monkeypatch.setattr(dashboard_api, "_tracker", registro)
    p = registro.create("x", "", ["um", "dois"])
    monkeypatch.setattr("delegation_core.tracker._now", lambda: "primeira")
    registro.update(p["id"], step_done=0)
    monkeypatch.setattr("delegation_core.tracker._now", lambda: "segunda")
    status, corpo = painel.pedir("_handle_processes_update", {"process_id": p["id"], "step_done": 0, "note": None})
    assert status == 200 and corpo["steps"][0]["completed_at"] == "primeira" and corpo["notes"] == []
    assert painel.pedir("_handle_processes_update", {"process_id": p["id"], "step_done": 9})[0] == 400
