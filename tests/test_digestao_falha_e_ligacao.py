"""Transcricao fora da fila da digestao nao volta para ela so porque a ligacao de notas lhe pos um link.

O registro das que falham sempre (`falhas.json`) e das que nao tem o que resumir (`vazias.json`) guardava tamanho e
data do arquivo, e um hash que incluia as linhas da ligacao. Ligar a transcricao a outra nota mudava os tres, e ela
voltava a ser tentada do zero. O registro ja gravado assim continua valendo, e ganha o hash da regra nova na primeira
execucao, antes que a ligacao mude os arquivos.
"""
from __future__ import annotations

import json
import os
import re

import pytest

from delegation_core import digestao_vault as dv
from delegation_core.linker import add_related_links
from tests.test_digestao_falha_repetida import NOME as RUIM, _modelo, _nota, vault  # noqa: F401 - `vault` e fixture

VAZIA = "2026-12-08-transcript-vazia.md"


def _ligar(p, nota="Nota Beta"):
    p.write_text(add_related_links(p.read_text(encoding="utf-8"), [f"- [[{nota}]] _(sim: 0.83)_"]), encoding="utf-8")


def _registro(vault, nome):  # noqa: F811
    return json.loads((vault.cfg.vault / ".digestao" / nome).read_text(encoding="utf-8"))


def _falhar(vault, vezes=dv.LIMITE_FALHAS):  # noqa: F811
    for _ in range(vezes):
        dv.digerir(vault, perguntar=_modelo())


def _no_formato_antigo(vault, assinar, *notas):  # noqa: F811
    dv._lembrar_falhas(vault.cfg, {p.name: {"assinatura": assinar(p), "n": 3, "erro": "x"} for p in notas})


def test_travada_que_ganha_links_continua_fora_da_fila_e_a_que_cresce_volta(vault):  # noqa: F811
    p = _nota(vault)
    _falhar(vault)
    for nota in ("Nota Beta", "Nota Gama"):
        _ligar(p, nota)
        assert dv.pendentes(vault.cfg) == [] and dv.travadas(vault.cfg) == [RUIM]
    p.write_text(p.read_text(encoding="utf-8") + "\n### You\n\ne agora?\n", encoding="utf-8")
    assert dv.pendentes(vault.cfg) == [p]


def test_a_contagem_das_falhas_continua_depois_da_ligacao_e_recomeca_com_fala_nova(vault):  # noqa: F811
    p = _nota(vault)
    _falhar(vault, 1)
    _ligar(p)
    _falhar(vault, 1)
    assert dv._falhas_conhecidas(vault.cfg)[RUIM]["n"] == 2
    p.write_text(p.read_text(encoding="utf-8") + "\n### You\n\ne agora?\n", encoding="utf-8")
    _falhar(vault, 1)
    assert dv._falhas_conhecidas(vault.cfg)[RUIM]["n"] == 1


def test_ligacao_no_meio_da_execucao_nao_zera_a_contagem(vault):  # noqa: F811
    p = _nota(vault)
    _falhar(vault, 1)

    def modelo(system, prompt):
        if "QUEBRA" in prompt:
            _ligar(p)
        return _modelo()(system, prompt)

    dv.digerir(vault, perguntar=modelo)
    assert dv._falhas_conhecidas(vault.cfg)[RUIM]["n"] == 2


def test_vazia_que_ganha_link_ou_e_exportada_de_novo_nao_volta(vault):  # noqa: F811
    texto = "---\nexported_at: {0}\n---\n*Exported automatically at {0}*\n\n### You\n\noi\n"
    p = vault.cfg.vault / "Sessions" / VAZIA
    p.write_text(texto.format("2026-12-08T10:00:00"), encoding="utf-8")
    assert dv.digerir(vault, perguntar=lambda s, t: "NOTHING")["vazias"] == [VAZIA]
    _ligar(p)
    assert dv.pendentes(vault.cfg) == []
    p.write_text(texto.format("2026-12-09T11:30:00-03:00"), encoding="utf-8")
    assert dv.pendentes(vault.cfg) == []


