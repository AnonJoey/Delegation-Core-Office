"""O bloco de config de docs/lean-profile.md so usa chaves que o codigo le, e a agenda dele e valida."""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from delegation_core.agenda.agenda import tarefas_de_config
from delegation_core.config import Config

DOC = Path(__file__).resolve().parents[1] / "docs" / "lean-profile.md"


def _bloco() -> dict:
    blocos = re.findall(r"```json\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)
    assert len(blocos) == 1
    return json.loads(blocos[0])


def test_toda_chave_do_perfil_existe_no_config():
    campos = {f.name for f in dataclasses.fields(Config)}
    assert set(_bloco()) <= campos


def test_perfil_desliga_o_que_promete():
    b = _bloco()
    assert b["engine_mode"] == "agent" and b["synthesis_enabled"] is False
    for chave in ("processos_enabled", "sonho_enabled", "digestao_enabled", "fatos_enabled"):
        assert b[chave] is False
    assert b["update_channel"] == "stable"


def test_agenda_do_perfil_e_valida_e_sem_rotina_do_modelo_local():
    tarefas, erros = tarefas_de_config(_bloco()["agenda_tarefas"])
    assert erros == []
    acoes = {t.acao for t in tarefas}
    assert not acoes & {"sonho", "boletim", "digestao", "fatos"}
    assert {"alertas", "reindex", "historico"} <= acoes


def test_agenda_do_perfil_repete_as_tarefas_padrao_que_ficam():
    """Cron e argumentos iguais aos do padrao: o perfil tira tarefas, nao muda as que ficam."""
    from delegation_core.vigia import TAREFAS_PADRAO
    padrao = {t["nome"]: t for t in TAREFAS_PADRAO}
    for t in _bloco()["agenda_tarefas"]:
        assert t["nome"] in padrao
        assert t["cron"] == padrao[t["nome"]]["cron"] and t["acao"] == padrao[t["nome"]]["acao"]
        assert (t.get("argumentos") or {}) == (padrao[t["nome"]].get("argumentos") or {})
