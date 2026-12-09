"""Fato divergente anexado ao search_vault: other_values so com valor diferente do atual."""
from __future__ import annotations

from delegation_core import fatos_vault
from delegation_core.config import Config
from delegation_core.fatos import Fato


def test_other_values_da_busca_so_traz_valor_diferente_do_atual(tmp_path):
    """09/12/2026, servidor gss: 5 dos 18 fatos divergentes repetiam o valor atual em other_values.
    Com quatro notas concordando e a mais velha discordando, values[1:4] nem trazia o valor diferente."""
    cfg = Config(vault_path=str(tmp_path / "v"), fatos_path=str(tmp_path / "fatos.sqlite3"))
    a = fatos_vault.armazem(cfg)
    for i, (dia, valor) in enumerate([("2026-12-02", "8181"), ("2026-11-28", "8181"), ("2026-11-14", "8181"),
                                      ("2026-11-01", "8181"), ("2026-10-01", "8183")]):
        a.substituir(f"Fixes/n{i}.md", dia, f"h{i}", [Fato("llama", "port", valor)])
    [fa] = fatos_vault.para_busca(cfg, "port do llama")
    assert fa["current"] == "8181" and fa["divergent"]
    assert [v["value"] for v in fa["other_values"]] == ["8183"]
    assert fa["other_values"][0]["note"] == "Fixes/n4.md"
