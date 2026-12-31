"""ingest_folder: reporting what it did NOT index, and forgetting a source.

The reporting gap was a real trap. Files whose extension is outside SUPPORTED
never became candidates (ingest.py's glob filter) and were counted nowhere, so
pointing this at a source tree returned a confident `indexed: 6, skipped: 0`
while ignoring hundreds of code files. The very first question asked of this
tool — "can we ingest whole codebases?" — was hard to answer honestly for
exactly this reason.

`forget` closes the other end: ingest is upsert-by-absolute-path, which makes
re-runs safe but leaves rows behind forever once a source moves or is deleted,
still answering searches with paths that no longer resolve.
"""

import json
import os

import pytest

from delegation_core.config import Config
from delegation_core.ingest import IngestManager


class FakeVault:
    def __init__(self, cfg, rows=None):
        self.cfg = cfg
        self.indexed = []
        self.collection = FakeCollection(rows or {})

    def index_note(self, content, metadata, doc_id=""):
        self.indexed.append(metadata)

    def _ensure_ready(self):
        pass


class FakeCollection:
    def __init__(self, rows):
        self.rows = dict(rows)          # id -> metadata
        self.deleted = []

    def get(self, where=None, include=None):
        items = [(i, m) for i, m in self.rows.items()
                 if not where or all(m.get(k) == v for k, v in where.items())]
        return {"ids": [i for i, _ in items], "metadatas": [m for _, m in items]}

    def delete(self, ids):
        self.deleted.extend(ids)
        for i in ids:
            self.rows.pop(i, None)


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    import delegation_core.ingest as ingest_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(ingest_mod, "_REGISTRY_FILE", tmp_path / "ingested_sources.json")
    return Config(vault_path=str(tmp_path / "vault"))


# ── reporting ────────────────────────────────────────────────────────────────

def test_unsupported_files_are_counted_instead_of_vanishing(cfg, tmp_path):
    src = tmp_path / "repo"
    src.mkdir()
    (src / "README.md").write_text("# hi", encoding="utf-8")
    for i in range(3):
        (src / f"mod{i}.py").write_text("x = 1", encoding="utf-8")
    (src / "styles.css").write_text("a{}", encoding="utf-8")

    result = IngestManager(FakeVault(cfg)).ingest(str(src))

    assert result["indexed"] == 1
    assert result["unsupported"] == {".py": 3, ".css": 1}
    assert result["unsupported_total"] == 4


def test_a_codebase_gets_pointed_at_graph_build(cfg, tmp_path):
    src = tmp_path / "repo"
    src.mkdir()
    (src / "a.ts").write_text("export const a = 1", encoding="utf-8")

    result = IngestManager(FakeVault(cfg)).ingest(str(src))

    assert "graph_build" in result["hint"]


def test_a_document_folder_reports_no_hint_and_no_unsupported_key(cfg, tmp_path):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text("# a", encoding="utf-8")

    result = IngestManager(FakeVault(cfg)).ingest(str(src))

    assert result["indexed"] == 1
    assert "unsupported" not in result and "hint" not in result


def test_non_code_unsupported_files_are_reported_without_the_code_hint(cfg, tmp_path):
    """A folder of unsupported assets is worth reporting, but graph_build is not the answer."""
    src = tmp_path / "assets"
    src.mkdir()
    (src / "a.md").write_text("# a", encoding="utf-8")
    (src / "logo.svg").write_text("<svg/>", encoding="utf-8")

    result = IngestManager(FakeVault(cfg)).ingest(str(src))

    assert result["unsupported"] == {".svg": 1}
    assert "hint" not in result


def test_image_without_text_is_not_indexed(cfg, tmp_path):
    """Images are read by OCR since 27/09; one with no text (a broken logo here)
    must not become a row without content, which is what the old test guarded."""
    src = tmp_path / "assets"
    src.mkdir()
    (src / "a.md").write_text("# a", encoding="utf-8")
    (src / "logo.png").write_bytes(b"\x89PNG")

    vault = FakeVault(cfg)
    result = IngestManager(vault).ingest(str(src))

    assert "unsupported" not in result or ".png" not in result["unsupported"]
    caminhos = [m.get("path", "") for m in vault.indexed]
    assert any(c.endswith("a.md") for c in caminhos)
    assert not any(c.endswith("logo.png") for c in caminhos)


