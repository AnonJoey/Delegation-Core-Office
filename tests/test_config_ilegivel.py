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


# ── save_changed e o historico (revisao de 29/12/2026) ───────────────────────
#
# Reproduzido antes da correcao: o painel guarda o objeto que o daemon carregou na subida.
# Com o arquivo do disco editado a mao e ilegivel, `save_changed` trocava o que leu do
# disco por esse objeto antigo e gravava: a edicao a mao se perdia, e a de arquivo que nao
# e texto nem ficava no config_history.

def _painel_com_arquivo_estragado(arquivo, estrago: bytes):
    config_mod.Config(vault_path="/srv/vault", server_token="token-antigo", engine_mode="hybrid").save()
    painel = config_mod.Config.load()  # o objeto que o daemon carregou na subida
    arquivo.write_bytes(estrago)       # edicao a mao, com o daemon no ar
    return painel


@pytest.mark.parametrize("estrago", [QUEBRADO, BINARIO, b"[]"], ids=["json", "binario", "lista"])
def test_save_changed_recusa_com_o_arquivo_do_disco_ilegivel(arquivo, estrago):
    painel = _painel_com_arquivo_estragado(arquivo, estrago)
    painel.synthesis_lang = "pt"
    with pytest.raises(config_mod.ConfigIlegivel) as e:
        painel.save_changed(["synthesis_lang"])
    assert arquivo.read_bytes() == estrago
    assert "could not be read" in str(e.value) and "config_history" in str(e.value)


def test_save_changed_volta_a_gravar_depois_do_conserto(arquivo):
    painel = _painel_com_arquivo_estragado(arquivo, QUEBRADO)
    painel.synthesis_lang = "pt"
    with pytest.raises(config_mod.ConfigIlegivel):
        painel.save_changed(["synthesis_lang"])
    arquivo.write_text(json.dumps({**REAL, "engine_mode": "agent"}), encoding="utf-8")
    painel.save_changed(["synthesis_lang"])
    dados = json.loads(arquivo.read_text())
    assert (dados["synthesis_lang"], dados["engine_mode"]) == ("pt", "agent")


def test_painel_recusado_responde_o_motivo_e_nao_fica_com_a_mudanca_na_memoria(arquivo, monkeypatch):
    import http.client
    import threading

    import delegation_core.dashboard_api as api
    from delegation_core.servidor_http import ServidorHTTP
    from tests._dashboard_auth import AUTH, TOKEN

    painel = _painel_com_arquivo_estragado(arquivo, QUEBRADO)
    monkeypatch.setattr(api, "_cfg", painel)
    monkeypatch.setattr(api, "_token", TOKEN)
    srv = ServidorHTTP(("127.0.0.1", 0), api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        conn.request("POST", "/api/config/update", body=json.dumps({"engine_mode": "agent"}),
                     headers={**AUTH, "Content-Type": "application/json"})
        res = conn.getresponse()
        corpo = json.loads(res.read())
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert res.status >= 400
    assert "could not be read" in corpo["error"]
    assert arquivo.read_bytes() == QUEBRADO
    # sem isto o pedido repetido depois do conserto nao veria diferenca e nao gravaria nada
    assert painel.engine_mode == "hybrid"


def test_preparar_o_backend_de_busca_devolve_a_recusa_como_erro(arquivo, tmp_path):
    from delegation_core import embed_llama

    binario, gguf = tmp_path / "llama-server", tmp_path / "bge.gguf"
    binario.write_text("")
    gguf.write_bytes(b"GGUF")
    cfg = _painel_com_arquivo_estragado(arquivo, QUEBRADO)
    cfg.bge_model = next(iter(embed_llama.GGUF_CATALOGO))
    cfg.embed_llama_binary, cfg.embed_gguf = str(binario), ""
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    embed_llama.gguf_padrao(cfg).write_bytes(b"GGUF")
    r = embed_llama.preparar(cfg, baixar=False, verificar=False)
    assert r["status"] == "error" and r["step"] == "save"
    assert "could not be read" in r["detail"]
    assert arquivo.read_bytes() == QUEBRADO
    assert (cfg.embed_gguf, cfg.embed_backend) == ("", "auto")


def test_historico_guarda_os_bytes_de_arquivo_que_nao_e_texto(arquivo):
    arquivo.write_bytes(BINARIO)
    copia = config_mod.guardar_revisao_anterior(arquivo, "{}")
    assert copia is not None and copia.read_bytes() == BINARIO


def test_save_inteiro_de_objeto_antigo_deixa_o_arquivo_estragado_no_historico(arquivo):
    antigo = _painel_com_arquivo_estragado(arquivo, BINARIO)
    antigo.save()  # o save inteiro de quem carregou antes nao sabe que o arquivo mudou
    copias = [p.read_bytes() for p in (arquivo.parent / "config_history").glob("*.json")]
    assert BINARIO in copias


@pytest.mark.parametrize("no_disco", [b'{\n  "a": 1\n}', b'\xef\xbb\xbf{\n  "a": 1\n}', b'{\r\n  "a": 1\r\n}'],
                         ids=["igual", "com-bom", "fim-de-linha-do-windows"])
def test_historico_nao_guarda_copia_quando_o_texto_e_o_mesmo(arquivo, no_disco):
    arquivo.write_bytes(no_disco)
    assert config_mod.guardar_revisao_anterior(arquivo, '{\n  "a": 1\n}') is None
    assert not (arquivo.parent / "config_history").exists()
