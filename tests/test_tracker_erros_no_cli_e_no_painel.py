"""Os erros novos do tracker chegavam crus ao CLI (traceback) e ao painel (500).

Desde 22/12/2026 o `ProcessTracker` levanta em vez de seguir calado: `IdAmbiguo`
para um pedaco de id que casa com mais de um processo, `ArmazemIlegivel` para o
processes.json que existe e nao da para ler, e o `OSError` da troca que falha.
As ferramentas MCP ja convertiam em erro tipado. O `delegation-core process ...`
mostrava o traceback inteiro, e o painel respondia 500 para tudo, inclusive para
o id ambiguo, que e erro de quem pediu.

Os ids sao escritos a mao no arquivo: sorteados, dois deles dividiriam o comeco
por acaso de vez em quando.
"""
from __future__ import annotations

import argparse
import http.client
import json
import threading

import pytest

from delegation_core import cli, dashboard_api
from delegation_core import tracker as tracker_mod
from delegation_core.servidor_http import ServidorHTTP
from delegation_core.tracker import ProcessTracker
from tests._dashboard_auth import AUTH, TOKEN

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


def _quebrar(loja) -> bytes:
    """Corta o fim do arquivo: JSON que nao fecha."""
    cortado = loja.read_bytes()[:-40]
    loja.write_bytes(cortado)
    return cortado


def _troca_negada(monkeypatch) -> None:
    def negada(origem, destino, *a, **k):
        raise PermissionError(13, "troca negada", str(destino))
    monkeypatch.setattr(tracker_mod, "substituir", negada)


# ── CLI ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def no_cli(tres, monkeypatch):
    t, loja = tres
    monkeypatch.setattr(cli, "_process_tracker", lambda: t)
    return t, loja


def _update(pid, **k):
    return argparse.Namespace(process_id=pid, note=k.get("note", ""), step_done=k.get("step_done"),
                              status=k.get("status", ""))


def _uma_linha_de_erro(capsys, codigo) -> str:
    """O que o comando deixou no stderr: uma linha so, sem traceback, e saida diferente de zero."""
    assert codigo not in (0, None)
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert err.endswith("\n") and err.count("\n") == 1, err
    return err


def test_cli_update_com_id_ambiguo_diz_quais_sao_e_nao_altera(no_cli, capsys):
    _, loja = no_cli
    antes = loja.read_bytes()

    with pytest.raises(SystemExit) as saida:
        cli.cmd_process_update(_update("proc_aaaa", status="cancelled"))

    err = _uma_linha_de_erro(capsys, saida.value.code)
    assert "matches 2 processes" in err and A in err and B in err and C not in err
    assert loja.read_bytes() == antes


def test_cli_get_com_id_ambiguo_diz_quais_sao(no_cli, capsys):
    with pytest.raises(SystemExit) as saida:
        cli.cmd_process_get(argparse.Namespace(process_id="proc_aaaa"))

    err = _uma_linha_de_erro(capsys, saida.value.code)
    assert "matches 2 processes" in err and A in err and B in err


@pytest.mark.parametrize("comando,args", [
    (cli.cmd_process_create, argparse.Namespace(name="novo", description="", steps="um, dois")),
    (cli.cmd_process_update, _update(C, note="uma nota")),
])
def test_cli_com_armazem_quebrado_sai_com_a_mensagem_e_nao_grava(no_cli, capsys, comando, args):
    _, loja = no_cli
    cortado = _quebrar(loja)

    with pytest.raises(SystemExit) as saida:
        comando(args)

    err = _uma_linha_de_erro(capsys, saida.value.code)
    assert "could not be read" in err and "nothing was written" in err
    assert loja.read_bytes() == cortado


def test_cli_create_com_a_troca_negada_nao_diz_que_criou(no_cli, capsys, monkeypatch):
    _troca_negada(monkeypatch)

    with pytest.raises(SystemExit) as saida:
        cli.cmd_process_create(argparse.Namespace(name="novo", description="", steps=""))

    saiu = capsys.readouterr()
    assert saida.value.code not in (0, None)
    assert "troca negada" in saiu.err and "Traceback" not in saiu.err and saiu.err.count("\n") == 1
    assert "proc_" not in saiu.out, "o comando anunciou um processo que nao foi gravado"


