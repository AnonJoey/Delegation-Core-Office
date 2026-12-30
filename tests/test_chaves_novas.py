"""Aviso do `update` sobre chave `*_enabled` que chega ligada sem estar no config (chaves_novas.py)."""
from __future__ import annotations

import json

import pytest

from delegation_core import chaves_novas, config


@pytest.fixture
def casa(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    return tmp_path


def _config(casa, dados):
    (casa / "config.json").write_text(json.dumps(dados), encoding="utf-8")


def test_padrao_le_o_dataclass():
    ligadas = chaves_novas.ligadas_por_padrao()
    assert {"sonho_enabled", "digestao_enabled", "processos_enabled"} <= ligadas
    assert "web_search_enabled" not in ligadas and "passagem_enabled" not in ligadas


def test_primeira_conferencia_lista_as_ligadas_que_o_config_nao_escreve(casa):
    _config(casa, {"vault_path": "/v", "sonho_enabled": False, "fatos_enabled": True})
    passo = chaves_novas.conferir()
    assert passo["first_check"] is True
    assert "digestao_enabled" in passo["new_default_on"]
    assert "sonho_enabled" not in passo["new_default_on"]      # escrita como false
    assert "fatos_enabled" not in passo["new_default_on"]      # escrita como true tambem conta: foi escolha
    assert (casa / chaves_novas.REGISTRO).exists()


def test_segunda_conferencia_sem_mudanca_nao_avisa(casa):
    _config(casa, {"vault_path": "/v"})
    chaves_novas.conferir()
    passo = chaves_novas.conferir()
    assert passo == {"step": "new_default_on", "ok": True, "new_default_on": [], "first_check": False,
                     "new_default_routines": [], "routines_first_check": False}
    assert chaves_novas.linhas_de_aviso(passo) == []


def test_chave_nova_ligada_aparece_so_ela(casa, monkeypatch):
    _config(casa, {"vault_path": "/v"})
    chaves_novas.conferir()
    antes = chaves_novas.ligadas_por_padrao()
    monkeypatch.setattr(chaves_novas, "ligadas_por_padrao", lambda: antes | {"rotina_nova_enabled"})
    passo = chaves_novas.conferir()
    assert passo["new_default_on"] == ["rotina_nova_enabled"] and passo["first_check"] is False
    linhas = chaves_novas.linhas_de_aviso(passo)
    assert "arrived with this update already on" in linhas[0]
    assert "  - rotina_nova_enabled" in linhas
    assert '  "rotina_nova_enabled": false' in linhas


def test_chave_nova_ja_escrita_no_config_nao_avisa(casa, monkeypatch):
    _config(casa, {"vault_path": "/v", "rotina_nova_enabled": False})
    chaves_novas.conferir()
    antes = chaves_novas.ligadas_por_padrao()
    monkeypatch.setattr(chaves_novas, "ligadas_por_padrao", lambda: antes | {"rotina_nova_enabled"})
    assert chaves_novas.conferir()["new_default_on"] == []


def test_registro_ilegivel_vale_primeira_vez(casa):
    _config(casa, {"vault_path": "/v"})
    (casa / chaves_novas.REGISTRO).write_text("{nao e json", encoding="utf-8")
    passo = chaves_novas.conferir()
    assert passo["first_check"] is True and passo["new_default_on"]


def test_update_finish_inclui_o_passo(casa, monkeypatch, capsys):
    from delegation_core import cli, installer
    monkeypatch.setattr(installer, "finish_update", lambda root: [])
    monkeypatch.setattr(cli, "_resgate_no_update", lambda: {"step": "r", "ok": True})
    monkeypatch.setattr(cli, "_reordenador_no_update", lambda: {"step": "o", "ok": True})
    _config(casa, {"vault_path": "/v"})
    import argparse
    cli.cmd_update_finish(argparse.Namespace(root=str(casa)))
    linha = [l for l in capsys.readouterr().out.splitlines() if l.startswith(installer.FINISH_MARKER)][-1]
    passos = json.loads(linha[len(installer.FINISH_MARKER):])
    assert passos[-1]["step"] == "new_default_on" and passos[-1]["new_default_on"]


def test_uma_linha_para_cada_chave(casa, monkeypatch):
    passo = {"new_default_on": ["a_enabled", "b_enabled"], "first_check": False}
    linhas = chaves_novas.linhas_de_aviso(passo)
    assert '  "a_enabled": false' in linhas and '  "b_enabled": false' in linhas


def test_rollback_nao_faz_avisar_de_novo(casa, monkeypatch):
    """Registro e uniao: voltar a uma versao com menos chaves nao apaga as ja vistas."""
    _config(casa, {"vault_path": "/v"})
    antes = chaves_novas.ligadas_por_padrao()
    monkeypatch.setattr(chaves_novas, "ligadas_por_padrao", lambda: antes | {"rotina_nova_enabled"})
    chaves_novas.conferir()                                   # versao nova: viu a chave
    monkeypatch.setattr(chaves_novas, "ligadas_por_padrao", lambda: antes)
    chaves_novas.conferir()                                   # rollback
    monkeypatch.setattr(chaves_novas, "ligadas_por_padrao", lambda: antes | {"rotina_nova_enabled"})
    assert chaves_novas.conferir()["new_default_on"] == []    # de novo para a frente


# ── rotinas da agenda (28/12/2026) ──────────────────────────────────────────

def test_primeira_conferencia_lista_as_rotinas_padrao(casa):
    _config(casa, {"vault_path": "/v"})
    passo = chaves_novas.conferir()
    nomes = [r["nome"] for r in passo["new_default_routines"]]
    assert passo["routines_first_check"] is True
    assert "digestao-continua" in nomes and "alertas" in nomes
    gravado = json.loads((casa / chaves_novas.REGISTRO).read_text(encoding="utf-8"))
    assert "digestao-continua" in gravado["rotinas"]


def test_registro_sem_rotinas_conta_como_primeira_so_para_rotinas(casa):
    """Registro de aviso ja mostrado que so tem as chaves: as chaves seguem comparadas, as rotinas sao listadas."""
    _config(casa, {"vault_path": "/v"})
    (casa / chaves_novas.REGISTRO).write_text(
        json.dumps({"ligadas": sorted(chaves_novas.ligadas_por_padrao()), "mostrado": True}), encoding="utf-8")
    passo = chaves_novas.conferir()
    assert passo["first_check"] is False and passo["new_default_on"] == []
    assert passo["routines_first_check"] is True and passo["new_default_routines"]


def test_rotina_nova_aparece_so_ela(casa, monkeypatch):
    _config(casa, {"vault_path": "/v"})
    chaves_novas.conferir()
    antes = chaves_novas.rotinas_padrao()
    nova = {"nome": "rotina-nova", "cron": "5 * * * *", "acao": "digestao"}
    monkeypatch.setattr(chaves_novas, "rotinas_padrao", lambda: {**antes, "rotina-nova": nova})
    passo = chaves_novas.conferir()
    assert passo["new_default_routines"] == [nova] and passo["routines_first_check"] is False
    linhas = chaves_novas.linhas_de_aviso(passo)
    assert any("arrived with this update and will run" in l for l in linhas)
    assert '  - rotina-nova (cron "5 * * * *", action digestao)' in linhas
    assert any("agenda_tarefas" in l and "lean-profile" in l for l in linhas)


def test_config_com_agenda_tarefas_nao_avisa_rotina(casa, monkeypatch):
    """A lista do config substitui a padrao: a rotina nova nao roda ali, entao nao ha aviso."""
    _config(casa, {"vault_path": "/v", "agenda_tarefas": [{"nome": "alertas", "cron": "*/10 * * * *",
                                                           "acao": "alertas"}]})
    passo = chaves_novas.conferir()
    assert passo["new_default_routines"] == []
    antes = chaves_novas.rotinas_padrao()
    nova = {"nome": "rotina-nova", "cron": "5 * * * *", "acao": "digestao"}
    monkeypatch.setattr(chaves_novas, "rotinas_padrao", lambda: {**antes, "rotina-nova": nova})
    assert chaves_novas.conferir()["new_default_routines"] == []


def test_agenda_tarefas_vazia_tambem_substitui(casa):
    _config(casa, {"vault_path": "/v", "agenda_tarefas": []})
    assert chaves_novas.conferir()["new_default_routines"] == []


def test_rotinas_padrao_sao_as_da_agenda():
    from delegation_core.vigia import TAREFAS_PADRAO
    assert list(chaves_novas.rotinas_padrao()) == [t["nome"] for t in TAREFAS_PADRAO]


def test_aviso_de_chave_e_de_rotina_juntos(casa):
    passo = {"new_default_on": ["a_enabled"], "first_check": False,
             "new_default_routines": [{"nome": "r", "cron": "1 * * * *", "acao": "x"}],
             "routines_first_check": False}
    linhas = chaves_novas.linhas_de_aviso(passo)
    cabecas = [l for l in linhas if not l.startswith(" ") and l.endswith(":")]
    assert len(cabecas) == 3  # chaves, "To keep one off", rotinas
    assert '  "a_enabled": false' in linhas and '  - r (cron "1 * * * *", action x)' in linhas


# ── o registro so passa a "ja visto" quando o aviso vai ser mostrado (29/12/2026) ──

def _filho(casa, monkeypatch, capsys, pai_mostra: bool) -> dict:
    """O passo que o `update-finish` devolve, com ou sem o sinal do pai de que mostra o aviso."""
    import argparse

    from delegation_core import cli, installer
    monkeypatch.setattr(installer, "finish_update", lambda root: [])
    monkeypatch.setattr(cli, "_resgate_no_update", lambda: {"step": "r", "ok": True})
    monkeypatch.setattr(cli, "_reordenador_no_update", lambda: {"step": "o", "ok": True})
    if pai_mostra:
        monkeypatch.setenv(installer.PAI_MOSTRA_O_AVISO, "1")
    else:
        monkeypatch.delenv(installer.PAI_MOSTRA_O_AVISO, raising=False)
    cli.cmd_update_finish(argparse.Namespace(root=str(casa)))
    linha = [l for l in capsys.readouterr().out.splitlines() if l.startswith(installer.FINISH_MARKER)][-1]
    return json.loads(linha[len(installer.FINISH_MARKER):])[-1]


def test_pai_que_nao_mostra_o_aviso_nao_o_consome(casa, monkeypatch, capsys):
    """Pai de versao que nao imprime o aviso: o filho devolve a lista e nao grava; o update seguinte mostra."""
    _config(casa, {"vault_path": "/v"})
    primeiro = _filho(casa, monkeypatch, capsys, pai_mostra=False)
    assert primeiro["new_default_on"] and primeiro["new_default_routines"]
    assert not (casa / chaves_novas.REGISTRO).exists()

    segundo = _filho(casa, monkeypatch, capsys, pai_mostra=True)
    assert segundo["first_check"] is True and segundo["routines_first_check"] is True
    assert segundo["new_default_on"] == primeiro["new_default_on"]
    assert segundo["new_default_routines"] == primeiro["new_default_routines"]
    assert json.loads((casa / chaves_novas.REGISTRO).read_text(encoding="utf-8"))["mostrado"] is True

    terceiro = _filho(casa, monkeypatch, capsys, pai_mostra=True)
    assert terceiro["new_default_on"] == [] and terceiro["new_default_routines"] == []


def test_registro_gravado_sem_ter_mostrado_conta_como_primeira_conferencia(casa, monkeypatch, capsys):
    """Instalacao em que uma versao anterior gravou o registro sem o aviso ter aparecido (sem `mostrado`)."""
    _config(casa, {"vault_path": "/v"})
    (casa / chaves_novas.REGISTRO).write_text(
        json.dumps({"ligadas": sorted(chaves_novas.ligadas_por_padrao()),
                    "rotinas": sorted(chaves_novas.rotinas_padrao())}), encoding="utf-8")
    passo = _filho(casa, monkeypatch, capsys, pai_mostra=True)
    assert passo["first_check"] is True and "digestao_enabled" in passo["new_default_on"]
    assert passo["routines_first_check"] is True
    assert "digestao-continua" in [r["nome"] for r in passo["new_default_routines"]]
    assert json.loads((casa / chaves_novas.REGISTRO).read_text(encoding="utf-8"))["mostrado"] is True
    depois = _filho(casa, monkeypatch, capsys, pai_mostra=True)
    assert depois["new_default_on"] == [] and depois["new_default_routines"] == []


def test_o_update_diz_ao_filho_que_mostra_o_aviso(monkeypatch, tmp_path):
    """O sinal vai no ambiente do `update-finish`: um filho mais antigo ignora, em vez de recusar o argumento."""
    from delegation_core import installer
    visto = {}

    class _Processo:
        returncode = 0
        stdout = installer.FINISH_MARKER + "[]\n"
        stderr = ""

    def _run(cmd, **kw):
        visto["cmd"], visto["env"] = cmd, kw.get("env") or {}
        return _Processo()

    monkeypatch.setattr(installer.subprocess, "run", _run)
    installer._finish_in_new_code(tmp_path)
    assert visto["env"].get(installer.PAI_MOSTRA_O_AVISO) == "1"
    assert visto["cmd"][3:] == ["update-finish", "--root", str(tmp_path)]


def test_cmd_update_imprime_o_aviso_que_o_filho_devolve(casa, monkeypatch, capsys):
    """O sinal acima so e verdade enquanto o `update` imprimir o passo `new_default_on`."""
    import argparse

    from delegation_core import cli, installer
    passo = {"step": "new_default_on", "ok": True, "new_default_on": ["a_enabled"], "first_check": False,
             "new_default_routines": [{"nome": "r", "cron": "1 * * * *", "acao": "x"}], "routines_first_check": False}
    monkeypatch.setattr(installer, "update", lambda **k: {"status": "ok", "version_before": "0", "steps": [passo]})
    cli.cmd_update(argparse.Namespace(check=False, no_restart=False, channel="branch", rollback=False))
    saida = capsys.readouterr().out
    assert '"a_enabled": false' in saida and '- r (cron "1 * * * *", action x)' in saida


@pytest.mark.parametrize("campo, intruso", [("ligadas", 7), ("rotinas", {"nome": "x"}), ("rotinas", None)])
def test_registro_com_item_que_nao_e_texto_nao_quebra_o_passo(casa, campo, intruso):
    """Registro editado a mao ou corrompido: o item estranho e ignorado, e o registro sai so com texto."""
    _config(casa, {"vault_path": "/v"})
    registro = {"ligadas": sorted(chaves_novas.ligadas_por_padrao()),
                "rotinas": sorted(chaves_novas.rotinas_padrao()), "mostrado": True}
    registro[campo] = registro[campo] + [intruso]
    (casa / chaves_novas.REGISTRO).write_text(json.dumps(registro), encoding="utf-8")
    passo = chaves_novas.conferir()
    assert passo["ok"] is True and passo["new_default_on"] == [] and passo["new_default_routines"] == []
    gravado = json.loads((casa / chaves_novas.REGISTRO).read_text(encoding="utf-8"))
    assert all(isinstance(x, str) for x in gravado["ligadas"] + gravado["rotinas"])


def test_agenda_desligada_nao_diz_que_a_rotina_vai_rodar(casa, monkeypatch):
    """Com `agenda_enabled: false` nenhuma rotina roda: o aviso lista as novas sem dizer que rodam."""
    _config(casa, {"vault_path": "/v", "agenda_enabled": False})
    primeira = chaves_novas.linhas_de_aviso(chaves_novas.conferir())
    cabeca = next(l for l in primeira if "scheduled routine(s)" in l)
    assert "run by default" not in cabeca and "agenda_enabled is false" in cabeca and cabeca.endswith(":")

    antes = chaves_novas.rotinas_padrao()
    nova = {"nome": "rotina-nova", "cron": "5 * * * *", "acao": "digestao"}
    monkeypatch.setattr(chaves_novas, "rotinas_padrao", lambda: {**antes, "rotina-nova": nova})
    linhas = chaves_novas.linhas_de_aviso(chaves_novas.conferir())
    cabeca = next(l for l in linhas if "scheduled routine(s)" in l)
    assert "will run" not in cabeca and "agenda_enabled is false" in cabeca and cabeca.endswith(":")
    assert '  - rotina-nova (cron "5 * * * *", action digestao)' in linhas


def test_agenda_ligada_segue_dizendo_que_a_rotina_vai_rodar(casa, monkeypatch):
    _config(casa, {"vault_path": "/v", "agenda_enabled": True})
    chaves_novas.conferir()
    antes = chaves_novas.rotinas_padrao()
    nova = {"nome": "rotina-nova", "cron": "5 * * * *", "acao": "digestao"}
    monkeypatch.setattr(chaves_novas, "rotinas_padrao", lambda: {**antes, "rotina-nova": nova})
    linhas = chaves_novas.linhas_de_aviso(chaves_novas.conferir())
    assert any("arrived with this update and will run" in l for l in linhas)


def test_o_aviso_cobre_o_reordenador_da_busca(casa):
    """`busca_reordenar` nao termina em `_enabled` e passou a valer no Mac num update, sem aviso (29/12/2026)."""
    _config(casa, {"vault_path": "/v"})
    passo = chaves_novas.conferir()
    assert "busca_reordenar" in passo["new_default_on"]
    assert '  "busca_reordenar": false' in chaves_novas.linhas_de_aviso(passo)
    (casa / chaves_novas.REGISTRO).unlink()
    _config(casa, {"vault_path": "/v", "busca_reordenar": False})
    assert "busca_reordenar" not in chaves_novas.conferir()["new_default_on"]


def test_toda_outra_chave_existe_e_nasce_ligada():
    assert set(chaves_novas.OUTRAS_CHAVES) <= chaves_novas.ligadas_por_padrao()
