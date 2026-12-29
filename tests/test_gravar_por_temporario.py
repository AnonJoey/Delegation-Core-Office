"""`arquivos_json.gravar_por_temporario`: temporario de nome unico, com o modo de antes.

O temporario de nome fixo (`<arquivo>.tmp`) era dividido por dois escritores: a troca de um levava
o texto do outro e a do outro dava FileNotFoundError (medido em 25/12/2026). O `tempfile.mkstemp`
resolveria o nome, mas cria 0600, e a troca levaria esse modo ao arquivo final, que antes nascia
com 0o666 menos a umask.

Quem passa por ela: `gravar_json` (o estado pequeno de varios modulos), as propostas de edicao
(`tests/test_propostas_entre_processos.py`) e a nota que uma proposta aplicada regrava, cujo
temporario ficava dentro do vault como `<nota>.md.tmp`, a vista do editor de notas e do sync.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import arquivos_json, memoria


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


def _troca_com_outro_escritor_no_meio(monkeypatch, outro, espiar=lambda: None):
    """Faz a primeira troca esperar outro escritor gravar o mesmo alvo inteiro. Devolve os temporarios."""
    real, origens = arquivos_json.os.replace, []

    def troca(origem, alvo):
        origens.append(Path(origem).name)
        espiar()
        if len(origens) == 1:
            outro()
        real(origem, alvo)

    monkeypatch.setattr(arquivos_json.os, "replace", troca)
    return origens


def test_dois_escritores_de_gravar_json_nao_dividem_o_temporario(pasta, monkeypatch):
    alvo = pasta / "a.json"
    origens = _troca_com_outro_escritor_no_meio(monkeypatch, lambda: arquivos_json.gravar_json(alvo, {"de": "outro"}))
    arquivos_json.gravar_json(alvo, {"de": "este"})
    assert arquivos_json.ler_json(alvo) == {"de": "este"}
    assert len(set(origens)) == 2, f"os dois escritores usaram o mesmo temporario: {origens}"
    assert [p.name for p in pasta.iterdir()] == ["a.json"]


def test_gravar_json_grava_os_mesmos_bytes_com_o_mesmo_modo_de_antes(pasta):
    dados = {"a": ["\u00e9", 1], "b": {"c": None}}
    antiga = os.umask(0o022)
    try:
        referencia = pasta / "referencia.json"
        referencia.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
        alvo = pasta / "sub" / "alvo.json"
        arquivos_json.gravar_json(alvo, dados)
    finally:
        os.umask(antiga)
    assert alvo.read_bytes() == referencia.read_bytes()
    assert stat.S_IMODE(alvo.stat().st_mode) == stat.S_IMODE(referencia.stat().st_mode)
    assert [p.name for p in alvo.parent.iterdir()] == ["alvo.json"]


def test_gravar_json_com_dado_que_nao_serializa_nao_cria_nada(pasta):
    with pytest.raises(TypeError):
        arquivos_json.gravar_json(pasta / "a.json", {"x": object()})
    assert list(pasta.iterdir()) == []


def test_nota_de_proposta_aplicada_usa_temporario_oculto_e_unico(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    (raiz / "Fixes").mkdir(parents=True)
    nota = raiz / "Fixes" / "deploy.md"
    nota.write_text("# deploy\n", encoding="utf-8")
    gravar = memoria._gravar_arquivo(SimpleNamespace(vault=raiz, redigir_segredos=True))
    notas_a_vista = []
    origens = _troca_com_outro_escritor_no_meio(
        monkeypatch, lambda: gravar("Fixes/deploy.md", "do outro escritor\n"),
        # o que uma varredura de notas enxerga com o temporario ainda no disco
        espiar=lambda: notas_a_vista.append(sorted(p.name for p in raiz.rglob("*.md"))))
    assert gravar("Fixes/deploy.md", "deste escritor\n") == {"status": "ok"}
    assert nota.read_text(encoding="utf-8") == "deste escritor\n"
    assert len(set(origens)) == 2, f"os dois escritores usaram o mesmo temporario: {origens}"
    assert all(o.startswith(".deploy.md.") and o.endswith(".tmp") for o in origens), origens
    assert notas_a_vista == [["deploy.md"], ["deploy.md"]]
    assert [p.name for p in nota.parent.iterdir()] == ["deploy.md"]
