"""`filters.toml` do usuario com erro (30/12/2026): aviso, nunca queda do comando nem perda dos outros filtros."""

import pytest

from delegation_core import config
from delegation_core.filtros_saida import motor

BOM = '[filters.bom]\nmatch_command = "^meu-comando"\nhead_lines = 2\n'


@pytest.fixture(autouse=True)
def _casa(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)


@pytest.mark.parametrize("ruim", [
    '[filters.ruim]\nmatch_command = "^x"\nreplace = [{ pattern = "a" }]\n',
    '[filters.ruim]\nmatch_command = 3\n',
    '[filters.ruim]\nmatch_command = "^x"\nhead_lines = "5"\n',
    '[filters.ruim]\nmatch_command = "^x"\nstrip_lines_matching = 3\n',
    '[filters.ruim]\nmatch_command = "^x"\nmatch_output = ["a"]\n',
    '[filters.ruim]\nmatch_command = "^x"\ntail_lines = -1\n',
    '[filters.ruim]\nmatch_command = "^x("\n',
    '[filters]\nruim = 3\n[filters.outro]\nmatch_command = "^y"\n',
])
def test_um_filtro_errado_nao_derruba_os_outros(ruim):
    motor.arquivo_do_usuario().write_text(ruim + BOM, encoding="utf-8")
    filtros = motor.carregar()
    assert "bom" in [f.nome for f in filtros] and "ruim" not in [f.nome for f in filtros]
    assert motor.aplicar(motor.achar("meu-comando", filtros), "a\nb\nc").startswith("a\nb\n")


@pytest.mark.parametrize("bruto", [b"filters = 3\n", b"\xff\xfe", b"schema_version = 9\n", b"[filters"])
def test_arquivo_ilegivel_fica_so_com_os_embutidos(bruto):
    motor.arquivo_do_usuario().write_bytes(bruto)
    assert len(motor.carregar()) == len(motor.carregar_embutidos()[0]) > 0


def test_arquivo_com_bom():
    motor.arquivo_do_usuario().write_bytes(b"\xef\xbb\xbf" + BOM.encode())
    assert motor.carregar()[0].nome == "bom"


def test_grupo_que_nao_existe_vira_vazio_como_no_rust():
    motor.arquivo_do_usuario().write_text(
        '[filters.g]\nmatch_command = "^meu"\nreplace = [{ pattern = "(a)b", replacement = "$1$nome${9}x" }]\n')
    assert motor.aplicar(motor.achar("meu"), "ab") == "ax"


def test_regex_que_estoura_o_numero_vira_filtro_errado():
    from delegation_core.filtros_saida import motor
    with pytest.raises(motor.ErroDeFiltro, match="invalid regex"):
        motor.compilar("x", {"match_command": "^x", "strip_lines_matching": ["a{99999999999}"]})
