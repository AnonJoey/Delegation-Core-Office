"""Config.json valido salvo com BOM: todo leitor enxerga o mesmo que sem BOM.

O BOM no comeco nao faz parte do JSON (RFC 8259, secao 8.1) e ha editor e shell que
gravam UTF-8 com ele. Reproduzido em 29/12/2026 antes da correcao: com os tres bytes na
frente, `Config.load()` devolvia o padrao com `_ilegivel` (vault_path vazio), o hook de
exportacao lia `automatic` de um arquivo que dizia `off`, e o middleware lia politica
vazia, entao a regra `block` deixava de valer.
"""
from __future__ import annotations

import json

import pytest

import delegation_core.config as config_mod

BOM = b"\xef\xbb\xbf"
DADOS = {
    "vault_path": "/srv/vault",
    "server_token": "t" * 32,
    "dashboard_port": 8788,
    "engine_mode": "agent",
    "processos_enabled": False,
    "passagem_enabled": True,
    "session_transcripts": {"mode": "off"},
    "llama_binary": "/opt/llama-server",
    "client_tokens": {"leitor": {"token": "a" * 32, "scope": "read"}},
    "tool_policies": {"*": {"dag_run": "block"}},
}


@pytest.fixture
def arquivo(monkeypatch, tmp_path):
    f = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", f)
    f.write_bytes(BOM + json.dumps(DADOS).encode("utf-8"))
    return f


def test_config_load_le_o_arquivo_com_bom(arquivo):
    cfg = config_mod.Config.load()
    assert not getattr(cfg, "_ilegivel", "")
    assert cfg.vault_path == "/srv/vault"
    assert cfg.engine_mode == "agent"
    assert cfg.processos_enabled is False


def test_gravacao_depois_do_bom_sai_sem_bom_e_guarda_o_anterior(arquivo):
    cfg = config_mod.Config.load()
    cfg.llama_binary = "/outro"
    cfg.save()
    bruto = arquivo.read_bytes()
    assert not bruto.startswith(BOM)
    assert json.loads(bruto)["llama_binary"] == "/outro"
    copias = list((arquivo.parent / "config_history").glob("*.json"))
    assert len(copias) == 1
    assert json.loads(copias[0].read_text(encoding="utf-8-sig"))["llama_binary"] == "/opt/llama-server"


def test_hook_de_exportacao_le_o_modo_com_bom(arquivo, monkeypatch):
    from delegation_core.hooks import session_export as hook
    monkeypatch.setattr(hook, "CONFIG_PATH", arquivo)
    assert hook.transcript_mode(hook._load_config()) == "off"


def test_hook_do_brief_le_as_chaves_com_bom(arquivo):
    from delegation_core.hooks import session_start_brief as hook
    assert hook._load_json(arquivo).get("processos_enabled") is False


def test_hook_de_parada_do_modelo_le_com_bom(arquivo, monkeypatch):
    from delegation_core.hooks import llama_session_stop as hook
    monkeypatch.setattr(hook, "CONFIG_PATH", arquivo)
    assert hook.load_config().get("llama_binary") == "/opt/llama-server"


def test_hook_da_passagem_le_com_bom(arquivo, monkeypatch):
    from delegation_core.hooks import passagem_hooks as hook
    monkeypatch.setattr(hook, "CONFIG_PATH", arquivo)
    assert hook._config().get("passagem_enabled") is True


def test_middleware_da_politica_recusa_com_bom(arquivo):
    from delegation_core.governanca import middleware
    middleware._CACHE.clear()
    mw = middleware.PoliticaMiddleware(arquivo, None, cliente=lambda: "um-cliente")
    motivo = mw.decidir("um-cliente", "dag_run", {})
    assert motivo and motivo.startswith("policy_blocked")


def test_tokens_nomeados_valem_com_bom(arquivo):
    from delegation_core import escopos
    escopos._CACHE.clear()
    assert sorted(escopos.ler_tokens(arquivo)) == ["leitor"]


def test_cliente_fino_acha_o_daemon_com_bom(arquivo, monkeypatch):
    from delegation_core import cliente_fino
    monkeypatch.delenv(cliente_fino.DESLIGAR, raising=False)
    assert cliente_fino._destino() == (8788, "t" * 32)


def test_leitores_de_json_do_pacote_com_bom(arquivo):
    from delegation_core import revisoes_config
    from delegation_core.arquivos_json import ler_json
    assert ler_json(arquivo).get("vault_path") == "/srv/vault"
    assert revisoes_config._ler(arquivo).get("vault_path") == "/srv/vault"


def test_installer_ve_o_vault_com_bom(arquivo, monkeypatch):
    from delegation_core import installer
    monkeypatch.setattr(installer, "CONFIG_DIR", arquivo.parent)
    assert installer.config_is_unreadable() is False
    assert installer.configured_vault_path() == "/srv/vault"


def test_doctor_nao_acusa_arquivo_com_bom(arquivo):
    from delegation_core import doctor
    r = doctor.check_config_keys(arquivo)
    assert "ilegivel" not in r["detail"]


def test_export_e_import_leem_o_config_com_bom(arquivo, tmp_path):
    from delegation_core import portabilidade
    pacote = tmp_path / "fora" / "pac.zip"
    portabilidade.exportar(pacote)
    _manifesto, arquivos = portabilidade.ler_pacote(pacote)
    assert json.loads(arquivos["config.json"])["vault_path"] == "/srv/vault"
    portabilidade.importar(pacote, aplicar=True)
    depois = json.loads(arquivo.read_text(encoding="utf-8-sig"))
    assert depois["server_token"] == "t" * 32  # o segredo desta maquina fica


def test_configs_de_cliente_com_bom(tmp_path, monkeypatch):
    """Cursor e OpenCode (escrita), o registro de clientes e o Codex (leitura) e os ganchos no doctor."""
    from delegation_core import clientes_extra, clients, doctor, registro_clientes
    from delegation_core.config import Config
    cfg = Config(server_token="t" * 32)
    entrada = clientes_extra.opencode_entry(cfg)
    arq = tmp_path / "cliente.json"
    arq.write_bytes(b"\xef\xbb\xbf" + json.dumps({"outro": 1, "mcp": {clients.SELF: entrada}}).encode())
    assert registro_clientes._json(arq, "mcp", entrada)[0] == "aligned"
    assert clients.gravar_entrada("opencode", arq, clients.SELF, entrada, raiz="mcp")["status"] != "error"
    assert json.loads(arq.read_text(encoding="utf-8-sig"))["outro"] == 1

    codex = tmp_path / "config.toml"
    codex.write_bytes(b"\xef\xbb\xbf" + clients.codex_block(cfg).encode())
    monkeypatch.setattr(clients, "CODEX_CONFIG", codex)
    assert registro_clientes._codex(cfg)[0] == "aligned"

    ajustes = tmp_path / "settings.json"
    ajustes.write_bytes(b"\xef\xbb\xbf{}")
    assert "unreadable" not in doctor.check_hooks(ajustes)["detail"]
