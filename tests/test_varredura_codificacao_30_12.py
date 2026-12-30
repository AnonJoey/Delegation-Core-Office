"""Nota que mistura codificacoes nao e gravada de volta (30/12/2026)."""

import pytest

from delegation_core.codificacao import decodificar_para_gravar

ASCII = b"linha comum da nota\n" * 60


@pytest.mark.parametrize("dados", [
    ASCII + "anexação é\n".encode("utf-16-le"),
    ASCII + "anexo\n".encode("utf-16"),
    "ação\n".encode() * 60 + "anexo\n".encode("utf-16-le"),
    ASCII + "anexo\n".encode("utf-16-be"),
])
def test_pedaco_em_utf16_e_recusado(dados):
    with pytest.raises(ValueError, match="mixes them"):
        decodificar_para_gravar(dados)


def test_nul_solto_e_utf16_com_marca_seguem_aceitos():
    assert decodificar_para_gravar(ASCII + b"a\0b\n").endswith("a\0b\n")
    assert decodificar_para_gravar("ação\r\n".encode("utf-16")) == "ação\n"
