"""Erro de entrada sai como invalid_input, nao como failure.

09/12/2026, daemon do gss: vault_facts(as_of="2026-13-45") respondeu error_type "failure".
O catalogo (catalogo_erros.py) poe failure entre os piores erros, "ninguem sabe o que
houve"; uma data mal escrita e a pasta que sai do vault sao do chamador, e o agente que le
invalid_input sabe que tem de mudar o pedido, nao tentar de novo.
"""
from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import catalogo_erros
from delegation_core.config import Config

#: Texto que descreve o que o chamador mandou errado.
_DE_ENTRADA = re.compile(r"\bmust be\b|^Invalid\b|\bgot \{", re.I)


def test_nenhuma_falha_do_catalogo_tem_texto_de_erro_de_entrada():
    suspeitas = [(l["function"], l["message"]) for l in catalogo_erros.linhas()
                 if l["error_type"] == "failure" and _DE_ENTRADA.search(l["message"])]
    assert suspeitas == []


@pytest.fixture
def vault(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    raiz.mkdir()
    cfg = Config(vault_path=str(raiz))
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=cfg))
    return cfg


@pytest.mark.parametrize("ferramenta", ["relink_folder", "relink_folder_bg"])
def test_pasta_fora_do_vault_e_entrada_invalida(vault, ferramenta):
    r = getattr(server, ferramenta)(folder="../fora-do-vault")
    if asyncio.iscoroutine(r):
        r = asyncio.run(r)
    r = json.loads(r)
    assert r["error_type"] == "invalid_input" and "Invalid folder path" in r["error"]


def test_data_do_as_of_e_entrada_invalida(vault, monkeypatch):
    monkeypatch.setattr(vault, "fatos_enabled", True, raising=False)
    r = server.vault_facts(as_of="2026-13-45")
    if asyncio.iscoroutine(r):
        r = asyncio.run(r)
    r = json.loads(r)
    assert r["error_type"] == "invalid_input" and "2026-13-45" in r["error"]
