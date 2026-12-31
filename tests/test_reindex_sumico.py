"""O reindex segura a limpeza do indice quando notas demais somem do disco de uma vez.

Num vault no OneDrive, as notas anteriores a uma data sumiram do disco, e o
reindex seguinte apagou os trechos delas do indice: a ultima copia do texto.
Uma nota apagada de proposito continua saindo do indice como antes.
"""
from __future__ import annotations

import pytest

from delegation_core import sumico, vault as vault_mod, vigia
from delegation_core.config import Config
from delegation_core.vault import VaultManager

from tests.test_reindex_por_conteudo import _Embedder


@pytest.fixture
def vm(tmp_path, monkeypatch):
    raiz = tmp_path / "v"
    (raiz / "Decisions").mkdir(parents=True)
    for i in range(20):
        (raiz / "Decisions" / f"d{i:02d}.md").write_text(
            f"---\ntitle: Decisao {i}\n---\nconteudo da decisao numero {i}\n", encoding="utf-8")
    cfg = Config(vault_path=str(raiz), vault_folders=["Decisions"], index_backend="sqlite",
                 embed_device="cpu", reindex_sumico_minimo=5, reindex_sumico_fracao=0.2)
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    v = VaultManager(cfg)
    v.reindex_vault(force=True)
    sumico.limpar()
    yield v


def _caminhos(v):
    return {m["path"] for m in (v._paged_get(include=["metadatas"]).get("metadatas") or [])}


def test_uma_nota_apagada_sai_do_indice_como_antes(vm):
    (vm.cfg.vault / "Decisions" / "d00.md").unlink()
    vm.reindex_vault()
    assert "Decisions/d00.md" not in _caminhos(vm)
    assert sumico.ler() is None


def test_sumico_em_massa_fica_no_indice_e_vira_alerta(vm):
    for i in range(10):
        (vm.cfg.vault / "Decisions" / f"d{i:02d}.md").unlink()
    vm.reindex_vault()
    assert {f"Decisions/d{i:02d}.md" for i in range(10)} <= _caminhos(vm)
    e = sumico.ler()
    assert e["notas_sumidas"] == 10 and e["notas_no_indice"] == 20
    disparos = vigia.regra_sumico_retido(None)
    assert disparos and "10 notas sumiram" in disparos[0].mensagem


def test_aceitar_solta_a_limpeza_e_apaga_o_aviso(vm):
    for i in range(10):
        (vm.cfg.vault / "Decisions" / f"d{i:02d}.md").unlink()
    vm.reindex_vault()
    vm.reindex_vault(aceitar_sumico=True)
    assert not ({f"Decisions/d{i:02d}.md" for i in range(10)} & _caminhos(vm))
    assert sumico.ler() is None and vigia.regra_sumico_retido(None) == []


def test_notas_que_voltam_desfazem_o_aviso(vm, tmp_path):
    guardadas = {}
    for i in range(10):
        p = vm.cfg.vault / "Decisions" / f"d{i:02d}.md"
        guardadas[p] = p.read_text(encoding="utf-8")
        p.unlink()
    vm.reindex_vault()
    assert sumico.ler() is not None
    for p, texto in guardadas.items():
        p.write_text(texto, encoding="utf-8")
    vm.reindex_vault()
    assert sumico.ler() is None


def test_reindex_em_que_nada_entrou_e_falha_e_uma_nota_avulsa_nao(vm, monkeypatch):
    monkeypatch.setattr(vm, "index_note", lambda *a, **k: False)
    with pytest.raises(vault_mod.ReindexFalhou, match="20 failed"):
        vm.reindex_vault(force=True)
    (vm.cfg.vault / "Decisions" / "nova.md").write_text("texto novo")
    assert vm.reindex_vault() == 0


def test_as_mesmas_notas_que_nunca_entram_so_alertam_uma_vez(vm, monkeypatch):
    def nova(i):
        (vm.cfg.vault / "Decisions" / f"n{i}.md").write_text(f"texto {i}", encoding="utf-8")
    monkeypatch.setattr(vm, "index_note", lambda *a, **k: False)
    for i in range(10):
        nova(i)
    with pytest.raises(vault_mod.ReindexFalhou, match="10 failed"):
        vm.reindex_vault()
    assert vm.reindex_vault() == 0
    nova(10)
    with pytest.raises(vault_mod.ReindexFalhou, match="11 failed"):
        vm.reindex_vault()


def test_falha_que_comeca_junto_de_notas_novas_alerta_na_rodada_seguinte(vm, monkeypatch):
    original = vm.index_note
    for i in range(24):
        (vm.cfg.vault / "Decisions" / f"n{i}.md").write_text(f"texto {i}", encoding="utf-8")
    ruins = {f"Decisions/n{i}.md" for i in range(12)}
    monkeypatch.setattr(vm, "index_note", lambda texto, meta, *a, **k: meta["path"] not in ruins and original(texto, meta, *a, **k))
    assert vm.reindex_vault() == 12
    with pytest.raises(vault_mod.ReindexFalhou, match="12 failed"):
        vm.reindex_vault()
    assert vm.reindex_vault() == 0


def test_menos_notas_falhando_nao_alerta_de_novo(vm, monkeypatch):
    original, ruins = vm.index_note, {f"Decisions/n{i}.md" for i in range(12)}
    for i in range(12):
        (vm.cfg.vault / "Decisions" / f"n{i}.md").write_text(f"texto {i}", encoding="utf-8")
    monkeypatch.setattr(vm, "index_note", lambda texto, meta, *a, **k: meta["path"] not in ruins and original(texto, meta, *a, **k))
    with pytest.raises(vault_mod.ReindexFalhou):
        vm.reindex_vault()
    ruins.discard("Decisions/n0.md")
    assert vm.reindex_vault() == 1
    assert vm.reindex_vault() == 0
