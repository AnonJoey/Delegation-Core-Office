"""process_update devolve um recibo curto; process_update_full devolve o processo inteiro.

09/12/2026: cada process_update devolvia o processo com todas as notas, de 4 a 6 mil
caracteres medidos num install, so para confirmar uma linha. O Jordan pediu o recibo
curto no process_update e o processo inteiro numa ferramenta separada.
"""
from __future__ import annotations

import json

import pytest

import delegation_core.server as server
from delegation_core.tracker import ProcessTracker


@pytest.fixture
def proc(tmp_path, monkeypatch):
    t = ProcessTracker(tmp_path / "processes.json")
    p = t.create("porte", description="d", steps=["a", "b", "c"])
    for i in range(40):
        t.update(p["id"], note=f"nota {i}: " + "x" * 120)
    monkeypatch.setattr(server, "_tracker", t)
    return p


def test_recibo_e_curto_e_diz_o_estado(proc):
    texto = server.process_update(proc["id"], note="mais uma", step_done=1, evidence="commit abc")
    r = json.loads(texto)
    assert len(texto) < 400, len(texto)
    assert r["id"] == proc["id"] and r["status"] == "active"
    assert (r["steps_done"], r["steps_total"], r["notes"], r["evidence"]) == (1, 3, 41, 1)
    assert "warning" not in r and not isinstance(r.get("notes"), list)


def test_inteiro_traz_as_notas(proc):
    texto = server.process_update_full(proc["id"], note="mais uma")
    r = json.loads(texto)
    assert len(r["notes"]) == 41 and r["notes"][-1]["text"] == "mais uma"
    assert len(texto) > 5000


def test_passo_fora_do_intervalo_avisa_em_vez_de_calar(proc):
    r = json.loads(server.process_update(proc["id"], step_done=3))
    assert r["steps_done"] == 0 and "step_done=3 ignored" in r["warning"]


def test_feito_sem_evidencia_aparece_no_recibo(proc):
    r = json.loads(server.process_update(proc["id"], status="done"))
    assert r["status"] == "done" and r["verification"] == "missing_evidence"


@pytest.mark.parametrize("ferramenta", ["process_update", "process_update_full"])
def test_os_dois_erros_saem_tipados(proc, ferramenta):
    f = getattr(server, ferramenta)
    assert json.loads(f(proc["id"], status="feito"))["error_type"] == "invalid_input"
    assert json.loads(f("nao-existe", note="x"))["error_type"] == "not_found"
