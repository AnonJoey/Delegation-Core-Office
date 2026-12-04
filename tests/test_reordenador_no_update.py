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
