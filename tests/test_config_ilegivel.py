"""Config.json que existe e nao le: o save() recusa em vez de gravar o padrao por cima.

Reproduzido em 12/12/2026 antes da correcao: com JSON quebrado e com o arquivo truncado em
binario, `Config.load()` seguido de `ensure_server_token()` (o que a partida do servidor faz)
deixava o arquivo com vault_path vazio e um token novo. O binario nem ficava no
config_history, porque o historico le texto.
"""
from __future__ import annotations

import json

import pytest

import delegation_core.config as config_mod

REAL = {"vault_path": "/srv/vault", "server_token": "token-antigo", "llama_model": "/m/x.gguf"}
QUEBRADO = (json.dumps(REAL)[:-1] + ",}").encode()
BINARIO = b"\xff\xfe" + json.dumps(REAL).encode()[:20]


@pytest.fixture
def arquivo(monkeypatch, tmp_path):
    f = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", f)
    return f


@pytest.mark.parametrize("conteudo", [QUEBRADO, BINARIO, b"[]", b"null"], ids=["json", "binario", "lista", "null"])
def test_partida_com_config_ilegivel_nao_grava_por_cima(arquivo, conteudo):
    arquivo.write_bytes(conteudo)
    cfg = config_mod.Config.load()
    assert cfg.vault_path == ""  # o load continua sem derrubar quem so le
    with pytest.raises(config_mod.ConfigIlegivel) as e:
        cfg.ensure_server_token()
    assert arquivo.read_bytes() == conteudo
    assert "config_history" in str(e.value) and "could not be read" in str(e.value)


def test_quem_moveu_o_arquivo_ilegivel_pode_gravar(arquivo):
    arquivo.write_bytes(QUEBRADO)
    cfg = config_mod.Config.load()
    arquivo.rename(arquivo.with_name("config.json.ruim"))
    cfg.vault_path = "/novo"
    cfg.save()
    assert json.loads(arquivo.read_text())["vault_path"] == "/novo"


def test_sem_arquivo_grava_como_antes(arquivo):
    cfg = config_mod.Config.load()
    assert cfg.ensure_server_token()
    assert json.loads(arquivo.read_text())["server_token"] == cfg.server_token


def test_arquivo_bom_grava_como_antes(arquivo):
    arquivo.write_text(json.dumps(REAL), encoding="utf-8")
    cfg = config_mod.Config.load()
    cfg.llama_model = "/m/y.gguf"
    cfg.save()
    dados = json.loads(arquivo.read_text())
    assert dados["llama_model"] == "/m/y.gguf" and dados["server_token"] == "token-antigo"
    assert "_ilegivel" not in dados
