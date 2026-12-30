"""The dashboard saved the whole config from the object loaded at daemon start: a client token revoked
with the CLI came back into force. Now it saves only the fields the request changed (review of 2026-12-25)."""

from __future__ import annotations

import json

from delegation_core import config as config_mod
from delegation_core.config import Config


# ---------------------------------------------------------------- A1: config gravada por campo

def test_salvar_so_o_que_mudou_nao_devolve_token_revogado():
    Config(client_tokens={"vazado": {"token": "t" * 32, "scope": "write"}}).save()
    painel = Config.load()  # o objeto que o daemon carregou na subida
    cli = Config.load()
    cli.client_tokens = {}  # `token revoke` em outro processo
    cli.save()
    painel.engine_mode = "agent"  # o painel muda outra coisa
    painel.save_changed(["engine_mode"])
    no_disco = json.loads(config_mod.CONFIG_FILE.read_text())
    assert no_disco["client_tokens"] == {}, "o token revogado nao volta"
    assert no_disco["engine_mode"] == "agent"
    assert painel.client_tokens == {}, "o objeto do painel passa a ter o que esta no disco"


def test_salvar_campo_sem_config_no_disco_grava_o_objeto():
    c = Config(engine_mode="agent")
    c.save_changed(["engine_mode"])
    assert json.loads(config_mod.CONFIG_FILE.read_text())["engine_mode"] == "agent"


def test_o_painel_grava_so_os_campos_do_pedido(monkeypatch):
    import delegation_core.dashboard_api as api

    Config(client_tokens={"vazado": {"token": "t" * 32, "scope": "write"}}).save()
    carregado = Config.load()
    monkeypatch.setattr(api, "_cfg", carregado)
    cli = Config.load()
    cli.client_tokens = {}
    cli.save()

    class Falso:
        _read_json_body = lambda self: {"engine_mode": "agent"}  # noqa: E731
        enviado: dict = {}

        def _send_json(self, dados, *a, **k):
            Falso.enviado = dados

    api._Handler._handle_config_update(Falso())
    no_disco = json.loads(config_mod.CONFIG_FILE.read_text())
    assert (no_disco["client_tokens"], no_disco["engine_mode"]) == ({}, "agent")
    assert Falso.enviado.get("ok") is True


def test_trocar_o_modo_no_painel_troca_as_instrucoes(monkeypatch):
    """O texto do `initialize` depende do modo e so era montado na subida do daemon."""
    import delegation_core.dashboard_api as api
    from delegation_core import server

    Config(engine_mode="hybrid").save()
    monkeypatch.setattr(api, "_cfg", Config.load())
    antes = server.mcp.instructions

    class Falso:
        _read_json_body = lambda self: {"engine_mode": "agent"}  # noqa: E731
        _send_json = lambda self, *a, **k: None  # noqa: E731
    try:
        server.mcp.instructions = server.instrucoes_para("hybrid")
        assert "ask_vault" in server.mcp.instructions
        api._Handler._handle_config_update(Falso())
        assert "ask_vault" not in server.mcp.instructions
    finally:
        server.mcp.instructions = antes
