"""Os prompts e o texto do `initialize` nao mandam chamar ferramenta que a instalacao escondeu."""
from types import SimpleNamespace

import pytest

from delegation_core import server


@pytest.fixture
def com(monkeypatch):
    def _(ocultas=(), **cfg):
        monkeypatch.setattr(server, "_OCULTAS", dict.fromkeys(ocultas, {}))
        monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=SimpleNamespace(**cfg)))
    return _


def _texto(prompt, *a):
    return getattr(prompt, "fn", prompt)(*a)


@pytest.mark.parametrize("ocultas,cfg,cita", [
    ((), {"engine_mode": "hybrid"}, True),
    ((), {"engine_mode": "local"}, True),
    ((), {"engine_mode": "agent"}, False),
    ((), {"engine_mode": "agent", "local_em_modo_agent": True}, True),
    (("ask_vault",), {"engine_mode": "hybrid"}, False)])
def test_ask(com, ocultas, cfg, cita):
    com(ocultas, **cfg)
    texto = _texto(server.prompt_ask, "qual porta?")
    assert ("ask_vault" in texto) is cita and "qual porta?" in texto
    assert cita or "search_vault" in texto


def test_continue_process(com):
    com(engine_mode="hybrid")
    assert "process_claim" in _texto(server.prompt_continue_process, "proc_1")
    com(("process_create", "process_update", "process_claim"), engine_mode="hybrid")
    texto = _texto(server.prompt_continue_process, "proc_1")
    assert "process_claim" not in texto and "process_update" not in texto
    assert "process_get" in texto and "vault_update_note" in texto
