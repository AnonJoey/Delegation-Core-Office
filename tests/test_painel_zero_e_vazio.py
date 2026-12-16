"""Zero, empty, and null values must render honestly rather than falling back to totals or fake zeroes."""
from __future__ import annotations

from pathlib import Path

from delegation_core.cores.agent_harness.db import get_connection
from delegation_core.cores.agent_harness.skills.registry import SkillsRegistry

JS = (Path(__file__).resolve().parents[1] / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")


def _corpo(nome: str) -> str:
    i = JS.index(f"function {nome}(")
    return JS[i:JS.index("\n}\n", i)]


def test_busca_de_habilidades_sem_termo_lista_o_catalogo(tmp_path):
    banco = str(tmp_path / "skills.db")
    conn = get_connection(banco)
    for i, titulo in enumerate(("Zeta", "alfa", "Beta")):
        conn.execute("INSERT INTO skills (source_repo, rel_path, title, category, content, char_count) "
                     "VALUES (?, ?, ?, ?, ?, ?)", ("repo-teste", f"s{i}.md", titulo, "geral", f"texto {titulo}", 9))
    conn.commit()
    conn.close()
    reg = SkillsRegistry(banco)
    for vazio in ("", "   ", "!!"):
        assert [r["title"] for r in reg.search(vazio, limit=10)] == ["alfa", "Beta", "Zeta"]
    assert len(reg.search("", limit=2)) == 2
    assert [r["title"] for r in reg.search("beta")] == ["Beta"]


def test_stats_de_habilidades_enxerga_escrita_em_wal(tmp_path):
    banco = str(tmp_path / "skills.db")
    conn = get_connection(banco)
    conn.execute("INSERT INTO skills (source_repo, rel_path, title, category, content, char_count) "
                 "VALUES (?, ?, ?, ?, ?, ?)", ("repo-a", "a.md", "A", "cat", "body", 4))
    conn.commit()
    reg = SkillsRegistry(banco)
    assert reg.get_stats()["repo-a"]["count"] == 1
    conn.execute("INSERT INTO skills (source_repo, rel_path, title, category, content, char_count) "
                 "VALUES (?, ?, ?, ?, ?, ?)", ("repo-a", "b.md", "B", "cat", "body2", 5))
    conn.commit()
    try:
        assert reg.get_stats()["repo-a"]["count"] == 2
    finally:
        conn.close()


def test_telemetria_trata_load_nulo_no_windows_como_na():
    """On Windows os.getloadavg() is unavailable and system_load is null; the UI must show 'n/a', never 0.00."""
    corpo = _corpo("refreshTelemetryStudio")
    assert 'load_1m ?? 0' not in corpo and 'load_5m ?? 0' not in corpo
    assert '"n/a"' in corpo
