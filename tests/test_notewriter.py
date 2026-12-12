"""notewriter.py — the one path a note takes into the vault.

Extracted when the dashboard gained editing. The alternative was letting the
dashboard write and index on its own, which would have created a second write
path free to drift from the MCP tools' — the failure this codebase has spent a
day removing (two wikilink parsers, two definitions of "generated", a labeler
nothing called). server.py's write_note now delegates here, so these tests cover
both surfaces at once.
"""

import pytest

from delegation_core import notewriter
from delegation_core.config import Config


class FakeVault:
    """VaultManager stand-in: records indexing, no BGE/ChromaDB."""

    def __init__(self, cfg, hits=None):
        self.cfg = cfg
        self.indexed = []
        self._hits = hits or []

    def index_note(self, content, meta):
        self.indexed.append((content, meta))


    def stamp_indexed(self, rel_paths):
        # Acompanha a interface real: o VaultManager carimba o indice
        # incremental depois de indexar com sucesso. Um duble sem este metodo
        # deixaria verde um caminho que producao executa.
        self.carimbadas = getattr(self, "carimbadas", []) + list(rel_paths)
        return len(rel_paths)
    def search(self, text, limit=5):
        return self._hits


@pytest.fixture
def vault(tmp_path):
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Reference", "Decisions"])
    (tmp_path / "Reference").mkdir(parents=True)
    return FakeVault(cfg)


def test_create_note_writes_and_indexes(vault):
    result = notewriter.create_note(vault, "Reference", "My Note", "## Body\ntext")
    assert result["status"] == "ok"
    disk = (vault.cfg.vault / result["path"]).read_text(encoding="utf-8")
    assert 'title: "My Note"' in disk
    assert "## Body" in disk
    assert vault.indexed[0][1]["path"] == result["path"]


def test_create_note_emits_exactly_one_frontmatter_block(vault):
    """A caller passing its own frontmatter used to get a second block stacked
    under the generated one, silently turning its keys into body text."""
    result = notewriter.create_note(
        vault, "Reference", "Titled", '---\nsubtitle: "mine"\n---\n\n## Body\n')
    disk = (vault.cfg.vault / result["path"]).read_text(encoding="utf-8")
    assert disk.count("\n---\n") == 1
    assert 'subtitle: "mine"' in disk
    assert 'title: "Titled"' in disk


def test_create_note_rejects_an_unconfigured_folder(vault):
    assert "error" in notewriter.create_note(vault, "Nope", "t", "c")


def test_create_note_requires_a_title(vault):
    assert "error" in notewriter.create_note(vault, "Reference", "   ", "c")


def test_create_note_does_not_overwrite_a_same_day_same_title_note(vault):
    """That collision used to destroy the first note's file and its index row."""
    a = notewriter.create_note(vault, "Reference", "Same", "first")
    b = notewriter.create_note(vault, "Reference", "Same", "second")
    assert a["path"] != b["path"]
    assert "first" in (vault.cfg.vault / a["path"]).read_text(encoding="utf-8")
    assert "second" in (vault.cfg.vault / b["path"]).read_text(encoding="utf-8")


class _Hoje:
    """`datetime` com o dia fixo: o teste nao depende de rodar antes da meia-noite."""

    @staticmethod
    def now():
        from datetime import datetime
        return datetime(2026, 12, 10, 5, 40)  # noqa: DTZ001 (o notewriter usa a hora local, sem fuso)


@pytest.mark.parametrize("titulo", [
    "2026-12-10-Conferencia antes do deploy",
    "2026-12-10 Conferencia antes do deploy",
    "2026-12-10_Conferencia antes do deploy",
    "2026-12-10 \u2014 Conferencia antes do deploy",
    "  2026-12-10: Conferencia antes do deploy",
])
def test_create_note_nao_dobra_a_data_de_hoje(vault, monkeypatch, titulo):
    """No gss, em 10/12/2026, 24 notas de `write_note` tinham a data dobrada no nome."""
    monkeypatch.setattr(notewriter, "datetime", _Hoje)
    r = notewriter.create_note(vault, "Reference", titulo, "## Corpo\n")
    assert r["name"] == "2026-12-10-Conferencia antes do deploy.md"
    disco = (vault.cfg.vault / r["path"]).read_text(encoding="utf-8")
    assert 'title: "Conferencia antes do deploy"' in disco
    assert vault.indexed[0][1]["title"] == "Conferencia antes do deploy"


@pytest.mark.parametrize("titulo, nome", [
    ("2026-12-08 Reuniao com o cliente", "2026-12-10-2026-12-08 Reuniao com o cliente.md"),
    ("2026-12-10", "2026-12-10-2026-12-10.md"),
    ("2026-12-10 - ", "2026-12-10-2026-12-10 -.md"),
    ("2026-12-101 itens", "2026-12-10-2026-12-101 itens.md"),
    ("Notas de 2026-12-10", "2026-12-10-Notas de 2026-12-10.md"),
])
def test_create_note_guarda_data_que_nao_e_prefixo_de_hoje(vault, monkeypatch, titulo, nome):
    """A data de outro dia e a do assunto; titulo que e so a data nao fica vazio."""
    monkeypatch.setattr(notewriter, "datetime", _Hoje)
    assert notewriter.create_note(vault, "Reference", titulo, "x")["name"] == nome


