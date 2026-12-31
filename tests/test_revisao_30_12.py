"""Os casos que a revisao independente de 30/12/2026 achou, cada um visto falhar no codigo anterior."""
from __future__ import annotations

import json
import unicodedata

import pytest

from delegation_core import installer, notes, notewriter, secao_da_nota
from delegation_core.agenda import Agenda, Tarefa
from delegation_core.tracker import ProcessTracker


def _nomes(texto):
    return [t[2] for t in secao_da_nota.titulos(texto)]


def test_codigo_de_uma_linha_com_tres_crases_nao_abre_cerca():
    assert _nomes("# A\n```npm run a```\n```npm run b```\n# C\n") == ["A", "C"]


def test_regua_no_comeco_nao_e_frontmatter():
    assert _nomes("---\n# Titulo\n\nTexto.\n\n---\n# B\n") == ["Titulo", "B"]
    assert _nomes("---\n# comentario\ntitle: x\n---\n# B\n") == ["B"]


def test_pasta_configurada_em_dois_niveis():
    pastas = ["Reference/sub", "Fixes"]
    assert notes.pasta_da_nota("Reference/sub/fundo/a.md", pastas) == "Reference/sub"
    assert notes.pasta_da_nota("Fixes/x/a.md", pastas) == "Fixes"
    assert notes.pasta_da_nota("Outra/x/a.md", pastas) == "Outra"


def test_link_e_nome_de_arquivo_com_o_acento_em_formas_diferentes():
    nfd = unicodedata.normalize("NFD", "2026-12-30-Reunião")
    assert unicodedata.normalize("NFC", "reunião") in notes.link_names_for_stem(nfd)
    assert notewriter._retarget("[[Reunião]]", unicodedata.normalize("NFD", "Reunião"), "Ata") == "[[Ata]]"


def _registro(tmp_path, dados):
    p = tmp_path / "processes.json"
    p.write_text(json.dumps(dados), encoding="utf-8")
    return ProcessTracker(p)


@pytest.mark.parametrize("dados", [["um texto solto", {"id": "proc_a", "name": "a", "status": "active"}],
                                   {"proc_a": {"name": "a"}}])
def test_o_que_nao_e_processo_fica_numa_copia_antes_da_gravacao(tmp_path, dados):
    t = _registro(tmp_path, dados)
    t.create("novo")
    t.create("outro")
    copias = list(tmp_path.glob("processes.json.malformed-*"))
    assert [json.loads(c.read_text()) for c in copias] == [dados]


def test_passos_e_notas_em_texto_nao_somem(tmp_path):
    t = _registro(tmp_path, [{"id": "proc_a", "name": "a", "status": "active", "steps": "passo 1, passo 2",
                              "notes": "lembrar", "blocked_by": None, "evidence": None}])
    p = t.update("proc_a", evidence="log")
    assert [s["description"] for s in p["steps"]] == ["passo 1, passo 2"]
    assert p["notes"][0]["text"] == "lembrar" and p["evidence"][0]["text"] == "log"
    t.watchdog()


@pytest.mark.parametrize("estado", [{"a": "lixo"}, {"a": {"ancora": "0001-01-01T00:00:00+14:00"}},
                                    {"a": {"ancora": "9999-12-31T23:59:59-12:00"}}])
def test_estado_ilegivel_de_uma_tarefa_nao_para_as_outras(tmp_path, estado):
    p = tmp_path / "agenda.json"
    p.write_text(json.dumps(estado), encoding="utf-8")
    Agenda(p, [Tarefa("a", "0 4 * * *", "x"), Tarefa("b", "0 4 * * *", "x")]).devidas()


def test_check_com_o_git_quebrado_diz_que_o_git_falhou(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "source_root", lambda: tmp_path)
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "git_error": "dubious ownership"})
    r = installer.update(check_only=True)
    assert r["status"] == "git_failed" and "dubious" in r["detail"]


def test_link_para_documento_fora_do_vault_traz_o_caminho_inteiro(tmp_path):
    """Com `external_link_dirs`, o alvo fora do vault levantava ValueError e a nota ficava sem resposta."""
    from types import SimpleNamespace

    from delegation_core.vault import VaultManager
    (tmp_path / "vault" / "Fixes").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "Manual.md").write_text("veja [[a]]", encoding="utf-8")
    (tmp_path / "vault" / "Fixes" / "a.md").write_text("[[Manual]]", encoding="utf-8")
    vm = VaultManager.__new__(VaultManager)
    vm.cfg = SimpleNamespace(vault=tmp_path / "vault", vault_folders=["Fixes"],
                             external_link_dirs=[str(tmp_path / "docs")])
    r = vm.note_links("Fixes/a.md")
    assert r["outbound"] == [{"target": "Manual", "path": str(tmp_path / "docs" / "Manual.md"), "broken": False}]


def test_nota_fora_de_utf8_nao_derruba_os_links_das_outras(tmp_path, monkeypatch):
    """Uma nota em Windows-1252 fazia o `vault_note_links` de qualquer nota levantar UnicodeDecodeError."""
    from types import SimpleNamespace

    from delegation_core import server
    from delegation_core.vault import VaultManager
    (tmp_path / "Fixes").mkdir()
    (tmp_path / "Fixes" / "velha.md").write_bytes("---\ntitle: Aviação\n---\nação".encode("cp1252"))
    (tmp_path / "Fixes" / "a.md").write_text("[[velha]]", encoding="utf-8")
    vm = VaultManager.__new__(VaultManager)
    vm.cfg = SimpleNamespace(vault=tmp_path, vault_folders=["Fixes"], external_link_dirs=[])
    assert vm.note_links("Fixes/a.md")["outbound"][0]["path"] == "Fixes/velha.md"
    assert "Could not read" in notewriter.rename_note(vm, "Fixes/velha.md", "nova")["error"]
    monkeypatch.setattr(server, "_vault", vm)
    assert "title: Aviação" in server.read_note("velha")


def test_consulta_por_palavra_com_o_acento_separado(tmp_path):
    from delegation_core.ranqueamento.lexico import IndiceLexico
    idx = IndiceLexico(tmp_path / "l.sqlite3")
    idx.atualizar([("n/a.md", 1.0, lambda: ("Ata", "a reunião de avaliação"))])
    assert [c for c, _ in idx.buscar(unicodedata.normalize("NFD", "reunião"))] == ["n/a.md"]
    idx.fechar()


def test_grafo_do_painel_liga_nota_em_nfd_e_le_cp1252(tmp_path):
    from types import SimpleNamespace

    from delegation_core import dashboard_api
    (tmp_path / "Fixes").mkdir()
    (tmp_path / "Fixes" / (unicodedata.normalize("NFD", "Reunião") + ".md")).write_text("x", encoding="utf-8")
    (tmp_path / "Fixes" / "a.md").write_bytes("ação [[Reunião]]".encode("cp1252"))
    g = dashboard_api._build_vault_graph(SimpleNamespace(vault=tmp_path, vault_folders=["Fixes"]))
    assert g["total_nodes"] == 2 and len(g["edges"]) == 1


def test_texto_que_nao_codifica_nao_zera_a_nota_gerada(tmp_path):
    from delegation_core import graphbridge
    p = tmp_path / "g.md"
    p.write_text("texto de antes", encoding="utf-8")
    with pytest.raises(UnicodeEncodeError):
        graphbridge._gravar_gerada(p, "novo \udc80")
    assert p.read_text(encoding="utf-8") == "texto de antes"
