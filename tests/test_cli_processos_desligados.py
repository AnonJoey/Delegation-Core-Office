"""CLI com `processos_enabled=false`: criar e atualizar processo recusam; listar e ler continuam."""
from __future__ import annotations

import argparse

import pytest

from delegation_core import cli
from delegation_core.config import Config


@pytest.fixture
def cfg_desligado(monkeypatch):
    monkeypatch.setattr(Config, "load", classmethod(lambda cls, *a, **k: Config(processos_enabled=False)))


def test_criar_recusa_sem_tocar_no_registro(cfg_desligado, monkeypatch, capsys):
    chamado = []
    monkeypatch.setattr(cli, "_process_tracker", lambda: chamado.append(1))
    with pytest.raises(SystemExit) as e:
        cli.cmd_process_create(argparse.Namespace(name="x", description="", steps=""))
    assert e.value.code == 1
    assert "processos_enabled=false" in capsys.readouterr().err
    assert chamado == []


def test_atualizar_recusa(cfg_desligado, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_process_tracker", lambda: pytest.fail("nao devia abrir o registro"))
    with pytest.raises(SystemExit) as e:
        cli.cmd_process_update(argparse.Namespace(id="proc_x", note="", step_done=-1, status=""))
    assert e.value.code == 1


def test_ligado_nao_recusa(monkeypatch):
    monkeypatch.setattr(Config, "load", classmethod(lambda cls, *a, **k: Config()))
    assert cli._processos_desligados() is False
