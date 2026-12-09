"""vault_list_notes ordena pela data da nota, nao pelo mtime; limit abaixo de 1 vira 1.

09/12/2026, servidor gss: das 20 notas que a ferramenta listava como mais novas, 9 em
Decisions e 8 em Fixes nao estavam entre as 20 mais novas pela data (o sync e a
manutencao mexem no mtime), e em Tools a primeira era de 2026-04-01. limit=-1 devolvia
28 das 29 notas de Tools; agora vale 1, como nas ferramentas que ja limitavam.
"""
from __future__ import annotations

import json
import os
import time

import pytest

import delegation_core.server as server
from delegation_core import facetas
from delegation_core.config import Config
from delegation_core.vault import VaultManager


def _nota(raiz, rel, data_fm="", mtime=0.0):
    p = raiz / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\ntitle: {p.stem}\n" + (f"date: {data_fm}\n" if data_fm else "") + "---\n\ntexto\n", encoding="utf-8")
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


@pytest.fixture
def vault(tmp_path):
    agora = time.time()
    _nota(tmp_path, "Tools/script-velho.md", "2026-04-01", mtime=agora)            # mexido hoje pelo sync
    _nota(tmp_path, "Tools/2026-11-28-fluxo.md", mtime=agora - 86400 * 30)
    _nota(tmp_path, "Tools/2026-10-19-oraculo.md", mtime=agora - 86400 * 10)
    _nota(tmp_path, "Tools/sub/ferramenta.md", "2026-12-01", mtime=agora - 86400 * 60)
    _nota(tmp_path, "Tools/2026-10-19-outra.md", mtime=agora - 86400 * 5)       # mesma data, mtime mais novo
    return VaultManager(Config(vault_path=str(tmp_path), vault_folders=["Tools"]))


def test_ordem_pela_data_da_nota_e_mtime_so_no_empate(vault):
    caminhos = [n["path"] for n in vault.list_notes("Tools", limit=10)]
    assert caminhos == ["Tools/sub/ferramenta.md", "Tools/2026-11-28-fluxo.md", "Tools/2026-10-19-outra.md",
                        "Tools/2026-10-19-oraculo.md", "Tools/script-velho.md"]


def test_limite_corta_depois_de_ordenar(vault):
    assert [n["path"] for n in vault.list_notes("Tools", limit=2)] == ["Tools/sub/ferramenta.md", "Tools/2026-11-28-fluxo.md"]


@pytest.mark.parametrize("limite", [0, -1, -4])
def test_limit_menor_que_1_vira_1(vault, monkeypatch, limite):
    monkeypatch.setattr(server, "_vault", vault)
    r = json.loads(server.vault_list_notes("Tools", limit=limite))
    assert [n["path"] for n in r["notes"]] == ["Tools/sub/ferramenta.md"] and r["truncated"] is True
    achadas = json.loads(server.vault_find_notes("2026", limit=limite))
    assert achadas["count"] == 1


def test_ferramenta_lista_pela_data(vault, monkeypatch):
    monkeypatch.setattr(server, "_vault", vault)
    r = json.loads(server.vault_list_notes("tools", limit=1))
    assert [n["path"] for n in r["notes"]] == ["Tools/sub/ferramenta.md"] and r["truncated"] is True


def test_empate_de_data_sai_pelo_mtime_mais_novo(tmp_path):
    agora = time.time()
    idades = {"c": 1, "a": 2, "e": 3, "b": 4, "d": 5}   # dias; ordem que nenhuma listagem daria por acaso
    for nome, dias in idades.items():
        _nota(tmp_path, f"Fixes/2026-10-19-{nome}.md", mtime=agora - 86400 * dias)
    v = VaultManager(Config(vault_path=str(tmp_path), vault_folders=["Fixes"]))
    assert [n["path"][-4:-3] for n in v.list_notes("Fixes", limit=10)] == ["c", "a", "e", "b", "d"]


def test_data_no_nome_nao_le_o_cabecalho(tmp_path, monkeypatch):
    com = _nota(tmp_path, "Fixes/2026-09-01-x.md", "2026-08-02")
    sem = _nota(tmp_path, "Fixes/sem-data.md", "2026-08-02")
    abertos = []
    original = type(com).open

    def contar(self, *a, **k):
        abertos.append(self.name)
        return original(self, *a, **k)

    monkeypatch.setattr(type(com), "open", contar)
    assert facetas.data_do_arquivo(com) == "2026-09-01"
    assert facetas.data_do_arquivo(sem) == "2026-08-02"
    assert abertos == ["sem-data.md"]
    assert facetas.data_do_arquivo(tmp_path / "nao-existe.md") == ""
