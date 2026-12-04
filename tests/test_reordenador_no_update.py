"""baixar_reordenador: o download do modelo do reordenador fica no update, nunca na busca."""
from types import SimpleNamespace

import pytest

from delegation_core import busca_hibrida


@pytest.fixture
def downloads(monkeypatch):
    chamadas = []
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download",
                        lambda repo_id, **kw: chamadas.append(repo_id) or "/cache")
    return chamadas


def _cfg(ligado=True):
    return SimpleNamespace(busca_reordenar=ligado, busca_reordenador_modelo="org/modelo-x")


def test_ja_no_cache_nao_baixa(monkeypatch, downloads):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    assert busca_hibrida.baixar_reordenador(_cfg()) == "ja estava"
    assert downloads == []


def test_fora_do_cache_baixa(monkeypatch, downloads):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: False)
    assert busca_hibrida.baixar_reordenador(_cfg()) == "baixado"
    assert downloads == ["org/modelo-x"]


def test_desligado(monkeypatch, downloads):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: False)
    assert busca_hibrida.baixar_reordenador(_cfg(ligado=False)) == "desligado"
    assert downloads == []


def test_download_que_levanta_vira_texto(monkeypatch):
    import huggingface_hub

    def explode(repo_id, **kw):
        raise OSError("sem rede")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", explode)
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: False)
    r = busca_hibrida.baixar_reordenador(_cfg())
    assert r.startswith("falhou: ") and "sem rede" in r


# ── passo do update-finish: download destacado, nunca dentro dos 300 s ─────────

def _passo(monkeypatch, *, ligado=True, no_cache=False):
    import subprocess
    from types import SimpleNamespace
    from delegation_core import busca_hibrida, cli, config
    lancados = []
    monkeypatch.setattr(config.Config, "load", classmethod(lambda cls: SimpleNamespace(
        busca_reordenar=ligado, busca_reordenador_modelo="")))
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: no_cache)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: lancados.append((a, k)))
    return cli._reordenador_no_update(), lancados


def test_update_lanca_o_download_destacado_quando_falta_o_modelo(monkeypatch):
    r, lancados = _passo(monkeypatch)
    assert r["result"] == "baixando em segundo plano" and len(lancados) == 1
    assert lancados[0][1]["start_new_session"] is True


def test_update_nao_lanca_nada_com_o_modelo_no_cache_ou_desligado(monkeypatch):
    assert _passo(monkeypatch, no_cache=True) == ({"step": "reordenador", "ok": True, "result": "ja estava"}, [])
    r, lancados = _passo(monkeypatch, ligado=False)
    assert r["result"] == "desligado" and lancados == []