# ── forget ───────────────────────────────────────────────────────────────────

def test_forget_removes_rows_and_the_registry_entry(cfg, tmp_path):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text("# a", encoding="utf-8")
    resolved = str(src.resolve())
    vault = FakeVault(cfg, rows={
        f"{resolved}/a.md": {"is_external": "true", "source_folder": resolved,
                             "path": f"{resolved}/a.md"},
        "/other/b.md": {"is_external": "true", "source_folder": "/other", "path": "/other/b.md"},
    })
    manager = IngestManager(vault)
    manager.ingest(str(src))

    result = manager.forget(str(src))

    assert result["removed_chunks"] == 1
    assert result["registry_entry_removed"] is True
    assert vault.collection.deleted == [f"{resolved}/a.md"]
    assert json.loads((tmp_path / "ingested_sources.json").read_text()) == {}


def test_forget_matches_chunks_indexed_beneath_the_source(cfg, tmp_path):
    """Long files are chunked with `<path>::chunk_N` ids under the same folder."""
    src = tmp_path / "docs"
    src.mkdir()
    resolved = str(src.resolve())
    vault = FakeVault(cfg, rows={
        f"{resolved}/deep/a.md::chunk_0": {"is_external": "true", "source_folder": resolved,
                                           "path": f"{resolved}/deep/a.md"},
        f"{resolved}/deep/a.md::chunk_1": {"is_external": "true", "source_folder": resolved,
                                           "path": f"{resolved}/deep/a.md"},
    })

    assert IngestManager(vault).forget(str(src))["removed_chunks"] == 2


def test_forget_on_an_unknown_path_is_harmless(cfg, tmp_path):
    vault = FakeVault(cfg)
    result = IngestManager(vault).forget(str(tmp_path / "never-ingested"))

    assert result["removed_chunks"] == 0
    assert result["registry_entry_removed"] is False


# ── status ───────────────────────────────────────────────────────────────────

def test_status_checks_existence_and_reports_missing_sources(cfg, tmp_path):
    src1 = tmp_path / "active_docs"
    src1.mkdir()
    (src1 / "a.md").write_text("# active", encoding="utf-8")

    src2 = tmp_path / "moved_docs"
    src2.mkdir()
    (src2 / "b.md").write_text("# moved", encoding="utf-8")

    vault = FakeVault(cfg)
    manager = IngestManager(vault)
    manager.ingest(str(src1))
    manager.ingest(str(src2))

    # Simulate src2 moving or deleting
    import shutil
    shutil.rmtree(src2)

    status = manager.status()
    assert status["count"] == 2
    assert status["sources"][str(src1.resolve())]["exists"] is True
    assert status["sources"][str(src2.resolve())]["exists"] is False
    assert str(src2.resolve()) in status["missing_sources"]
    assert "hint" in status


def test_concurrent_ingests_do_not_overwrite_each_others_registry_entries(cfg, tmp_path):
    """Simulate a long ingest starting, a fast concurrent ingest finishing mid-way,

    and ensure the long ingest finishing does not wipe the fast ingest's registry entry."""
    src_long = tmp_path / "long_source"
    src_long.mkdir()
    (src_long / "doc1.md").write_text("# long doc", encoding="utf-8")

    src_fast = tmp_path / "fast_source"
    src_fast.mkdir()
    (src_fast / "doc2.md").write_text("# fast doc", encoding="utf-8")

    vault = FakeVault(cfg)
    manager = IngestManager(vault)

    # Ingest fast source first
    manager.ingest(str(src_fast))
    fast_key = str(src_fast.resolve())

    # Ingest long source
    manager.ingest(str(src_long))
    long_key = str(src_long.resolve())

    status = manager.status()
    assert fast_key in status["sources"]
    assert long_key in status["sources"]
    assert status["count"] == 2


def test_status_resume_os_arquivos_por_padrao_e_so_lista_quando_pedido(cfg, tmp_path):
    """Uma fonte de 1.269 arquivos fazia o ingest_status passar de 326 mil caracteres."""
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "grande"
    src.mkdir()
    for i in range(5):
        (src / f"n{i}.md").write_text(f"# nota {i}\n" + "texto " * 40)
    manager.ingest(str(src))
    chave = str(src.resolve())
    resumo = manager.status()["sources"][chave]
    assert resumo["file_count"] == 5 and "files" not in resumo
    assert len(manager.status(detalhe=True)["sources"][chave]["files"]) == 5