# ---------- o que ja estava gravado sem o hash

@pytest.mark.parametrize("assinar", [dv._tamanho_mtime, dv._assinatura])      # sem hash, e com o hash de antes
def test_a_ligacao_da_pasta_inteira_nao_devolve_as_travadas_do_registro_antigo(vault, assinar):  # noqa: F811
    notas = [_nota(vault, f"2026-12-0{i}-transcript-ruim.md") for i in range(1, 6)]
    _no_formato_antigo(vault, assinar, *notas)
    vazia = _nota(vault, VAZIA, marca="")
    dv._lembrar_vazias(vault.cfg, {VAZIA: assinar(vazia)})
    assert dv.pendentes(vault.cfg) == []                       # vale enquanto o arquivo nao muda

    dv.digerir(vault, perguntar=_modelo())
    for g in [f["assinatura"] for f in _registro(vault, "falhas.json").values()] + [_registro(vault, "vazias.json")[VAZIA]]:
        assert re.fullmatch(r"\d+:\d+:[0-9a-f]{64}:s", g)
    for p in [*notas, vazia]:
        _ligar(p)
    assert dv.pendentes(vault.cfg) == [] and len(dv.travadas(vault.cfg)) == 5


def test_o_registro_antigo_de_arquivo_que_mudou_nao_e_dado_como_igual(vault):  # noqa: F811
    p = _nota(vault)
    _no_formato_antigo(vault, dv._tamanho_mtime, p)
    _ligar(p)                                                  # sem hash nao da para saber o que mudou
    dv._renovar_assinaturas(vault.cfg)
    assert dv.pendentes(vault.cfg) == [p]


def test_o_hash_de_antes_vale_para_a_exportada_de_novo_sem_fala_nova(vault):  # noqa: F811
    p = _nota(vault)
    _no_formato_antigo(vault, dv._assinatura, p)
    _nota(vault, exportada="2026-12-15T07:11:00-03:00")
    os.utime(p, (1, 1))
    assert dv.pendentes(vault.cfg) == []
    dv._renovar_assinaturas(vault.cfg)
    _ligar(p)
    assert dv.pendentes(vault.cfg) == []


def test_a_ligada_e_lida_uma_vez_e_o_arquivo_intocado_nenhuma(vault, monkeypatch):  # noqa: F811
    p = _nota(vault)
    _falhar(vault)
    lidas = []
    de_verdade = dv._hash_da_fala
    monkeypatch.setattr(dv, "_hash_da_fala", lambda t: lidas.append(1) or de_verdade(t))
    dv.digerir(vault, perguntar=_modelo())
    assert lidas == []
    _ligar(p)
    dv.digerir(vault, perguntar=_modelo())
    n = len(lidas)
    assert n
    dv.digerir(vault, perguntar=_modelo())
    assert dv.pendentes(vault.cfg) == [] and len(lidas) == n


@pytest.mark.parametrize("estragado", [{"x.md": None}, {RUIM: 5}, {RUIM: {"n": 3}}, {"../fora.md": "1:2"}])
def test_registro_estragado_nao_derruba_a_digestao(vault, estragado):  # noqa: F811
    p = _nota(vault, marca="")
    dv._lembrar_vazias(vault.cfg, estragado)
    dv._lembrar_falhas(vault.cfg, {"x.md": 5, "y.md": {"n": 3}})
    dv._renovar_assinaturas(vault.cfg)
    assert dv.pendentes(vault.cfg) == [p]


def test_o_progresso_guardado_segue_valendo_so_para_o_texto_identico(vault):  # noqa: F811
    """Um link no meio do texto muda os cortes: o pedaco guardado com o indice de antes seria de outro trecho."""
    p = _nota(vault, marca="")
    dv._guardador(p, dv._assinatura(p), 2)(0, "- fato")
    assert dv._progresso(p) == {0: "- fato"}
    _ligar(p)
    assert dv._progresso(p) == {}
