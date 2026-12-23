"""Id vazio ou pedaco de id ambiguo caia no primeiro processo, e o primeiro era alterado.

`_find_process` aceita o id abreviado pela frente (`proc_a1b2`). Com um pedaco
que casa com mais de um processo ele escrevia um aviso no log e seguia com o
primeiro; com o id vazio, todo id "comeca com" ele, e o primeiro processo do
arquivo era o escolhido. `update("proc_", status="cancelled")` cancelava um
processo que ninguem nomeou, e o recibo voltava como sucesso.

Agora vazio nao acha nada, e o pedaco ambiguo e erro com os candidatos, do jeito
que `read_note` faz com nome de nota ambiguo (`invalid_input` com `candidates`).
Nada e alterado em nenhum dos dois casos.

Os ids sao escritos a mao no arquivo: sorteados, dois deles dividiriam o comeco
por acaso de vez em quando.
"""
from __future__ import annotations

import json

import pytest

import delegation_core.server as server
from delegation_core.tracker import ProcessTracker, _find_process

A, B, C = "proc_aaaa11", "proc_aaaa22", "proc_bbbb33"


@pytest.fixture
def tres(tmp_path):
    loja = tmp_path / "processes.json"
    t = ProcessTracker(loja)
    for nome in ("primeiro", "segundo", "terceiro"):
        t.create(nome, steps=["passo"])
    dados = json.loads(loja.read_text(encoding="utf-8"))
    for p, pid in zip(dados, (A, B, C)):
        p["id"] = pid
    loja.write_text(json.dumps(dados, indent=2), encoding="utf-8")
    return t, loja


def _ids(candidatos) -> list[str]:
    return sorted(c["id"] for c in candidatos)


def test_id_vazio_nao_acha_nada_e_nao_altera_nada(tres):
    t, loja = tres
    antes = loja.read_bytes()

    assert t.get("") is None
    assert t.update("", status="cancelled", note="nota") is None
    assert t.claim("", "agente")["error"].startswith("Process not found")
    assert t.release("", "agente")["error"].startswith("Process not found")
    assert loja.read_bytes() == antes


@pytest.mark.parametrize("pedaco,esperados", [("proc_", [A, B, C]), ("proc_aaaa", [A, B])])
def test_pedaco_ambiguo_e_erro_com_os_candidatos_e_nada_muda(tres, pedaco, esperados):
    t, loja = tres
    antes = loja.read_bytes()

    for chamada in (lambda: t.update(pedaco, status="cancelled"),
                    lambda: t.get(pedaco),
                    lambda: t.claim(pedaco, "agente"),
                    lambda: t.release(pedaco, "agente")):
        with pytest.raises(ValueError) as e:
            chamada()
        assert _ids(e.value.candidatos) == esperados
        assert pedaco in str(e.value)
    assert loja.read_bytes() == antes
    assert {p["status"] for p in t.list_processes(status="all")} == {"active"}


def test_id_inteiro_e_pedaco_unico_continuam_valendo(tres):
    t, _ = tres
    assert t.get(A)["name"] == "primeiro"
    assert t.get("proc_b")["id"] == C
    assert t.update("proc_bbbb", note="achou pelo pedaco")["id"] == C


def test_referencia_ambigua_em_parent_e_blocked_by_tambem_e_erro(tres):
    t, loja = tres
    antes = loja.read_bytes()

    for chamada in (lambda: t.create("filho", parent="proc_aaaa"),
                    lambda: t.create("espera", blocked_by=["proc_aaaa"]),
                    lambda: t.update(C, note="nota", blocked_by=["proc_aaaa"])):
        with pytest.raises(ValueError) as e:
            chamada()
        assert _ids(e.value.candidatos) == [A, B]
    assert loja.read_bytes() == antes


def test_bloqueio_guardado_que_ficou_ambiguo_segura_o_claim_sem_levantar(tres):
    """Um `blocked_by` que nao achou ninguem fica como veio; se depois casar com dois, conta como aberto."""
    t, loja = tres
    dados = json.loads(loja.read_text(encoding="utf-8"))
    dados[2]["blocked_by"] = ["proc_aaaa"]
    loja.write_text(json.dumps(dados, indent=2), encoding="utf-8")

    r = t.claim(C, "agente")

    assert r["error"] == "blocked" and r["blocked_by"] == ["proc_aaaa"]
    assert t.claim(C, "agente", force=True)["process"]["owner"] == "agente"


def test_as_ferramentas_devolvem_invalid_input_com_candidates(tres, monkeypatch):
    t, loja = tres
    antes = loja.read_bytes()
    monkeypatch.setattr(server, "_tracker", t)

    for texto in (server.process_update("proc_aaaa", status="cancelled"),
                  server.process_update_full("proc_aaaa", note="nota"),
                  server.process_get("proc_aaaa"),
                  server.process_claim("proc_aaaa"),
                  server.process_create("filho", parent="proc_aaaa")):
        r = json.loads(texto)
        assert r.get("error_type") == "invalid_input", r
        assert _ids(r["candidates"]) == [A, B] and {c["name"] for c in r["candidates"]} == {"primeiro", "segundo"}
    assert json.loads(server.process_update("", status="cancelled"))["error_type"] == "not_found"
    assert loja.read_bytes() == antes


def test_find_process_sozinho():
    processos = [{"id": A, "name": "primeiro"}, {"id": B, "name": "segundo"}]
    assert _find_process(processos, "") is None
    assert _find_process(processos, A)["name"] == "primeiro"
    assert _find_process(processos, "proc_aaaa2")["name"] == "segundo"
    assert _find_process(processos, "proc_zzzz") is None
    with pytest.raises(ValueError):
        _find_process(processos, "proc_aaaa")
