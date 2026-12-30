"""Duas criacoes de nota com o mesmo titulo no mesmo dia nao podem cair no mesmo arquivo (revisao de 25/12).

O nome era escolhido por `unique_note_path`, que pergunta `exists()`, e a escrita vinha depois, em modo
"w". Entre a pergunta e a escrita cabia outro escritor (painel, agenda, hook de sessao, outro processo):
os dois recebiam o mesmo caminho, respondiam ok e sobrava uma nota so.

Os testes nao dependem de relogio nem de carga. A corrida e posta de forma direta: `Path.exists` passa a
responder False para arquivo de nota, que e exatamente o que o segundo escritor ouvia quando perguntava
antes de o primeiro gravar. Quem escolhe o nome por pergunta grava por cima; quem toma o nome na propria
criacao (`open(..., "x")`) recebe o seguinte.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from delegation_core import notes
from delegation_core.config import Config


class _VaultFalso:
    """So o que os escritores chamam, e so metodo que o VaultManager real tem."""

    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, content, meta, **kw):
        return True

    def stamp_indexed(self, rel_paths):
        return len(rel_paths)

    def search(self, *a, **k):
        return []


def test_o_duble_so_expoe_metodos_que_o_VaultManager_real_tem():
    from delegation_core.vault import VaultManager

    for nome in dir(_VaultFalso):
        if not nome.startswith("_"):
            assert hasattr(VaultManager, nome), nome


@pytest.fixture
def pergunta_cega(monkeypatch):
    """`exists()` de um `.md` responde False: a resposta que o segundo escritor da corrida recebia."""
    de_verdade = Path.exists

    def cega(self, *a, **k):
        if self.suffix == ".md":
            return False
        return de_verdade(self, *a, **k)

    monkeypatch.setattr(Path, "exists", cega)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter

    raiz = tmp_path / "vault"
    for pasta in ("Decisions", "Sessions"):
        (raiz / pasta).mkdir(parents=True)
    # os links depois da escrita nao fazem parte do que se mede aqui
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    return _VaultFalso(Config(vault_path=str(raiz), vault_folders=["Decisions", "Sessions"]))


def _notas(vault, pasta):
    return sorted(p.name for p in (vault.cfg.vault / pasta).iterdir() if p.suffix == ".md")


# ---------------------------------------------------------------- o helper

def test_criar_nota_devolve_o_destino_quando_esta_livre(tmp_path):
    dest = tmp_path / "2026-12-29-nota.md"
    assert notes.criar_nota(dest, "um\n") == dest
    # O fim de linha e o de `Path.write_text`: no Windows o arquivo sai com CRLF.
    igual = tmp_path / "igual.md"
    igual.write_text("um\n", encoding="utf-8")
    assert dest.read_bytes() == igual.read_bytes()


def test_criar_nota_nao_grava_por_cima_mesmo_com_a_pergunta_cega(tmp_path, pergunta_cega):
    dest = tmp_path / "2026-12-29-nota.md"
    primeiro = notes.criar_nota(dest, "primeira")
    segundo = notes.criar_nota(dest, "segunda")
    terceiro = notes.criar_nota(dest, "terceira")
    assert [p.name for p in (primeiro, segundo, terceiro)] == [
        "2026-12-29-nota.md", "2026-12-29-nota-2.md", "2026-12-29-nota-3.md"]
    assert [p.read_text(encoding="utf-8") for p in (primeiro, segundo, terceiro)] == [
        "primeira", "segunda", "terceira"]


def test_criar_nota_que_falha_ao_escrever_nao_deixa_arquivo_pela_metade(tmp_path):
    pasta = tmp_path / "Decisions"
    pasta.mkdir()
    with pytest.raises(UnicodeEncodeError):
        notes.criar_nota(pasta / "2026-12-29-nota.md", "texto com meio par substituto \udc80")
    assert list(pasta.iterdir()) == []


# ---------------------------------------------------------------- os escritores

def test_create_note_duas_vezes_o_mesmo_titulo(vault, pergunta_cega):
    from delegation_core import notewriter

    r1 = notewriter.create_note(vault, "Decisions", "Mesmo titulo", "corpo um")
    r2 = notewriter.create_note(vault, "Decisions", "Mesmo titulo", "corpo dois")
    assert r1["status"] == r2["status"] == "ok"
    assert r1["path"] != r2["path"], "as duas respostas apontavam para o mesmo arquivo"
    assert len(_notas(vault, "Decisions")) == 2
    assert "corpo um" in (vault.cfg.vault / r1["path"]).read_text(encoding="utf-8")
    assert "corpo dois" in (vault.cfg.vault / r2["path"]).read_text(encoding="utf-8")
    assert r2["name"] == Path(r2["path"]).name


def test_export_de_sessao_duas_vezes_o_mesmo_titulo(vault, pergunta_cega):
    from delegation_core import session

    r1 = session.export(vault, "Mesma sessao", "resumo um", "")
    r2 = session.export(vault, "Mesma sessao", "resumo dois", "")
    assert r1["status"] == r2["status"] == "ok"
    assert r1["path"] != r2["path"]
    textos = [(vault.cfg.vault / "Sessions" / n).read_text(encoding="utf-8") for n in _notas(vault, "Sessions")]
    assert len(textos) == 2 and any("resumo um" in t for t in textos) and any("resumo dois" in t for t in textos)


def test_resumo_da_digestao_duas_vezes_o_mesmo_titulo(vault, pergunta_cega):
    from delegation_core import digestao_vault

    r1 = digestao_vault._gravar(vault, "Resumo da sessao", "corpo um", "2026-06-18")
    r2 = digestao_vault._gravar(vault, "Resumo da sessao", "corpo dois", "2026-06-18")
    assert r1["status"] == r2["status"] == "ok"
    assert r1["path"] != r2["path"]
    assert len(_notas(vault, "Sessions")) == 2


@pytest.fixture
def organizer_dublado(monkeypatch):
    from delegation_core import organizer

    async def _classify(*a, **k):
        return "Decisions"

    async def _synthesize(engine, sc, texto, *a, **k):
        return "## Summary\n" + texto

    monkeypatch.setattr(organizer, "classify", _classify)
    monkeypatch.setattr(organizer, "synthesize", _synthesize)
    monkeypatch.setattr(organizer, "is_junk", lambda *a, **k: None)
    monkeypatch.setattr(organizer, "should_split", lambda *a, **k: False)
    monkeypatch.setattr(organizer, "inject_backlinks", lambda *a, **k: None)
    return organizer


def _inbox_com_dois_de_mesmo_nome(vault):
    inbox = vault.cfg.vault / "_inbox"
    inbox.mkdir()
    (inbox / "plano.txt").write_text("x", encoding="utf-8")
    (inbox / "plano.md").write_text("x", encoding="utf-8")


def test_inbox_dois_arquivos_de_mesmo_nome_viram_duas_notas(vault, organizer_dublado, pergunta_cega, monkeypatch):
    _inbox_com_dois_de_mesmo_nome(vault)
    monkeypatch.setattr(organizer_dublado, "extract",
                        lambda f: f"Ata de {f.name}: o conselho aprovou o plano de trinta dias da fase dois.")
    r = asyncio.run(organizer_dublado.run(engine=object(), vault_manager=vault))
    assert not r["errors"], r["errors"]
    notas = _notas(vault, "Decisions")
    assert len(notas) == 2, notas
    textos = "".join((vault.cfg.vault / "Decisions" / n).read_text(encoding="utf-8") for n in notas)
    assert "plano.txt" in textos and "plano.md" in textos


def test_inbox_dois_tocos_de_mesmo_nome_viram_duas_notas(vault, organizer_dublado, pergunta_cega, monkeypatch):
    from delegation_core.extractor import no_text_stub

    _inbox_com_dois_de_mesmo_nome(vault)
    monkeypatch.setattr(organizer_dublado, "extract",
                        lambda f: no_text_stub(f, formato="PowerPoint (slides are images)",
                                               unidade="Slides", total=30))
    r = asyncio.run(organizer_dublado.run(engine=object(), vault_manager=vault))
    assert not r["errors"], r["errors"]
    assert len(r["stubs"]) == 2
    pastas = [p for p in vault.cfg.vault.iterdir() if p.is_dir() and not p.name.startswith("_")]
    notas = [n for p in pastas for n in p.rglob("*plano*.md")]
    assert len(notas) == 2, notas


def test_secoes_de_mesmo_titulo_viram_duas_notas(vault, organizer_dublado, pergunta_cega):
    resultados = {"classified": [], "merged": [], "linked": [], "errors": []}
    secoes = [("Orcamento", "Primeira parte: o orcamento de janeiro ficou em doze mil."),
              ("Orcamento", "Segunda parte: o orcamento de fevereiro ficou em quinze mil.")]
    criadas = asyncio.run(organizer_dublado._process_sections(
        object(), vault, vault.cfg, secoes, None, "markdown", "Decisions",
        vault.cfg.vault / "_inbox" / "relatorio.md", "2026-12-29", resultados, True))
    assert not resultados["errors"], resultados["errors"]
    assert len(criadas) == 2 and criadas[0] != criadas[1]
    assert len(_notas(vault, "Decisions")) == 2
