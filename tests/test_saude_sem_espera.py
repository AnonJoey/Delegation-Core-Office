"""heartbeat e escopo padrao nao esperam o passe de saude inteiro.

09/12/2026, servidor (81.549 notas): o passe leva ~21 s, o cache dura 5 min, e o
heartbeat do inicio de sessao quase sempre o encontrava vencido (p50 de 21,7 s
em 7 dias; ~3 s com o cache valido).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import saude_sem_espera
from tests._espera import PRAZO_S


class Cofre:
    """Duble do VaultManager: so o que o resumo usa. O passe forcado espera um sinal."""

    def __init__(self, raiz: Path):
        self.cfg = SimpleNamespace(vault=raiz)
        self.chamadas: list[bool] = []
        self.forcados_terminados = 0
        self.libera = threading.Event()
        self.libera.set()

    def get_health_summary(self, force: bool = False) -> dict:
        self.chamadas.append(force)
        if force:
            self.libera.wait(PRAZO_S)
            self.forcados_terminados += 1
        return {"total_notes": 10, "generated_notes": 1, "fresco": True}


@pytest.fixture
def cache(tmp_path, monkeypatch):
    p = tmp_path / "vault_health.json"
    monkeypatch.setattr(saude_sem_espera, "vault_health_cache", lambda: p)
    return p


@pytest.fixture
def cofre(tmp_path):
    raiz = tmp_path / "vault"
    raiz.mkdir()
    return Cofre(raiz)


def _grava(cache, cofre, idade, **extra):
    cache.write_text(json.dumps({"total_notes": 7, "generated_notes": 6, "computed_at_ts": time.time() - idade,
                                 "vault_path": str(cofre.cfg.vault), **extra}), encoding="utf-8")


def _espera_thread():
    for _ in range(1500):  # ate 30 s: so se esgota se o passe de fundo travar
        if not saude_sem_espera._refazendo.locked():
            return
        time.sleep(0.02)
    raise AssertionError("a thread de fundo nao terminou")


def test_cache_vencido_responde_na_hora_e_refaz_em_fundo(cache, cofre):
    _grava(cache, cofre, idade=900)
    cofre.libera.clear()
    r = saude_sem_espera.resumo(cofre)
    assert cofre.forcados_terminados == 0  # respondeu com o passe ainda preso
    assert r["total_notes"] == 7 and r["refreshing"] is True and r["stale_seconds"] >= 900
    assert "computed_at_ts" not in r and "vault_path" not in r
    cofre.libera.set()
    _espera_thread()
    assert cofre.chamadas == [True]


def test_uma_refacao_por_vez(cache, cofre):
    _grava(cache, cofre, idade=900)
    cofre.libera.clear()
    saude_sem_espera.resumo(cofre)
    saude_sem_espera.resumo(cofre)
    cofre.libera.set()
    _espera_thread()
    assert cofre.chamadas == [True]


@pytest.mark.parametrize("caso", ["valido", "sem_cache", "outro_vault", "lixo"])
def test_os_outros_casos_seguem_o_caminho_de_sempre(cache, cofre, caso):
    if caso == "valido":
        _grava(cache, cofre, idade=10)
    elif caso == "outro_vault":
        _grava(cache, cofre, idade=900, vault_path="/outro")
    elif caso == "lixo":
        cache.write_text("nao e json", encoding="utf-8")
    r = saude_sem_espera.resumo(cofre)
    assert r.get("fresco") is True and cofre.chamadas == [False]


def test_vault_fora_do_ar_nao_responde_com_numero_velho(cache, cofre):
    _grava(cache, cofre, idade=900)
    cofre.cfg.vault.rmdir()
    assert saude_sem_espera.resumo(cofre).get("fresco") is True
    assert cofre.chamadas == [False]


def test_force_recalcula_na_hora(cache, cofre):
    _grava(cache, cofre, idade=900)
    assert saude_sem_espera.resumo(cofre, force=True).get("fresco") is True
    assert cofre.chamadas == [True]


def test_escopo_padrao_nao_espera(cache, cofre, monkeypatch):
    # 6 de 7 gerados no cache vencido: o escopo sai do numero guardado, sem o passe.
    _grava(cache, cofre, idade=900)
    cofre.libera.clear()
    cofre.cfg.default_search_scope = ""
    monkeypatch.setattr(server, "_vault", cofre)
    assert server._default_scope() == "notes+external"
    assert cofre.forcados_terminados == 0  # o escopo saiu sem esperar o passe preso
    cofre.libera.set()
    _espera_thread()


def test_heartbeat_le_a_saude_por_aqui():
    fonte = (Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    inicio = fonte.index("async def heartbeat(")
    corpo = fonte[inicio:fonte.index("\n@mcp.tool", inicio)]
    assert "saude_sem_espera.resumo(_vault, force=force)" in corpo
    assert "_vault.get_health_summary(" not in corpo
