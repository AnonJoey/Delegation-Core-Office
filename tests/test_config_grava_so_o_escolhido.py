"""O config.json guarda o que a pessoa escolheu, no tipo certo, e aguenta duas gravacoes ao mesmo tempo.

Revisao de 29/12/2026: todo save() escrevia os 130 campos (o padrao do dia ficava congelado) e apagava a
chave que a versao nao conhecia; "false" como texto ligava o recurso; e o temporario de nome fixo deixava o
arquivo vazio quando dois processos gravavam juntos.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import delegation_core
from delegation_core import cliente_fino, doctor, installer, revisoes_config
from delegation_core import config as config_mod
from delegation_core.config import SEMPRE_GRAVADAS, Config, conferir_tipos
from delegation_core.hooks import llama_session_stop, session_export, session_start_brief

SRC = str(Path(delegation_core.__file__).resolve().parents[1])


def _escreve(dados) -> None:
    config_mod.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    config_mod.CONFIG_FILE.write_text(json.dumps(dados), encoding="utf-8")


def _disco() -> dict:
    return json.loads(config_mod.CONFIG_FILE.read_text(encoding="utf-8"))


def test_o_padrao_do_dia_nao_vai_para_o_arquivo():
    _escreve({"vault_path": "/v"})
    c = Config.load()
    c.split_max_notes = 3
    c.save()
    assert _disco()["split_max_notes"] == 3
    assert "brief_processos_max_dias" not in _disco()
    assert set(_disco()) == SEMPRE_GRAVADAS | {"split_max_notes"}


def test_o_valor_igual_ao_padrao_que_ja_estava_escrito_fica():
    _escreve({"brief_processos_max_dias": 30.0})
    Config.load().save()
    assert _disco()["brief_processos_max_dias"] == 30.0


def test_save_changed_escreve_o_campo_pedido_mesmo_igual_ao_padrao():
    _escreve({"vault_path": "/v"})
    c = Config.load()
    c.save_changed(["split_max_notes"])
    assert _disco()["split_max_notes"] == 10
    c.save()
    assert _disco()["split_max_notes"] == 10


def test_a_chave_que_esta_versao_nao_conhece_continua_no_arquivo():
    _escreve({"chave_do_futuro": {"a": 1}, "split_max_notes": 3})
    Config.load().save()
    assert _disco()["chave_do_futuro"] == {"a": 1}
    c = Config.load()
    c.save_changed(["engine_mode"])
    c.split_max_notes = 5
    c.save()
    assert _disco()["chave_do_futuro"] == {"a": 1}
    revisoes_config.reverter(1)
    assert _disco()["chave_do_futuro"] == {"a": 1}


@pytest.mark.parametrize("escrito, lido", [
    ("false", False), ("False", False), ("off", False), ("0", False), ("true", True), (0, False), (None, False),
    (True, True), ("talvez", True)])
def test_liga_e_desliga_em_texto(escrito, lido):
    _escreve({"processos_enabled": escrito})
    assert Config.load().processos_enabled is lido


@pytest.mark.parametrize("campo, escrito, lido", [
    ("llama_ctx", "8192", 8192), ("llama_ctx", 8192.0, 8192), ("llama_ctx", "abc", 4096), ("llama_ctx", None, 4096),
    ("llama_ctx", "8192.5", 8192), ("mcp_timeout_sec", 30.5, 30), ("loop_watchdog_sec", 0.5, 1), ("ingest_sources", "x", []), ("dashboard_port", 0, 0), ("dashboard_port", False, 0),
    ("vault_folders", None, Config().vault_folders), ("vault_folders", "Notas", ["Notas"]), ("dashboard_port", None, 0), ("loop_watchdog_sec", None, 0),
    ("local_idle_shutdown_sec", None, 0), ("brief_processos_max_dias", None, 0.0),
    ("comando_reinicio_servidor", "systemctl --user restart x", ["systemctl", "--user", "restart", "x"]),
    ("agenda_tarefas", False, []), ("agenda_tarefas", {}, []), ("agenda_tarefas", "", []), ("agenda_tarefas", None, None),
    ("fatos_pastas", None, None), ("fatos_pastas", ["A"], ["A"]), ("client_tokens", [], {}),
    ("search_threshold", 1, 1), ("brief_processos_max_dias", "15", 15.0)])
def test_valor_no_tipo_do_campo(campo, escrito, lido):
    _escreve({campo: escrito, "search_threshold": 0.4} if campo != "search_threshold" else {campo: escrito})
    valor = getattr(Config.load(), campo)
    assert valor == lido and type(valor) is type(lido)


def test_todo_padrao_passa_pela_conferencia_sem_troca():
    from dataclasses import asdict
    padrao = asdict(Config())
    assert conferir_tipos(padrao) == (padrao, [])


def test_a_troca_nao_mostra_o_valor_e_o_doctor_acusa(tmp_path):
    arq = tmp_path / "c.json"
    arq.write_text(json.dumps({"client_tokens": "segredo-123", "llama_ctx": "8192"}), encoding="utf-8")
    r = doctor.check_config_keys(arq)
    assert r["status"] == "warn" and "client_tokens" in r["detail"] and "llama_ctx" in r["detail"]
    assert "segredo" not in json.dumps(r)


GRAVADOR = """
import sys
from delegation_core.config import Config
for i in range(25):
    c = Config.load()
    assert not getattr(c, "_ilegivel", ""), c._ilegivel
    setattr(c, sys.argv[1], i + 1)
    c.save_changed([sys.argv[1]])
