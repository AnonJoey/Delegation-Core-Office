"""Nome de nota vazio nao casa nota nenhuma.

29/12/2026: `"" in nome` e sempre verdadeiro, entao a busca por parte do nome
devolvia todas as notas para o pedido vazio. Num vault com uma nota so, `""` e
`".md"` resolviam para ela, inclusive no `vault_update_note`, que acrescentava o
texto. `" "` casava toda nota com espaco no nome.

A busca por parte aqui e a do `VaultManager` de verdade, sobre um vault falso
que so troca o indice.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import historico_vault
from delegation_core.nome_de_nota import resolver_unica
from delegation_core.vault import VaultManager

VAZIOS = ["", ".md", " ", "   ", "\t", " .md", ".md ", "  .md  ", "\n"]


class VaultFalso:
    update_note = VaultManager.update_note
    find_notes_by_stem = VaultManager.find_notes_by_stem
    _parse_frontmatter = VaultManager._parse_frontmatter
    collection = object()

    def __init__(self, cfg):
        self.cfg = cfg
        self.indexadas: list[str] = []

    def _ensure_ready(self):
        pass

    def index_note(self, texto, meta, doc_id: str = ""):
        self.indexadas.append(meta["path"])
        return True

    def stamp_indexed(self, rels):
        return len(rels)


def _vault(tmp_path, monkeypatch, notas):
    raiz = tmp_path / "vault"
    for pasta in ("Decisions", "Fixes"):
        (raiz / pasta).mkdir(parents=True)
    for rel, texto in notas.items():
        (raiz / rel).write_text(texto, encoding="utf-8")
    v = VaultFalso(SimpleNamespace(vault=raiz, vault_folders=["Decisions", "Fixes"], historico_enabled=True,
                                   redigir_segredos=True))
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_post_write_links", lambda *a, **k: None)
    return v


@pytest.fixture
def uma_nota(tmp_path, monkeypatch):
    historico_vault._INSTANCIAS.clear()
    yield _vault(tmp_path, monkeypatch, {"Decisions/unica.md": "# unica\n\ntexto original.\n"})
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


@pytest.mark.parametrize("nome", VAZIOS)
def test_nome_vazio_e_recusado_no_vault_de_uma_nota_so(uma_nota, nome):
    alvo, erro = resolver_unica(uma_nota, nome)
    assert alvo is None
    assert erro["error_type"] == "invalid_input", erro


@pytest.mark.parametrize("nome", VAZIOS)
def test_read_note_com_nome_vazio_nao_devolve_a_unica_nota(uma_nota, nome):
    r = server.read_note(note_name=nome)
    assert "texto original" not in r
    assert json.loads(r)["error_type"] == "invalid_input"


@pytest.mark.parametrize("nome", ["", ".md", " "])
def test_update_com_nome_vazio_nao_escreve(uma_nota, nome):
    r = json.loads(server.vault_update_note(note_name=nome, append_content="INTRUSO"))
    assert r["error_type"] == "invalid_input", r
    assert (uma_nota.cfg.vault / "Decisions/unica.md").read_text(encoding="utf-8") == "# unica\n\ntexto original.\n"
    assert uma_nota.indexadas == []


def test_nome_de_espacos_nao_lista_as_notas_com_espaco_no_nome(tmp_path, monkeypatch):
    v = _vault(tmp_path, monkeypatch, {"Decisions/a b.md": "# a\n", "Decisions/c.md": "# c\n", "Fixes/d e.md": "# d\n"})
    for nome in ("", " ", ".md"):
        alvo, erro = resolver_unica(v, nome)
        assert alvo is None and erro["error_type"] == "invalid_input"
        assert "candidates" not in erro, erro


def test_nome_de_verdade_continua_resolvendo(uma_nota):
    for nome in ("unica", "unica.md", "Decisions/unica", "Decisions/unica.md", "uni"):
        alvo, erro = resolver_unica(uma_nota, nome)
        assert erro is None and alvo.name == "unica.md", nome
