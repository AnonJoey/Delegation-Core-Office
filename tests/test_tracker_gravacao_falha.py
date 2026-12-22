"""Gravacao do processes.json que falha nao pode voltar como sucesso.

`ProcessTracker._write` pegava qualquer excecao, escrevia no log e seguia. Quem
chamou recebia o processo montado na memoria: `process_create` devolvia um id e
`status: active` de um processo que nunca chegou ao disco, e o `process_update`
confirmava uma nota ou um `done` que a leitura seguinte nao tinha. O agente do
outro lado seguia a vida com um id que nao existe.

A falha e simulada na troca atomica (`substituir`), que e onde o Windows nega
com o arquivo aberto e onde um disco cheio aparece.
"""
from __future__ import annotations

import json

import pytest

import delegation_core.server as server
from delegation_core import tracker as tracker_mod
from delegation_core.tracker import ProcessTracker


def _negada(origem, alvo):
    raise PermissionError(13, "Acesso negado", str(alvo))


@pytest.fixture
def com_um(tmp_path):
    loja = tmp_path / "processes.json"
    t = ProcessTracker(loja)
    p = t.create("ja gravado", steps=["a"])
    return t, loja, p["id"]


def test_create_levanta_quando_a_gravacao_falha(com_um, monkeypatch):
    t, loja, _ = com_um
    antes = loja.read_bytes()
    monkeypatch.setattr(tracker_mod, "substituir", _negada)

    with pytest.raises(PermissionError):
        t.create("nao vai chegar ao disco")

    assert loja.read_bytes() == antes
    assert not loja.with_suffix(".tmp").exists(), "o temporario da tentativa nao fica para tras"


def test_update_claim_e_release_levantam_quando_a_gravacao_falha(com_um, monkeypatch):
    t, loja, pid = com_um
    antes = loja.read_bytes()
    monkeypatch.setattr(tracker_mod, "substituir", _negada)

    for chamada in (lambda: t.update(pid, status="done"),
                    lambda: t.claim(pid, "agente"),
                    lambda: t.release(pid, "agente")):
        with pytest.raises(PermissionError):
            chamada()
    assert loja.read_bytes() == antes
    assert t.get(pid)["status"] == "active" and "owner" not in t.get(pid)


def test_a_ferramenta_nao_devolve_id_de_processo_que_nao_foi_gravado(com_um, monkeypatch):
    t, loja, pid = com_um
    monkeypatch.setattr(server, "_tracker", t)
    monkeypatch.setattr(tracker_mod, "substituir", _negada)

    criado = json.loads(server.process_create("novo"))
    atualizado = json.loads(server.process_update(pid, note="nota", status="done"))
    pego = json.loads(server.process_claim(pid))

    for r in (criado, atualizado, pego):
        assert r.get("error_type") == "unavailable" and "Acesso negado" in r["error"], r
        assert "id" not in r and "process" not in r
    assert [p["name"] for p in t.list_processes(status="all")] == ["ja gravado"]
    assert t.get(pid)["notes"] == []


def test_abrir_o_tracker_sem_conseguir_criar_o_arquivo_nao_derruba(tmp_path, monkeypatch):
    """O arquivo vazio inicial e conveniencia: ausente ja e lista vazia. O daemon sobe mesmo assim."""
    loja = tmp_path / "conf" / "processes.json"
    with monkeypatch.context() as m:
        m.setattr(tracker_mod, "substituir", _negada)
        t = ProcessTracker(loja)
        assert t.list_processes(status="all") == []

    assert t.create("depois que a troca voltou")["id"].startswith("proc_")
