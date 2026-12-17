"""O trecho que o reordenador le de um documento longo, e a alternancia sem reordenador."""

from __future__ import annotations

import unicodedata

import pytest

from delegation_core.ranqueamento import alternar, trecho_para_ler
from delegation_core.ranqueamento.trecho import INICIO, _dobrar

NADA = "xxxx yyyy zzzz. "
CABE = 1000  # o que o reordenador le no Mac


def test_documento_que_cabe_volta_inteiro():
    for cabe in (CABE, 2000):
        x = "a" * cabe
        assert trecho_para_ler("qualquer", x, cabe) == x


def test_traz_o_comeco_e_a_janela_com_mais_termos():
    corpo = "CABECALHO " + NADA * 300 + "falamos de livros. " + NADA * 300 + "livros de estratégia aqui. " + NADA * 300
    r = trecho_para_ler("livros de estratégia", corpo, CABE)
    assert r.startswith("CABECALHO ") and "livros de estratégia aqui" in r
    assert len(r) <= CABE


@pytest.mark.parametrize("consulta, texto", [("estrategia", "ESTRATÉGIA"), ("estratégia", "estrategia")])
def test_acento_e_caixa_nao_contam(consulta, texto):
    corpo = NADA * 300 + texto + " " + NADA * 300
    assert texto in trecho_para_ler(consulta, corpo, CABE)


def test_sem_termo_nenhum_volta_o_comeco_do_mesmo_tamanho():
    corpo = NADA * 300
    assert trecho_para_ler("inexistente", corpo, CABE) == corpo[:CABE]


@pytest.mark.parametrize("antes", range(0, 600, 50))
def test_o_trecho_traz_contexto_dos_dois_lados_do_termo(antes):
    """A janela anda em passos fixos: sem centrar, conforme a posicao do termo ela acabava logo depois dele."""
    corpo = "." * (3000 + antes) + "palavrachave" + ";" * 3000
    r = trecho_para_ler("palavrachave", corpo, CABE)
    i = r.index("palavrachave")
    assert i - INICIO > 250 and len(r) - i - len("palavrachave") > 250


def test_termo_no_fim_do_documento_e_achado():
    assert "palavrachave" in trecho_para_ler("palavrachave", NADA * 300 + "palavrachave", CABE)


@pytest.mark.parametrize("cabe", [200, 500, 1000, 2000])
def test_o_trecho_cabe_no_que_o_reordenador_le(cabe):
    """Maior que isso, o corte do reordenador comeria a janela com o termo."""
    r = trecho_para_ler("palavrachave", NADA * 300 + "palavrachave " + NADA * 300, cabe)
    assert "palavrachave" in r and len(r) <= cabe


def test_acento_separado_da_letra_casa():
    """Texto em NFD, como o que pode vir de um Mac."""
    corpo = unicodedata.normalize("NFD", NADA * 300 + "estratégia " + NADA * 300)
    assert "estratégia" in trecho_para_ler("estratégia", corpo, CABE)


def test_dobrar_guarda_o_comprimento():
    """As posicoes achadas no texto dobrado recortam o original: um caractere que cresce ao virar minuscula
    (o I com ponto do turco) ou que se decompoe deslocaria o recorte."""
    x = "Ação \u0130stanbul \ufb01m Å é 漢字 한글"
    assert len(_dobrar(x)) == len(x) and _dobrar("AÇÃO é") == "acao e"


@pytest.mark.parametrize("a, b, limite, esperado", [
    (["1", "2", "3"], ["x", "1", "y"], 10, ["1", "x", "2", "3", "y"]),
    (["1", "2", "3"], ["x", "y"], 3, ["1", "x", "2"]),
    ([], ["x", "y"], 5, ["x", "y"]),
    (["1"], [], 5, ["1"]),
    ([], [], 5, []),
])
def test_alternar(a, b, limite, esperado):
    assert alternar(a, b, limite) == esperado
