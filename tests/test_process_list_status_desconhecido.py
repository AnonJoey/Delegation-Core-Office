"""process_list, question_list e local_task_list recusam um status que nao conhecem, e
ignoram maiusculas.

09/12/2026, daemon do gss: process_list(status="Active") respondia count 0, a mesma
resposta de "nao ha processo aberto". O protocolo de inicio de sessao chama
process_list(status="active") para decidir se ha trabalho a retomar. question_list
tinha o mesmo defeito; no daemon nao ha pergunta registrada, entao ali so o teste mostra.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import localqueue, perguntas
from delegation_core.tracker import ProcessTracker


@pytest.fixture
def registro(tmp_path, monkeypatch):
    t = ProcessTracker(tmp_path / "processes.json")
    t.create("aberto")
    pausado = t.create("pausado")
    t.update(pausado["id"], status="paused")
    monkeypatch.setattr(server, "_tracker", t)
    return t


@pytest.mark.parametrize("status", ["Active", "ACTIVE", " active ", ""])
def test_maiuscula_espaco_e_vazio_viram_active(registro, status):
    r = json.loads(server.process_list(status=status))
    assert r["status_filter"] == "active" and [p["name"] for p in r["processes"]] == ["aberto"]


@pytest.mark.parametrize("status", ["open", "ativo", "pending"])
def test_status_desconhecido_e_recusado(registro, status):
    r = json.loads(server.process_list(status=status))
    assert r["error_type"] == "invalid_input" and status in r["error"]


def test_all_e_os_quatro_status_continuam(registro):
    nomes = lambda s: sorted(p["name"] for p in json.loads(server.process_list(status=s))["processes"])  # noqa: E731
    assert nomes("All") == ["aberto", "pausado"]
    assert nomes("paused") == ["pausado"]
    assert nomes("done") == [] and nomes("cancelled") == []


def _cli(*args, home):
    env = dict(os.environ, HOME=str(home), PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    return subprocess.run([sys.executable, "-m", "delegation_core", *args], env=env,
                          capture_output=True, text=True, timeout=120)


def test_cli_recusa_status_desconhecido_e_aceita_maiuscula(tmp_path):
    ruim = _cli("process", "list", "--status", "open", home=tmp_path)
    assert ruim.returncode == 2 and "invalid choice" in ruim.stderr
    bom = _cli("process", "list", "--status", "Active", home=tmp_path)
    assert "invalid choice" not in bom.stderr and bom.returncode != 2


@pytest.fixture
def perguntas_no_vault(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    raiz.mkdir()
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=SimpleNamespace(vault=raiz)))
    perguntas.registrar(raiz, "aberta?", "high")
    investigando = perguntas.registrar(raiz, "investigando?", "low")
    perguntas.atualizar(raiz, investigando["id"], 1, estado="investigating")
    return raiz


@pytest.mark.parametrize("status", ["Open", "OPEN", " open ", ""])
def test_question_list_maiuscula_espaco_e_vazio_viram_open(perguntas_no_vault, status):
    r = json.loads(server.question_list(status=status))
    assert r["status_filter"] == "open" and r["count"] == 2


@pytest.mark.parametrize("status", ["pending", "aberta", "closed"])
def test_question_list_recusa_status_desconhecido(perguntas_no_vault, status):
    r = json.loads(server.question_list(status=status))
    assert r["error_type"] == "invalid_input" and status in r["error"]


def test_question_list_investigating_e_all_continuam(perguntas_no_vault):
    assert [q["question"] for q in json.loads(server.question_list(status="Investigating"))["questions"]] == ["investigando?"]
    assert json.loads(server.question_list(status="all"))["count"] == 2
    assert json.loads(server.question_list(status="answered"))["count"] == 0


@pytest.fixture
def fila(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")
    localqueue.submit("na fila")
    cancelada = localqueue.submit("cancelada")
    localqueue.cancel(cancelada["id"])


@pytest.mark.parametrize("status", ["Queued", " QUEUED ", "queued"])
def test_local_task_list_ignora_maiuscula(fila, status):
    r = json.loads(server.local_task_list(status=status))
    assert [t["prompt"] for t in r["tasks"]] == ["na fila"]


@pytest.mark.parametrize("status", ["pending", "canceled", "finished"])
def test_local_task_list_recusa_status_desconhecido(fila, status):
    r = json.loads(server.local_task_list(status=status))
    assert r["error_type"] == "invalid_input" and status in r["error"]


def test_local_task_list_vazio_lista_tudo(fila):
    assert len(json.loads(server.local_task_list())["tasks"]) == 2
    assert len(json.loads(server.local_task_list(status=" "))["tasks"]) == 2


@pytest.mark.parametrize("limite", [0, -1])
def test_local_task_list_limit_abaixo_de_1_vira_1(fila, limite):
    # Antes, -1 era fatia do Python (todas menos a ultima) e 0 devolvia nada. Com tres
    # tarefas, "todas menos a ultima" (2) nao coincide com 1.
    localqueue.submit("terceira")
    assert len(json.loads(server.local_task_list(limit=limite))["tasks"]) == 1


def test_estados_da_fila_cobrem_o_que_ela_escreve():
    import re
    texto = Path(localqueue.__file__).read_text(encoding="utf-8")
    escritos = set(re.findall(r'"status"\]\s*=\s*"(\w+)"', texto))
    for um, outro in re.findall(r'"(\w+)" if \w+ else "(\w+)"', texto):
        escritos |= {um, outro}
    assert escritos == set(localqueue.STATES)