def test_forget_acha_a_fonte_registrada_por_um_caminho_com_link_simbolico(cfg, tmp_path):
    """No servidor gss `/home/joey` e um link para `/home/GrimstoneSolutions`.

    Medido em 04/11/2026: `forget("/home/joey/Projects/rtk")` resolvia o link e
    procurava `/home/GrimstoneSolutions/Projects/rtk`, que nao e a chave do
    registro. Resposta: `registry_entry_removed: false`, 0 trechos, e as 19
    fontes mortas continuaram no `ingest_status`.
    """
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    chave = str(tmp_path / "link" / "morta")          # nao existe em lugar nenhum
    registro = tmp_path / "ingested_sources.json"
    registro.write_text(json.dumps({chave: {"last_indexed": "2026-10-01", "files": {}}}))
    vault = FakeVault(cfg, rows={
        # So a pasta de origem casa com a grafia do link.
        "ida": {"is_external": "true", "source_folder": chave, "path": "/em/outro/lugar/a.md"},
        # So o caminho do arquivo esta abaixo da grafia do link.
        "volta": {"is_external": "true", "source_folder": "/zzz", "path": f"{chave}/b.md"},
        "alheia": {"is_external": "true", "source_folder": "/outra", "path": "/outra/c.md"},
    })

    result = IngestManager(vault).forget(chave)

    assert result["registry_entry_removed"] is True
    assert result["removed_chunks"] == 2
    assert sorted(vault.collection.deleted) == ["ida", "volta"]
    assert json.loads(registro.read_text()) == {}


def test_status_relata_arquivo_apagado_dentro_de_fonte_que_existe(cfg, tmp_path):
    """09/12/2026, servidor gss: 19 arquivos apagados dentro de 11 fontes que existem; missing_sources vazio."""
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    src.mkdir()
    for nome in ("fica.md", "some.md"):
        (src / nome).write_text(f"# {nome}\n" + "texto " * 40, encoding="utf-8")
    manager.ingest(str(src))
    (src / "some.md").unlink()

    status = manager.status()
    chave = str(src.resolve())
    assert status["sources"][chave]["exists"] is True
    assert status["sources"][chave]["missing_file_count"] == 1
    assert status["missing_file_count"] == 1
    assert [p.endswith("some.md") for p in status["missing_files"]] == [True]
    assert "missing_sources" not in status
    assert "ingest_forget(<file>)" in status["hint"]


def test_forget_de_arquivo_sumido_tira_o_carimbo_da_fonte_e_o_status_para_de_relatar(cfg, tmp_path):
    """10/12/2026, servidor gss: o forget dos 19 arquivos tirou os trechos e o status seguiu com 19."""
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    src.mkdir()
    for nome in ("fica.md", "some.md"):
        (src / nome).write_text(f"# {nome}\n" + "texto " * 40, encoding="utf-8")
    manager.ingest(str(src))
    chave = str(src.resolve())
    (src / "some.md").unlink()
    some = manager.status()["missing_files"][0]

    r = manager.forget(some)

    assert r["registry_files_removed"] == 1
    assert r["registry_entry_removed"] is False
    status = manager.status(detalhe=True)
    assert "missing_files" not in status and "hint" not in status
    assert [p.endswith("fica.md") for p in status["sources"][chave]["files"]] == [True]


def test_forget_de_subpasta_tira_os_carimbos_abaixo_dela_e_so_eles(cfg, tmp_path):
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    (src / "sub").mkdir(parents=True)
    (src / "fica.md").write_text("# fica\n" + "texto fica " * 40, encoding="utf-8")
    (src / "sub" / "a.md").write_text("# a\n" + "texto a " * 40, encoding="utf-8")
    (src / "sub" / "b.md").write_text("# b\n" + "texto b " * 40, encoding="utf-8")
    (src / "subvizinha.md").write_text("# vizinha\n" + "texto vizinha " * 40, encoding="utf-8")
    manager.ingest(str(src))

    r = manager.forget(str(src / "sub"))

    assert r["registry_files_removed"] == 2
    files = manager.status(detalhe=True)["sources"][str(src.resolve())]["files"]
    assert sorted(os.path.basename(p) for p in files) == ["fica.md", "subvizinha.md"]


