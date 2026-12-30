"""Nota que comeca por BOM (arquivo salvo como "UTF-8 com BOM") nao perde o frontmatter.

29/12/2026: a nota era lida com `encoding="utf-8"`, o BOM ficava como primeiro caractere e
nenhum leitor de frontmatter (todos procuram `---` no comeco) achava o bloco. No indice o
titulo virava o nome do arquivo e `client` nao era gravado, entao o filtro `client` do
search_vault nao alcancava a nota; a camada lexica guardava o frontmatter como corpo; e o
`aliases:` da nota nao contava como alvo de link.

VaultManager de verdade sobre o indice SQLite, com embedder falso.
"""
from __future__ import annotations

import pytest

from delegation_core import busca_hibrida, notes
from delegation_core import vault as vault_mod
from delegation_core.config import Config
from delegation_core.vault import VaultManager
from tests.test_indice_sqlite_vault import _Embedder

BOM = "\ufeff"
NOTA = ('---\r\ntitle: "Nota do Bloco de Notas"\r\nclient: exemplo\r\naliases: [Painel Central]\r\n---\r\n'
        "# Titulo\r\n\r\ncorpo sobre faturamento.\r\n")


@pytest.fixture
def vm(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    (raiz / "Decisions").mkdir(parents=True)
    (raiz / "Decisions" / "com-bom.md").write_bytes((BOM + NOTA).encode("utf-8"))
    (raiz / "Decisions" / "sem-bom.md").write_bytes(NOTA.replace("Bloco de Notas", "Editor").encode("utf-8"))
    cfg = Config(vault_path=str(raiz), vault_folders=["Decisions"], index_backend="sqlite",
                 embed_device="cpu", search_threshold=0.0)
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    v = VaultManager(cfg)
    v.reindex_vault(force=True)
    return v


def _metadados(vm):
    return {m["path"]: m for m in vm.collection.get(include=["metadatas"])["metadatas"]}


def test_o_indice_guarda_o_titulo_e_o_cliente_do_frontmatter(vm):
    m = _metadados(vm)
    assert m["Decisions/sem-bom.md"]["title"] == "Nota do Editor"      # a mesma nota sem BOM, para comparar
    assert m["Decisions/com-bom.md"]["title"] == "Nota do Bloco de Notas"
    assert m["Decisions/com-bom.md"].get("client") == m["Decisions/sem-bom.md"]["client"] == "exemplo"


def test_o_filtro_de_cliente_alcanca_a_nota(vm):
    achadas = {h["path"] for h in vm.search("corpo sobre faturamento", limit=5, client="exemplo")}
    assert achadas == {"Decisions/com-bom.md", "Decisions/sem-bom.md"}


def test_o_texto_indexado_nao_comeca_pelo_bom(vm):
    docs = vm.collection.get(where={"path": "Decisions/com-bom.md"}, include=["documents"])["documents"]
    assert docs and not docs[0].startswith(BOM)


def test_a_camada_lexica_le_o_titulo_e_tira_o_frontmatter(vm):
    titulo, corpo = busca_hibrida.ler_nota(vm.cfg.vault / "Decisions" / "com-bom.md")
    assert titulo == "Nota do Bloco de Notas"
    assert BOM not in corpo and "client: exemplo" not in corpo and "faturamento" in corpo
    busca_hibrida.sincronizar(vm.cfg)
    assert busca_hibrida._indice(vm.cfg).ler("Decisions/com-bom.md")[0] == "Nota do Bloco de Notas"


def test_o_alias_da_nota_com_bom_e_alvo_de_link(vm):
    alvos = notes.alias_link_targets(vm.cfg.vault, ["Decisions"])
    assert "painel central" in alvos
    # sem-bom vem depois na ordem do disco ou antes: o que importa e a nota com BOM tambem declarar
    (vm.cfg.vault / "Decisions" / "sem-bom.md").unlink()
    assert notes.alias_link_targets(vm.cfg.vault, ["Decisions"])["painel central"].name == "com-bom.md"


def test_corrigir_a_nota_tira_o_bom_e_mantem_o_frontmatter(vm):
    from delegation_core import memoria
    r = memoria.corrigir(vm, "Decisions/com-bom.md", "corpo sobre faturamento", "corpo sobre cobranca")
    assert "error" not in r, r
    gravado = (vm.cfg.vault / "Decisions" / "com-bom.md").read_bytes()
    assert gravado.startswith(b"---") and b"Nota do Bloco de Notas" in gravado
