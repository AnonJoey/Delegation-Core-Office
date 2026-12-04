"""Resgate das notas que o historico guardou e o vault perdeu, com e sem o banco."""

from __future__ import annotations

import os
import time

import pytest

from delegation_core.historico import Historico
from delegation_core.historico.resgate import resgatar


@pytest.fixture
def cena(tmp_path):
    """Um vault que perdeu duas notas e um historico que as viu."""
    vault = tmp_path / "vault"
    (vault / "Decisions").mkdir(parents=True)
    (vault / "Decisions" / "viva.md").write_text("---\ntitle: Viva\n---\nhoje\n", encoding="utf-8")
    hist = tmp_path / "estado" / "historico"
    h = Historico(hist)
    h.registrar("Decisions/viva.md", "---\ntitle: Viva\n---\nontem\n")
    h.registrar("Decisions/viva.md", "---\ntitle: Viva\n---\nhoje\n")
    h.registrar("Decisions/2026-10-16-preco.md", "---\ntitle: Preço fechado\n---\nprimeira\n")
    time.sleep(0.02)
    h.registrar("Decisions/2026-10-16-preco.md", "---\ntitle: Preço fechado\n---\nrevista\n")
    h.registrar("Reference/tom.md", "# Tom de voz\nsem travessao\n")
    h.fechar()
    return vault, hist


def test_com_o_banco_volta_a_versao_mais_nova_de_cada_caminho_perdido(cena, tmp_path):
    vault, hist = cena
    destino = tmp_path / "resgate"
    r = resgatar([hist], destino, vault=vault, gravar=True)
    assert r["com_caminho"] == 2 and r["ja_existem"] == 1 and r["sem_caminho"] == 0
    assert (destino / "Decisions" / "2026-10-16-preco.md").read_text(encoding="utf-8").endswith("revista\n")
    assert (destino / "Reference" / "tom.md").exists()
    assert not (destino / "Decisions" / "viva.md").exists()


def test_sem_o_banco_agrupa_pelo_titulo_e_fica_com_a_mais_nova(cena, tmp_path):
    vault, hist = cena
    for f in hist.glob("versoes.sqlite3*"):
        f.unlink()
    agora = time.time()
    for arq in (hist / "objetos").rglob("*"):
        if arq.is_file():
            texto = arq.read_bytes()
            import zlib
            idade = 0 if b"revista" in zlib.decompress(texto) else 100
            os.utime(arq, (agora - idade, agora - idade))
    destino = tmp_path / "resgate"
    r = resgatar([hist], destino, vault=vault, gravar=True)
    nomes = sorted(p.name for p in (destino / "_sem_caminho").iterdir())
    assert r["sem_caminho"] == 2 and len(nomes) == 2
    preco = [n for n in nomes if n.startswith("Preço fechado")]
    assert preco and (destino / "_sem_caminho" / preco[0]).read_text(encoding="utf-8").endswith("revista\n")
    # "Viva" existe no vault: a versao de ontem e antiga, nao perdida
    assert not any(n.startswith("Viva") for n in nomes) and r["versoes_antigas"] >= 2


def test_sem_gravar_so_conta(cena, tmp_path):
    vault, hist = cena
    destino = tmp_path / "resgate"
    r = resgatar([hist], destino, vault=vault)
    assert r["com_caminho"] == 2 and r["gravadas"] == 0 and not destino.exists()


def test_nao_escreve_dentro_do_vault_nem_sobrescreve(cena, tmp_path):
    vault, hist = cena
    with pytest.raises(ValueError):
        resgatar([hist], vault / "_resgate", vault=vault, gravar=True)
    destino = tmp_path / "resgate"
    (destino / "Reference").mkdir(parents=True)
    (destino / "Reference" / "tom.md").write_text("minha edicao", encoding="utf-8")
    r = resgatar([hist], destino, vault=vault, gravar=True)
    assert r["ja_no_destino"] == 1
    assert (destino / "Reference" / "tom.md").read_text(encoding="utf-8") == "minha edicao"


def test_le_a_pasta_objetos_copiada_sozinha(cena, tmp_path):
    vault, hist = cena
    import shutil
    copia = tmp_path / "copia-feita-a-mao" / "objetos"
    shutil.copytree(hist / "objetos", copia)
    r = resgatar([copia], tmp_path / "r", vault=vault, gravar=True)
    assert r["blobs"] == 5 and r["versoes_no_banco"] == 0 and r["sem_caminho"] == 2


def test_comando_recover_notes(cena, tmp_path, monkeypatch, capsys):
    import argparse
    from types import SimpleNamespace

    from delegation_core import cli

    vault, hist = cena
    monkeypatch.setattr(cli, "_graph_config",
                        lambda: SimpleNamespace(vault=vault, historico_path=hist, historico_enabled=True))
    destino = tmp_path / "resgate"
    cli.cmd_recover_notes(argparse.Namespace(origens=[], destino="", write=False))
    assert '"com_caminho": 2' in capsys.readouterr().out and not destino.exists()
    cli.cmd_recover_notes(argparse.Namespace(origens=[], destino=str(destino), write=True))
    assert (destino / "Reference" / "tom.md").exists()
    with pytest.raises(SystemExit):
        cli.cmd_recover_notes(argparse.Namespace(origens=[], destino=str(vault / "x"), write=True))