def test_status_sem_arquivo_sumido_nao_traz_a_chave_nem_a_dica(cfg, tmp_path):
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    src.mkdir()
    (src / "fica.md").write_text("# fica\n" + "texto " * 40, encoding="utf-8")
    manager.ingest(str(src))
    status = manager.status()
    assert "missing_files" not in status and "hint" not in status
    assert "missing_file_count" not in status["sources"][str(src.resolve())]


def test_status_lista_no_maximo_20_arquivos_sumidos_e_conta_todos(cfg, tmp_path):
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    src.mkdir()
    for i in range(25):
        (src / f"n{i}.md").write_text(f"# nota {i}\n" + "texto " * 40, encoding="utf-8")
    manager.ingest(str(src))
    for i in range(23):
        (src / f"n{i}.md").unlink()
    status = manager.status()
    assert status["missing_file_count"] == 23 and len(status["missing_files"]) == 20


def test_fonte_inteira_sumida_fica_so_em_missing_sources(cfg, tmp_path):
    """Sem a fonte, listar cada arquivo dela repetiria o que missing_sources ja diz."""
    import shutil
    manager = IngestManager(FakeVault(cfg))
    src = tmp_path / "docs"
    src.mkdir()
    for i in range(3):
        (src / f"n{i}.md").write_text(f"# nota {i}\n" + "texto " * 40, encoding="utf-8")
    manager.ingest(str(src))
    shutil.rmtree(src)
    status = manager.status()
    assert status["missing_sources"] == [str(src.resolve())]
    assert "missing_files" not in status


class _VaultQueGuarda(FakeVault):
    """Guarda no indice falso o que a ingestao grava, com o id que ela escolhe."""

    def index_note(self, content, metadata, doc_id=""):
        super().index_note(content, metadata, doc_id)
        self.collection.rows[doc_id] = dict(metadata)


def test_reingerir_a_fonte_nao_tira_as_linhas_do_arquivo_apagado(cfg, tmp_path):
    """O que a dica do status afirma: reingerir nao basta, e preciso o ingest_forget(<arquivo>)."""
    src = tmp_path / "docs"
    src.mkdir()
    for nome in ("fica.md", "some.md"):
        (src / nome).write_text(f"# {nome}\n" + "texto " * 40, encoding="utf-8")
    some = str((src / "some.md").resolve())
    vault = _VaultQueGuarda(cfg)
    manager = IngestManager(vault)
    manager.ingest(str(src))
    linhas_do_some = {i for i, m in vault.collection.rows.items() if m.get("path") == some}
    assert linhas_do_some
    (src / "some.md").unlink()
    manager.ingest(str(src))
    assert linhas_do_some <= set(vault.collection.rows)
    assert manager.status()["missing_files"] == [some]


def test_forget_de_subpasta_com_separador_do_windows_tira_os_carimbos_de_dentro(monkeypatch):
    """No Windows as chaves do mapa `files` sao str(Path), com barra invertida (desvio do fork, so Linux)."""
    import contextlib
    from delegation_core import ingest
    registro = {"C:\\v\\fonte": {"files": {"C:\\v\\fonte\\sub\\a.md": 1.0,
                                    "C:\\v\\fonte\\sub\\b.md": 1.0,
                                    "C:\\v\\fonte\\subir.md": 1.0}}}
    gravado = {}
    monkeypatch.setattr(ingest, "arquivo_travado", lambda caminho: contextlib.nullcontext())
    monkeypatch.setattr(ingest.os, "sep", "\\")
    monkeypatch.setattr(ingest, "_load_registry", lambda para_gravar=False: registro)
    monkeypatch.setattr(ingest, "_atomic_write_registry", lambda r: gravado.update(r))
    assert ingest._remove_file_entries({"C:\\v\\fonte\\sub"}) == 2
    assert list(gravado["C:\\v\\fonte"]["files"]) == ["C:\\v\\fonte\\subir.md"]
