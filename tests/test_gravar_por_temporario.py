"""`arquivos_json.gravar_por_temporario`: temporario de nome unico, com o modo de antes.

O temporario de nome fixo (`<arquivo>.tmp`) era dividido por dois escritores: a troca de um levava
o texto do outro e a do outro dava FileNotFoundError (medido em 25/12/2026). O `tempfile.mkstemp`
resolveria o nome, mas cria 0600, e a troca levaria esse modo ao arquivo final, que antes nascia
com 0o666 menos a umask.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from delegation_core import arquivos_json


@pytest.fixture
def pasta(tmp_path):
    d = tmp_path / "so_o_alvo"
    d.mkdir()
    return d


def test_o_arquivo_final_nasce_com_o_modo_que_o_write_text_dava(pasta):
    antiga = os.umask(0o022)
    try:
        referencia = pasta / "referencia.txt"
        referencia.write_text("x", encoding="utf-8")
        alvo = pasta / "alvo.json"
        arquivos_json.gravar_por_temporario(alvo, "x")
    finally:
        os.umask(antiga)
    assert stat.S_IMODE(alvo.stat().st_mode) == stat.S_IMODE(referencia.stat().st_mode)


def test_o_temporario_fica_na_pasta_do_alvo_termina_em_tmp_e_leva_o_prefixo(pasta, monkeypatch):
    real, origens = arquivos_json.os.replace, []

    def troca(origem, alvo):
        origens.append(Path(origem))
        real(origem, alvo)

    monkeypatch.setattr(arquivos_json.os, "replace", troca)
    arquivos_json.gravar_por_temporario(pasta / "nota.md", "um")
    arquivos_json.gravar_por_temporario(pasta / "nota.md", "dois", prefixo=".")
    assert [o.parent for o in origens] == [pasta, pasta]
    assert origens[0].name.startswith("nota.md.") and origens[1].name.startswith(".nota.md.")
    assert all(o.name.endswith(".tmp") for o in origens) and origens[0].name != origens[1].name[1:]
    assert (pasta / "nota.md").read_text(encoding="utf-8") == "dois"
    assert [p.name for p in pasta.iterdir()] == ["nota.md"]


def test_falha_ao_escrever_apaga_o_temporario_e_deixa_o_alvo(pasta, monkeypatch):
    alvo = pasta / "a.json"
    alvo.write_text("velho", encoding="utf-8")

    class Quebra(Exception):
        pass

    def nao_troca(origem, alvo):
        raise Quebra()

    monkeypatch.setattr(arquivos_json, "substituir", nao_troca)
    with pytest.raises(Quebra):
        arquivos_json.gravar_por_temporario(alvo, "novo")
    assert alvo.read_text(encoding="utf-8") == "velho"
    assert [p.name for p in pasta.iterdir()] == ["a.json"]
