"""O texto que vem depois do bloco `## Related` continua na busca, e o link novo entra no bloco.

29/12/2026: `vault_update_note` acrescenta o texto no fim do arquivo, depois do `## Related`
que o `write_note` deixou. A camada lexica tirava de `## Related` ate o proximo `## ` ou o fim
do arquivo, entao o anexo saia junto: a palavra que so o anexo tinha nao era achada e o
reordenador nao a lia. E o link seguinte caia no fim do arquivo, colado ao anexo, fora do bloco.
"""
from __future__ import annotations

import pytest

from delegation_core import busca_hibrida
from delegation_core.config import Config
from delegation_core.linker import add_related_links

ANEXO = "\n\n---\n*Updated 2026-12-29 04:00*\n\nDecisao nova: o codigo do incidente e QZX7741.\n"
NOTA = ("---\ntitle: Bolsao B\n---\n# Bolsao B\n\ncontrato com teto de horas.\n\n"
        "## Related\n- [[bolsao-a|Bolsao A]]\n- [[regua]] _(sim: 0.83)_\n")


@pytest.fixture
def cfg(tmp_path):
    raiz = tmp_path / "vault"
    (raiz / "Decisions").mkdir(parents=True)
    return Config(vault_path=str(raiz), vault_folders=["Decisions"])


def _corpo(cfg, texto):
    p = cfg.vault / "Decisions" / "nota.md"
    p.write_text(texto, encoding="utf-8")
    return busca_hibrida.ler_nota(p)[1]


def test_o_anexo_depois_do_related_fica_no_texto_e_os_links_saem(cfg):
    corpo = _corpo(cfg, NOTA + ANEXO)
    assert "QZX7741" in corpo
    assert "bolsao-a" not in corpo and "regua" not in corpo and "## Related" not in corpo
    assert "teto de horas" in corpo


def test_o_indice_lexico_acha_a_palavra_que_so_o_anexo_tem(cfg):
    _corpo(cfg, NOTA + ANEXO)
    busca_hibrida.sincronizar(cfg)
    achadas = [rel for rel, _ in busca_hibrida._indice(cfg).buscar("QZX7741", 5)]
    assert achadas == ["Decisions/nota.md"]


@pytest.mark.parametrize("depois, fica", [
    ("", ""),                                                    # Related e o ultimo bloco
    ("\n## Fontes\n- ata da reuniao\n", "ata da reuniao"),       # outra secao logo abaixo
    ("paragrafo colado na lista.\n", "paragrafo colado"),        # texto sem linha em branco antes
    ("\n**Decisao**: manter o teto.\n", "manter o teto"),        # negrito nao e item de lista
    ("\n---\n-5 graus na sala.\n", "-5 graus"),                  # regua e numero negativo nao sao item
])
def test_so_o_titulo_e_a_lista_logo_abaixo_saem(cfg, depois, fica):
    corpo = _corpo(cfg, NOTA + depois)
    assert "bolsao-a" not in corpo and "regua" not in corpo and "## Related" not in corpo
    assert fica in corpo


def test_lista_sem_quebra_de_linha_no_fim_tambem_sai(cfg):
    assert "bolsao-a" not in _corpo(cfg, NOTA.rstrip("\n")) and "regua" not in _corpo(cfg, NOTA.rstrip("\n"))


def test_link_novo_entra_no_fim_do_bloco_e_nao_depois_do_anexo():
    novo = add_related_links(NOTA + ANEXO, ["- [[bolsao-c|Bolsao C]]"])
    # a linha nova entra inteira, e o que vinha depois da lista fica byte a byte como estava
    assert novo == NOTA + "- [[bolsao-c|Bolsao C]]\n" + ANEXO


def test_link_novo_nao_entra_depois_do_paragrafo_que_segue_a_lista():
    texto = NOTA + "\nparagrafo escrito a mao.\n\n## Fontes\n- ata\n"
    novo = add_related_links(texto, ["- [[bolsao-c]]"])
    assert novo == NOTA + "- [[bolsao-c]]\n\nparagrafo escrito a mao.\n\n## Fontes\n- ata\n"


@pytest.mark.parametrize("texto, esperado", [
    (NOTA, NOTA + "- [[x]]\n"),                                                   # ultimo bloco
    (NOTA.rstrip("\n"), NOTA + "- [[x]]\n"),                                      # sem quebra no fim
    (NOTA + "\n## Fontes\n- ata\n", NOTA + "- [[x]]\n\n## Fontes\n- ata\n"),      # secao logo abaixo
    ("# so corpo\n", "# so corpo\n\n## Related\n- [[x]]\n"),                      # sem bloco: cria no fim
])
def test_os_casos_que_ja_funcionavam_saem_iguais(texto, esperado):
    assert add_related_links(texto, ["- [[x]]"]) == esperado


def test_depois_do_link_novo_o_anexo_continua_no_texto_da_busca(cfg):
    corpo = _corpo(cfg, add_related_links(NOTA + ANEXO, ["- [[bolsao-c|Bolsao C]]"]))
    assert "QZX7741" in corpo and "bolsao-c" not in corpo and "bolsao-a" not in corpo