def test_create_note_titulo_longo_com_a_data_tem_o_apelido_sem_ela_dobrada(vault, monkeypatch):
    monkeypatch.setattr(notewriter, "datetime", _Hoje)
    titulo = "2026-12-10-" + "Uma conferencia com um titulo comprido demais para caber no nome"
    r = notewriter.create_note(vault, "Reference", titulo, "x")
    disco = (vault.cfg.vault / r["path"]).read_text(encoding="utf-8")
    assert "2026-12-10-2026-12-10" not in disco and "2026-12-10-2026-12-10" not in r["name"]
    assert '"2026-12-10-Uma conferencia com um titulo comprido demais para caber no nome"' in disco


def test_save_note_overwrites_verbatim_and_reindexes(vault):
    created = notewriter.create_note(vault, "Reference", "Edit Me", "original")
    vault.indexed.clear()

    body = '---\ntitle: "Edit Me"\n---\n\nedited by hand\n'
    result = notewriter.save_note(vault, created["path"], body)

    assert result["status"] == "ok"
    assert (vault.cfg.vault / created["path"]).read_text(encoding="utf-8") == body
    assert vault.indexed[0][1]["path"] == created["path"]


def test_save_note_does_not_append_a_related_block(vault):
    """create injects wikilinks; save must not, or every save would edit the
    user's text behind them."""
    created = notewriter.create_note(vault, "Reference", "Stable", "body")
    body = "just this\n"
    notewriter.save_note(vault, created["path"], body)
    assert (vault.cfg.vault / created["path"]).read_text(encoding="utf-8") == body


def test_save_note_refuses_a_path_outside_the_vault(vault):
    assert "error" in notewriter.save_note(vault, "../../etc/passwd", "x")


def test_save_note_refuses_a_missing_note(vault):
    assert "error" in notewriter.save_note(vault, "Reference/ghost.md", "x")


def test_save_note_refuses_a_non_markdown_file(vault):
    other = vault.cfg.vault / "Reference" / "data.txt"
    other.write_text("x", encoding="utf-8")
    assert "error" in notewriter.save_note(vault, "Reference/data.txt", "y")


def test_create_note_resolves_case_insensitive_folder(vault):
    # configured folder is "Reference"
    res1 = notewriter.create_note(vault, "reference", "Lower", "content")
    assert res1["status"] == "ok"
    assert res1["folder"] == "Reference"
    assert res1["path"].startswith("Reference/")

    res2 = notewriter.create_note(vault, "DECISIONS", "Upper", "content")
    assert res2["status"] == "ok"
    assert res2["folder"] == "Decisions"
    assert res2["path"].startswith("Decisions/")


def test_resolve_vault_folder():
    from delegation_core.vault import resolve_vault_folder
    cfg = Config(vault_folders=["Projects", "Decisions", "weekly-reports"])
    assert resolve_vault_folder(cfg, "projects") == "Projects"
    assert resolve_vault_folder(cfg, "PROJECTS") == "Projects"
    assert resolve_vault_folder(cfg, "Decisions/") == "Decisions"
    assert resolve_vault_folder(cfg, "WEEKLY-REPORTS") == "weekly-reports"
    assert resolve_vault_folder(cfg, "nonexistent") is None
    assert resolve_vault_folder(cfg, None) is None
    assert resolve_vault_folder(cfg, "") is None



def test_resolve_vault_folder_aceita_o_nome_da_pasta_padrao_em_portugues():
    """write_note(folder="Decisoes") foi recusado 2 vezes nos transcritos do PC (12/12/2026)."""
    from delegation_core.vault import resolve_vault_folder
    cfg = Config(vault_folders=["Projects", "Decisions", "Fixes", "Reference", "decisoes-antigas"])
    assert resolve_vault_folder(cfg, "Decisoes") == "Decisions"
    assert resolve_vault_folder(cfg, "Decisões/") == "Decisions"
    assert resolve_vault_folder(cfg, "correções") == "Fixes"
    assert resolve_vault_folder(cfg, "Referência") == "Reference"
    assert resolve_vault_folder(cfg, "Sessoes") is None          # a padrao Sessions nao esta configurada aqui
    assert resolve_vault_folder(cfg, "decisoes-antigas") == "decisoes-antigas"


def test_pasta_configurada_com_o_nome_em_portugues_vence():
    from delegation_core.vault import resolve_vault_folder
    cfg = Config(vault_folders=["Decisions", "Decisoes"])
    assert resolve_vault_folder(cfg, "decisoes") == "Decisoes"


def test_create_note_em_pasta_dita_em_portugues_grava_na_padrao(vault):
    r = notewriter.create_note(vault, "Decisões", "decisao de teste", "corpo")
    assert r["status"] == "ok" and r["folder"] == "Decisions" and r["path"].startswith("Decisions/")
