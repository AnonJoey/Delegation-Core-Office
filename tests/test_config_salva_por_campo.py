"""The dashboard saved the whole config from the object loaded at daemon start: a client token revoked
with the CLI came back into force. Now it saves only the fields the request changed (review of 2026-12-25)."""

from __future__ import annotations

import json
from pathlib import Path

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


def _grava_no_meio(monkeypatch, chamada):
    """`chamada(objeto velho)` depois de a CLI ter criado um token no arquivo."""
    Config(engine_mode="hybrid").save()
    velho = Config.load()
    cli = Config.load()
    cli.client_tokens = {"ana": {"token": "t" * 32, "scope": "read"}}
    cli.save_changed(["client_tokens"])
    chamada(velho)
    return json.loads(config_mod.CONFIG_FILE.read_text())


def test_primeira_abertura_nao_apaga_o_que_a_cli_gravou(monkeypatch, tmp_path):
    from delegation_core import primeira_abertura
    disco = _grava_no_meio(monkeypatch, lambda c: primeira_abertura.configurar(c, str(tmp_path / "Vault")))
    assert disco["vault_path"] == str((tmp_path / "Vault").resolve()) and "ana" in disco["client_tokens"]


def test_quarentena_nao_apaga_o_que_a_cli_gravou_nem_troca_de_vault(tmp_path):
    from delegation_core import notes, recuperacao
    for nome in ("A", "B"):
        (tmp_path / nome).mkdir()
    Config(engine_mode="hybrid", vault_path=str(tmp_path / "A")).save()
    vivo = Config.load()
    notes.atualizar_estado(notes.caminho_do_estado(vivo.vault), lambda _e: {"N/x.md": 1.0})
    cli = Config.load()
    cli.client_tokens = {"ana": {"token": "t" * 32, "scope": "read"}}
    cli.vault_path = str(tmp_path / "B")  # editado a mao com o daemon no ar
    cli.save_changed(["client_tokens", "vault_path"])
    recuperacao.pos_em_quarentena(vivo, motivo="teste", novo_caminho=str(tmp_path / "indice_novo"))
    disco = json.loads(config_mod.CONFIG_FILE.read_text())
    assert disco["index_path"] == str(tmp_path / "indice_novo") and "ana" in disco["client_tokens"]
    assert disco["vault_path"] == str(tmp_path / "B")
    assert Path(vivo.vault) == tmp_path / "A" and vivo.index_path == str(tmp_path / "indice_novo")
    assert json.loads(notes.caminho_do_estado(tmp_path / "A").read_text()) == {}
    assert not notes.caminho_do_estado(tmp_path / "B").exists()


def test_salvar_um_ajuste_nao_troca_o_vault_nem_o_modelo_do_daemon(tmp_path):
    """O daemon abriu o indice do vault A com o modelo m1; o arquivo editado vale na proxima subida."""
    Config(vault_path=str(tmp_path / "A"), bge_model="m1").save()
    vivo, cli = Config.load(), Config.load()
    cli.vault_path, cli.bge_model = str(tmp_path / "B"), "m2"
    cli.save_changed(["vault_path", "bge_model"])
    vivo.max_tokens = 777
    vivo.save_changed(["max_tokens"])
    assert (vivo.vault_path, vivo.bge_model) == (str(tmp_path / "A"), "m1")
    disco = json.loads(config_mod.CONFIG_FILE.read_text())
    assert (disco["vault_path"], disco["bge_model"], disco["max_tokens"]) == (str(tmp_path / "B"), "m2", 777)
