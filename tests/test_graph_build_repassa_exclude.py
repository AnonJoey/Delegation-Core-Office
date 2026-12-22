"""`graph_build` (a sincrona) recebia `exclude`, documentava e nao repassava.

O docstring da ferramenta manda passar `exclude=["tests/", "vendor/"]` em
repositorio grande, e a `graph_build_bg` repassa a `graphbridge.build_graph`. A
sincrona chamava `build_graph` sem o argumento: o grafo saia com `tests/` e
`vendor/` dentro e os artigos deles iam para o vault, com quem chamou achando
que tinha excluido.

Que `build_graph` entrega os padroes ao `detect` ja esta em
test_graphbridge.py (`test_build_graph_forwards_exclude_patterns_to_detect`).
Aqui e o elo que faltava: da ferramenta ate `build_graph`. O construtor e um
boneco que anota o que recebeu; nao precisa do extra `[graph]`.
"""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import jobs


@pytest.fixture
def construtor(monkeypatch, tmp_path):
    """Troca `graphbridge.build_graph` por um boneco e devolve a lista de chamadas."""
    chamadas: list[dict] = []

    async def build_graph(cfg, vault_manager, source_path, name=None, force=False, file_to_vault=True,
                          exclude=None):
        chamadas.append({"source_path": source_path, "name": name, "force": force,
                         "file_to_vault": file_to_vault, "exclude": exclude})
        return {"status": "ok", "name": name or "repo"}

    monkeypatch.setattr(server.graphbridge, "build_graph", build_graph)
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=SimpleNamespace()))
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_DURATIONS_PATH", tmp_path / "job_durations.json")
    return chamadas


def test_a_sincrona_repassa_os_padroes_de_exclusao(construtor):
    r = json.loads(asyncio.run(server.graph_build("/repo", name="repo", exclude=["tests/", "vendor/"])))

    assert r == {"status": "ok", "name": "repo"}
    assert len(construtor) == 1
    assert construtor[0]["exclude"] == ["tests/", "vendor/"]
    assert construtor[0]["source_path"] == "/repo" and construtor[0]["name"] == "repo"


def test_a_sincrona_sem_exclude_continua_sem_excluir_nada(construtor):
    asyncio.run(server.graph_build("/repo", force=True))

    assert construtor == [{"source_path": "/repo", "name": None, "force": True, "file_to_vault": True,
                           "exclude": None}]


def test_as_duas_ferramentas_passam_o_mesmo_ao_construtor(construtor):
    asyncio.run(server.graph_build("/repo", name="repo", force=True, exclude=["tests/"]))
    job = json.loads(server.graph_build_bg("/repo", name="repo", force=True, exclude=["tests/"]))
    for t in threading.enumerate():
        if t.name == f"job-{job['job_id']}":
            t.join(30)
            assert not t.is_alive(), "a thread do job nao terminou"

    assert len(construtor) == 2
    assert construtor[0] == construtor[1]