def test_cli_sem_erro_continua_como_era(no_cli, capsys):
    t, _ = no_cli
    assert cli.cmd_process_create(argparse.Namespace(name="novo", description="", steps="um")) is None
    assert cli.cmd_process_update(_update(C, note="uma nota")) is None
    assert cli.cmd_process_get(argparse.Namespace(process_id="proc_bbbb")) is None
    saiu = capsys.readouterr()
    assert saiu.err == "" and "novo" in saiu.out and f"{C} updated" in saiu.out
    assert t.get(C)["notes"][-1]["text"] == "uma nota"

    with pytest.raises(SystemExit) as saida:
        cli.cmd_process_get(argparse.Namespace(process_id="proc_nao_existe"))
    assert saida.value.code == 1


# ── painel ───────────────────────────────────────────────────────────────────

@pytest.fixture
def painel(tres, monkeypatch):
    t, loja = tres
    monkeypatch.setattr(dashboard_api, "_tracker", t)
    # O fixture do conftest so instala o token em modulo com "dashboard" no nome.
    monkeypatch.setattr(dashboard_api, "_token", TOKEN)
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv.server_address[1], loja
    srv.shutdown()
    srv.server_close()


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers=AUTH)
    res = conn.getresponse()
    body = json.loads(res.read())
    conn.close()
    return res.status, body


def _post(port, path, payload):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", path, body=json.dumps(payload).encode("utf-8"),
                 headers={**AUTH, "Content-Type": "application/json"})
    res = conn.getresponse()
    body = json.loads(res.read())
    conn.close()
    return res.status, body


def _ids(candidatos) -> list[str]:
    return sorted(c["id"] for c in candidatos)


def test_painel_get_com_id_ambiguo_e_400_com_os_candidatos(painel):
    port, _ = painel
    status, body = _get(port, "/api/processes/get?id=proc_aaaa")

    assert status == 400
    assert body.get("error_type") == "invalid_input" and "matches 2 processes" in body["error"]
    assert _ids(body["candidates"]) == [A, B]


def test_painel_update_com_id_ambiguo_e_400_e_nao_altera(painel):
    port, loja = painel
    antes = loja.read_bytes()
    status, body = _post(port, "/api/processes/update", {"process_id": "proc_aaaa", "status": "cancelled"})

    assert status == 400
    assert body.get("error_type") == "invalid_input" and _ids(body["candidates"]) == [A, B]
    assert loja.read_bytes() == antes


@pytest.mark.parametrize("rota,corpo", [
    ("/api/processes/create", {"name": "novo"}),
    ("/api/processes/update", {"process_id": C, "note": "uma nota"}),
])
def test_painel_com_armazem_quebrado_responde_falha_tipada_e_nao_grava(painel, rota, corpo):
    port, loja = painel
    cortado = _quebrar(loja)
    status, body = _post(port, rota, corpo)

    # Conteudo que nao se le: tentar de novo nao resolve, alguem tem de consertar o arquivo.
    assert status == 500
    assert body.get("error_type") == "failure" and body["retryable"] is False
    assert "could not be read" in body["error"]
    assert loja.read_bytes() == cortado


@pytest.mark.parametrize("rota,corpo", [
    ("/api/processes/create", {"name": "novo"}),
    ("/api/processes/update", {"process_id": C, "note": "uma nota"}),
])
def test_painel_com_a_troca_negada_responde_indisponivel(painel, monkeypatch, rota, corpo):
    port, _ = painel
    _troca_negada(monkeypatch)
    status, body = _post(port, rota, corpo)

    assert status == 503
    assert body.get("error_type") == "unavailable" and body["retryable"] is True
    assert "troca negada" in body["error"] and "id" not in body


def test_painel_sem_erro_continua_como_era(painel):
    port, _ = painel
    status, body = _post(port, "/api/processes/create", {"name": "novo"})
    assert status == 201 and body["name"] == "novo"
    status, body = _post(port, "/api/processes/update", {"process_id": C, "note": "uma nota"})
    assert status == 200 and body["id"] == C
    status, body = _get(port, "/api/processes/get?id=proc_bbbb")
    assert status == 200 and body["id"] == C
    status, body = _get(port, "/api/processes/get?id=proc_nao_existe")
    assert status == 404
