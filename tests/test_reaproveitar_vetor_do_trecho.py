"""index_note reaproveita o vetor do trecho cujo texto ja esta no indice; so o resto vai ao modelo.

O BGE-m3 na CPU do gss faz 1,18 trechos por segundo (04/11/2026). Cada nota citante de uma
renomeacao era reembutida inteira: no log de 09/12/2026, de 0,7 a 9 s por nota, e as cinco
renomeacoes da tarde levaram de 30 a 97 s.
"""

from __future__ import annotations

import hashlib
import re

import numpy as np
import pytest

from delegation_core import vault as vault_mod
from delegation_core.config import Config
from delegation_core.vault import VaultManager

DIM = 64


class _Embedder:
    textos: list[str] = []

    def __call__(self, input):
        out = []
        for texto in input:
            type(self).textos.append(texto)
            v = np.zeros(DIM, dtype=np.float32)
            for w in re.findall(r"\w+", texto.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
            n = np.linalg.norm(v)
            out.append((v / n if n else v).tolist())
        return out

    def embed_documents(self, input):
        return self(input)

    def embed_query(self, input):
        return self([input])[0] if isinstance(input, str) else self(list(input))

    def name(self):
        return "falso"


def _secao(i: int) -> str:
    palavras = " ".join(f"palavra{i}x{j}" for j in range(300))
    return f"## Secao {i}\n\n{palavras}\n"


def _nota(n_secoes: int, extra: str = "") -> str:
    return "---\ntitle: Longa\n---\n" + "\n".join(_secao(i) for i in range(n_secoes)) + extra


def _vm(tmp_path, monkeypatch, nome="v"):
    raiz = tmp_path / nome
    (raiz / "Decisions").mkdir(parents=True)
    cfg = Config(vault_path=str(raiz), vault_folders=["Decisions"], index_backend="sqlite", embed_device="cpu")
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    return VaultManager(cfg)


META = {"title": "Longa", "path": "Decisions/longa.md", "folder": "Decisions"}


def _estado(vm):
    g = vm.collection.get(where={"path": META["path"]}, include=["documents", "embeddings", "metadatas"])
    return {i: (d, np.asarray(v, dtype=np.float32).tobytes(), sorted(m.items()))
            for i, d, v, m in zip(g["ids"], g["documents"], g["embeddings"], g["metadatas"])}


@pytest.fixture(autouse=True)
def _zera():
    _Embedder.textos = []


def test_acrescentar_so_embute_o_que_mudou(tmp_path, monkeypatch):
    vm = _vm(tmp_path, monkeypatch)
    assert vm.index_note(_nota(8), dict(META))
    total = len(_Embedder.textos)
    assert total >= 4, "a nota de teste precisa de varios trechos"
    antes = _estado(vm)
    _Embedder.textos = []
    assert vm.index_note(_nota(8, "\nUma linha nova no fim.\n"), dict(META))
    assert 1 <= len(_Embedder.textos) < total
    depois = _estado(vm)
    iguais = [i for i in antes if i in depois and antes[i][0] == depois[i][0]]
    assert iguais and all(antes[i][1] == depois[i][1] for i in iguais)
    assert all(t not in {antes[i][0] for i in iguais} for t in _Embedder.textos)


def test_mesmo_indice_que_embutir_tudo(tmp_path, monkeypatch):
    """Com reaproveitamento ou sem, as linhas gravadas sao as mesmas, vetor a vetor."""
    a = _vm(tmp_path, monkeypatch, "a")
    a.index_note(_nota(6), dict(META))
    a.index_note(_nota(6, "\n[[outra-nota]] citada no fim.\n"), dict(META))
    b = _vm(tmp_path, monkeypatch, "b")
    b.index_note(_nota(6, "\n[[outra-nota]] citada no fim.\n"), dict(META), reaproveitar=False)
    assert _estado(a) == _estado(b)


def test_sem_reaproveitar_embute_tudo(tmp_path, monkeypatch):
    vm = _vm(tmp_path, monkeypatch)
    vm.index_note(_nota(6), dict(META))
    total = len(_Embedder.textos)
    _Embedder.textos = []
    vm.index_note(_nota(6), dict(META), reaproveitar=False)
    assert len(_Embedder.textos) == total
    _Embedder.textos = []
    vm.index_note(_nota(6), dict(META))
    assert _Embedder.textos == []


def test_reindex_forcado_reembute_tudo(tmp_path, monkeypatch):
    vm = _vm(tmp_path, monkeypatch)
    (vm.cfg.vault / "Decisions" / "longa.md").write_text(_nota(6), encoding="utf-8")
    vm.reindex_vault(force=True)
    total = len(_Embedder.textos)
    _Embedder.textos = []
    vm.reindex_vault(force=True)
    assert len(_Embedder.textos) == total
    # a marca do reindex forcado nao sobra na thread: a escrita seguinte reaproveita
    _Embedder.textos = []
    vm.index_note(_nota(6, "\nfim novo\n"), {"title": "Longa", "path": "Decisions/longa.md", "folder": "Decisions"})
    assert 1 <= len(_Embedder.textos) < total


def test_erro_na_leitura_embute_tudo(tmp_path, monkeypatch):
    vm = _vm(tmp_path, monkeypatch)
    vm.index_note(_nota(6), dict(META))
    total = len(_Embedder.textos)
    _Embedder.textos = []
    original = vm.collection.get

    def get(*a, **k):
        if "embeddings" in (k.get("include") or []):
            raise RuntimeError("de proposito")
        return original(*a, **k)

    monkeypatch.setattr(vm.collection, "get", get)
    assert vm.index_note(_nota(6, "\nfim novo\n"), dict(META))
    assert len(_Embedder.textos) == total


def test_rename_so_embute_os_trechos_com_o_link(tmp_path, monkeypatch):
    from delegation_core import notewriter

    vm = _vm(tmp_path, monkeypatch)
    pasta = vm.cfg.vault / "Decisions"
    (pasta / "alvo.md").write_text("---\ntitle: alvo\n---\ncurta\n", encoding="utf-8")
    citante = _nota(8, "\nVer [[alvo]].\n")
    (pasta / "citante.md").write_text(citante, encoding="utf-8")
    vm.reindex_vault(force=True)
    trechos_citante = len(vm._pedacos_da_nota(citante))
    _Embedder.textos = []
    r = notewriter.rename_note(vm, "Decisions/alvo.md", "alvo novo")
    assert r.get("status") == "ok", r
    com_link = [t for t in _Embedder.textos if "[[alvo novo]]" in t]
    assert com_link and len(_Embedder.textos) < trechos_citante


def test_nota_renomeada_so_embute_o_trecho_do_titulo(tmp_path, monkeypatch):
    # Ate 11/12/2026 o rename apagava as linhas do caminho antigo antes de indexar o novo, e a
    # busca do vetor guardado e pelo caminho: a nota renomeada era reembutida inteira.
    from delegation_core import notewriter

    vm = _vm(tmp_path, monkeypatch)
    longa = _nota(8)
    (vm.cfg.vault / "Decisions" / "longa.md").write_text(longa, encoding="utf-8")
    vm.reindex_vault(force=True)
    n_trechos = len(vm._pedacos_da_nota(longa))
    assert n_trechos > 2
    _Embedder.textos = []
    r = notewriter.rename_note(vm, "Decisions/longa.md", "longa nova")
    assert r.get("status") == "ok", r
    # So os trechos com a linha do titulo (o primeiro e, pela sobreposicao, o segundo) vao ao modelo.
    assert _Embedder.textos and all('title: "longa nova"' in t for t in _Embedder.textos)
    assert len(_Embedder.textos) < n_trechos
    novo = vm.collection.get(where={"path": "Decisions/longa nova.md"}, include=["documents", "embeddings"])
    assert len(novo["ids"]) == n_trechos
    assert vm.collection.get(where={"path": "Decisions/longa.md"}, include=[])["ids"] == []
    # O mesmo vetor que embutir o texto novo do zero daria.
    for doc, vetor in zip(novo["documents"], novo["embeddings"]):
        assert np.allclose(np.asarray(vetor, dtype=np.float32), _Embedder()([doc])[0])