"""


def test_dois_processos_gravando_juntos_nao_perdem_nada(tmp_path):
    import os
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PYTHONPATH": SRC}
    ps = [subprocess.Popen([sys.executable, "-c", GRAVADOR, campo], env=env, stderr=subprocess.PIPE)
          for campo in ("split_max_notes", "heal_per_run", "llama_ctx")]
    erros = [p.communicate(timeout=240)[1].decode("utf-8", "replace") for p in ps]
    assert [p.returncode for p in ps] == [0, 0, 0], erros
    pasta = tmp_path / ".delegation_core"
    d = json.loads((pasta / "config.json").read_text(encoding="utf-8"))
    assert (d["split_max_notes"], d["heal_per_run"], d["llama_ctx"]) == (25, 25, 25)
    assert not list(pasta.glob("*.tmp"))


def test_o_temporario_nao_tem_nome_fixo(monkeypatch):
    vistos = []
    real = config_mod.substituir
    monkeypatch.setattr(config_mod, "substituir", lambda a, b: (vistos.append(Path(a).name), real(a, b)))
    Config(engine_mode="agent").save()
    Config(engine_mode="hybrid").save()
    assert len(set(vistos)) == 2


@pytest.mark.parametrize("secao, modo", [
    ("off", "off"), ({"mode": "Off"}, "off"), (False, "off"), ({"enabled": False}, "off"), ({"mode": False}, "off"),
    ({"mode": "manual"}, "manual"), ({}, "automatic"), (None, "automatic"), ({"mode": ["x"]}, "automatic")])
def test_a_captura_desligada_por_escrito_fica_desligada(secao, modo):
    assert session_export.transcript_mode({"session_transcripts": secao}) == modo


@pytest.mark.parametrize("bruto", [b"[]", b"null", b"\xff\xfe\x00", b"{,"])
def test_quem_le_o_arquivo_direto_aguenta_um_config_torto(bruto, monkeypatch, tmp_path):
    arq = tmp_path / "config.json"
    arq.write_bytes(bruto)
    for modulo in (session_export, llama_session_stop, session_start_brief):
        monkeypatch.setattr(modulo, "CONFIG_PATH", arq)
    monkeypatch.setattr(installer, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cliente_fino, "_pasta_config", lambda: str(tmp_path))
    assert session_export._load_config() == llama_session_stop.load_config() == {}
    assert session_start_brief._load_json(arq) == {}
    assert installer.configured_vault_path() == "" and installer.config_is_unreadable() is True
    assert cliente_fino._destino() is None


def test_o_brief_le_false_em_texto_como_desligado():
    assert session_start_brief._processos_abertos({"processos_enabled": "false"}) == []


@pytest.mark.parametrize("escrito", ["off", "Off", False, {"mode": "Off"}, {"enabled": False}])
def test_gravar_outra_coisa_nao_religa_a_captura(escrito):
    _escreve({"vault_path": "/v", "session_transcripts": escrito})
    c = Config.load()
    c.save_changed(["split_max_notes"])
    c.save()
    Config.load().save()
    assert session_export.transcript_mode(_disco()) == "off"


def test_o_valor_recusado_volta_ao_arquivo_ate_alguem_mudar_o_campo():
    """Um tool_policies torto virava {} no disco na primeira gravacao, e {} libera tudo."""
    _escreve({"vault_path": "/v", "tool_policies": ["torto"]})
    c = Config.load()
    c.save_changed(["split_max_notes"])
    c.save()
    assert _disco()["tool_policies"] == ["torto"]
    c.tool_policies = {"*": {"dag_run": "block"}}
    c.save()
    assert _disco()["tool_policies"] == {"*": {"dag_run": "block"}}
    _escreve({"vault_path": "/v", "tool_policies": ["torto"]})
    c = Config.load()
    c.save_changed(["tool_policies"])
    assert _disco()["tool_policies"] == {}


def test_o_save_inteiro_tambem_espera_a_trava(monkeypatch):
    from delegation_core import locking
    travados = []
    real = locking.arquivo_travado
    monkeypatch.setattr(locking, "arquivo_travado", lambda c, *a, **k: (travados.append(Path(c)), real(c, *a, **k))[1])
    Config(vault_path="/v").save()
    assert travados == [config_mod.CONFIG_FILE]


def test_a_cli_nao_desfaz_o_que_mudou_no_arquivo_depois_que_ela_leu(monkeypatch):
    from types import SimpleNamespace

    from delegation_core.governanca import cli as gcli
    _escreve({"vault_path": "/v"})
    velho, outro = Config.load(), Config.load()
    outro.split_max_notes = 3
    outro.save_changed(["split_max_notes"])
    real, entregues = Config.load.__func__, []

    def _load(cls):  # a primeira leitura e a da CLI, feita antes da gravacao do outro processo
        if entregues:
            return real(cls)
        entregues.append(1)
        return velho

    monkeypatch.setattr(Config, "load", classmethod(_load))
    assert gcli.cmd_policy(SimpleNamespace(acao="set", client="*", key="dag_run", action="block")) == 0
    assert (_disco()["split_max_notes"], _disco()["tool_policies"]) == (3, {"*": {"dag_run": "block"}})


def test_reverter_para_uma_revisao_com_politica_torta_nao_libera_as_ferramentas():
    _escreve({"vault_path": "/v", "tool_policies": ["torto"]})
    c = Config.load()
    c.tool_policies = {"*": {"dag_run": "block"}}
    c.save()
    revisoes_config.reverter(1)
    assert _disco()["tool_policies"] == ["torto"]


def test_o_valor_recusado_nao_volta_depois_que_o_campo_foi_mudado():
    _escreve({"vault_path": "/v", "llama_ctx": "abc"})
    c = Config.load()
    c.llama_ctx = 8192
    c.save()
    c.llama_ctx = 4096
    c.save()
    assert _disco().get("llama_ctx", 4096) == 4096
