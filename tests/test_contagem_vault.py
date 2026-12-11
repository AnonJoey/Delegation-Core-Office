"""As contagens de arquivo do get_stats vem do ultimo resultado, sem andar pelo disco a cada heartbeat.

Medido no gss em 10/12/2026 (81.540 notas), com uma thread ocupada em Python puro ao
lado: o rglob das pastas foi de 0,18 s para 26,2 s, e a contagem do vault inteiro de
1,29 s para 80,3 s. Um heartbeat durante o passe de saude esperou 16,4 s.
"""

from __future__ import annotations

import threading
import time

import pytest

from delegation_core import contagem_vault


@pytest.fixture(autouse=True)
def _limpo():
    contagem_vault.esquecer()
    yield
    contagem_vault.esquecer()


def _vault(tmp_path, n=2):
    v = tmp_path / "v"
    (v / "Fixes" / "sub").mkdir(parents=True)
    (v / "Sessions").mkdir()
    for i in range(n):
        (v / "Fixes" / f"a{i}.md").write_text("x")
    (v / "Fixes" / "sub" / "b.md").write_text("x")
    (v / "Sessions" / "s.md").write_text("x")
    return v


def _espia(monkeypatch):
    chamadas = []
    original = contagem_vault.contar

    def conta(*a, **k):
        chamadas.append(time.monotonic())
        return original(*a, **k)

    monkeypatch.setattr(contagem_vault, "contar", conta)
    return chamadas


def test_sem_resultado_conta_na_hora_com_as_contas_de_sempre(tmp_path):
    v = _vault(tmp_path)
    r = contagem_vault.contagens(v, ["Fixes", "Sessions", "NaoExiste"])
    assert r == {"folder_counts": {"Fixes": 3, "Sessions": 1, "NaoExiste": 0}, "vault_markdown_files": 4,
                 "files_counted_s_ago": 0}


def test_fresco_nao_anda_pelo_disco(tmp_path, monkeypatch):
    v = _vault(tmp_path)
    chamadas = _espia(monkeypatch)
    contagem_vault.contagens(v, ["Fixes"])
    (v / "Fixes" / "nova.md").write_text("x")
    r = contagem_vault.contagens(v, ["Fixes"])
    assert len(chamadas) == 1 and r["folder_counts"]["Fixes"] == 3


def test_vencido_responde_o_guardado_e_reconta_uma_vez_em_fundo(tmp_path, monkeypatch):
    v = _vault(tmp_path)
    contagem_vault.contagens(v, ["Fixes"])
    (v / "Fixes" / "nova.md").write_text("x")
    monkeypatch.setattr(contagem_vault, "VALIDADE_S", 0.0)
    solta = threading.Event()
    chamadas = []
    original = contagem_vault.contar

    def lenta(*a, **k):
        chamadas.append(1)
        assert solta.wait(10)
        return original(*a, **k)

    monkeypatch.setattr(contagem_vault, "contar", lenta)
    inicio = time.monotonic()
    r1 = contagem_vault.contagens(v, ["Fixes"])
    r2 = contagem_vault.contagens(v, ["Fixes"])
    assert time.monotonic() - inicio < 2  # nao esperou a recontagem presa
    assert r1["folder_counts"]["Fixes"] == 3 and r2["folder_counts"]["Fixes"] == 3
    solta.set()
    for _ in range(100):
        if contagem_vault._recontando:
            time.sleep(0.05)
    assert len(chamadas) == 1  # uma recontagem, nao uma por pedido
    monkeypatch.setattr(contagem_vault, "VALIDADE_S", 60.0)
    assert contagem_vault.contagens(v, ["Fixes"])["folder_counts"]["Fixes"] == 4


def test_vaults_diferentes_nao_se_misturam(tmp_path):
    a = _vault(tmp_path / "a", n=1)
    b = _vault(tmp_path / "b", n=5)
    assert contagem_vault.contagens(a, ["Fixes"])["folder_counts"]["Fixes"] == 2
    assert contagem_vault.contagens(b, ["Fixes"])["folder_counts"]["Fixes"] == 6


def test_recontagem_que_falha_nao_trava_a_proxima(tmp_path, monkeypatch):
    v = _vault(tmp_path)
    contagem_vault.contagens(v, ["Fixes"])
    monkeypatch.setattr(contagem_vault, "VALIDADE_S", 0.0)

    def quebra(*a, **k):
        raise OSError("disco fora do ar")

    monkeypatch.setattr(contagem_vault, "contar", quebra)
    assert contagem_vault.contagens(v, ["Fixes"])["folder_counts"]["Fixes"] == 3
    for _ in range(100):
        if contagem_vault._recontando:
            time.sleep(0.05)
    assert not contagem_vault._recontando


def test_get_stats_nao_espera_a_recontagem(tmp_path, monkeypatch):
    """O caso real: o heartbeat chama o get_stats enquanto a contagem esta lenta (outra thread ocupada)."""
    from types import SimpleNamespace

    from delegation_core.vault import VaultManager

    v = _vault(tmp_path)
    vm = VaultManager.__new__(VaultManager)
    vm.cfg = SimpleNamespace(vault=v, vault_folders=["Fixes", "Sessions"], index_dir=tmp_path / "idx",
                             bge_model="m", collection_name="c", usa_sqlite=True)
    vm._initialized = True
    vm.collection = None
    monkeypatch.setattr(VaultManager, "_ensure_ready", lambda self: None)
    monkeypatch.setattr(VaultManager, "_client_counts", lambda self: {})
    primeiro = vm.get_stats()
    assert primeiro["folder_counts"] == {"Fixes": 3, "Sessions": 1} and primeiro["files_counted_s_ago"] == 0
    monkeypatch.setattr(contagem_vault, "VALIDADE_S", 0.0)
    solta = threading.Event()
    monkeypatch.setattr(contagem_vault, "contar", lambda *a, **k: solta.wait(10) and {})
    inicio = time.monotonic()
    r = vm.get_stats()
    solta.set()
    assert time.monotonic() - inicio < 2
    assert r["folder_counts"] == {"Fixes": 3, "Sessions": 1} and r["vault_markdown_files"] == 4
