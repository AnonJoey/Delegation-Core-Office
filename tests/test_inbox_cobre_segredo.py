"""O pipeline do `_inbox` cobre segredo antes de gravar e indexar a nota (revisao de 25/12).

`write_note`, `save_note`, `vault_update_note` e a ingestao por `ingest_folder` ja cobriam. O `_inbox`
gravava o texto extraido do documento como veio: um arquivo de texto com um token, solto no `_inbox`,
virava nota buscavel com o token cru no `.md` e no indice, com `redigir_segredos` ligado.
"""
from __future__ import annotations

import asyncio

import pytest

from delegation_core.config import Config

TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
TEXTO = ("Anotacoes do deploy de dezembro, com as variaveis do ambiente.\n"
         f"GITHUB_TOKEN={TOKEN}\n"
         "fim das anotacoes do deploy.\n")


class _VaultFalso:
    """So o que o organizer chama, e so metodo que o VaultManager real tem."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.indexado = []
        self.hits = []

    def index_note(self, content, meta, **kw):
        self.indexado.append(content)
        return True

    def search(self, *a, **k):
        return self.hits


def test_o_duble_so_expoe_metodos_que_o_VaultManager_real_tem():
    from delegation_core.vault import VaultManager

    for nome in dir(_VaultFalso):
        if not nome.startswith("_"):
            assert hasattr(VaultManager, nome), nome


@pytest.fixture
def organizer(monkeypatch):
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


def _vault(tmp_path, **config):
    raiz = tmp_path / "vault"
    (raiz / "_inbox").mkdir(parents=True)
    (raiz / "Decisions").mkdir()
    return _VaultFalso(Config(vault_path=str(raiz), vault_folders=["Decisions"], **config))


def _notas(vault):
    return [p.read_text(encoding="utf-8") for p in (vault.cfg.vault / "Decisions").glob("*.md")]


def _rodar(organizer, vault):
    return asyncio.run(organizer.run(engine=object(), vault_manager=vault))


def test_arquivo_com_token_no_inbox_vira_nota_coberta(tmp_path, organizer):
    vault = _vault(tmp_path)
    (vault.cfg.vault / "_inbox" / "deploy.txt").write_text(TEXTO, encoding="utf-8")
    r = _rodar(organizer, vault)
    assert not r["errors"], r["errors"]
    (nota,) = _notas(vault)
    assert TOKEN not in nota, "o token chegou cru ao .md"
    assert not any(TOKEN in c for c in vault.indexado), "o token chegou cru ao indice"
    assert "Anotacoes do deploy de dezembro" in nota, "o resto do texto fica"
    assert r["secrets_redacted"] == ["deploy.txt: {'github': 1}"]


def test_arquivo_sem_segredo_nao_diz_que_cobriu(tmp_path, organizer):
    vault = _vault(tmp_path)
    (vault.cfg.vault / "_inbox" / "ata.txt").write_text(
        "Ata da reuniao: o conselho aprovou o plano de trinta dias da fase dois.\n", encoding="utf-8")
    r = _rodar(organizer, vault)
    assert not r["errors"] and len(_notas(vault)) == 1
    assert "secrets_redacted" not in r


def test_com_redigir_segredos_desligado_o_texto_fica_como_veio(tmp_path, organizer):
    vault = _vault(tmp_path, redigir_segredos=False)
    (vault.cfg.vault / "_inbox" / "deploy.txt").write_text(TEXTO, encoding="utf-8")
    r = _rodar(organizer, vault)
    (nota,) = _notas(vault)
    assert TOKEN in nota and "secrets_redacted" not in r


def test_toco_de_extracao_vazia_tambem_e_coberto(tmp_path, organizer, monkeypatch):
    from delegation_core.extractor import is_no_text_stub, no_text_stub

    vault = _vault(tmp_path)
    deck = vault.cfg.vault / "_inbox" / "deck.pptx"
    deck.write_bytes(b"nao importa: extract esta trocado")
    toco = no_text_stub(deck, formato="PowerPoint (slides are images)", unidade="Slides", total=30)
    toco += f"\nGITHUB_TOKEN={TOKEN}\n"
    assert is_no_text_stub(toco), "o cenario precisa cair no caminho do toco"
    monkeypatch.setattr(organizer, "extract", lambda _f: toco)
    r = _rodar(organizer, vault)
    assert not r["errors"] and len(r["stubs"]) == 1
    notas = [p.read_text(encoding="utf-8") for p in vault.cfg.vault.rglob("*deck*.md")]
    assert len(notas) == 1 and TOKEN not in notas[0]
    assert not any(TOKEN in c for c in vault.indexado)


def test_secao_de_documento_dividido_tambem_e_coberta(tmp_path, organizer):
    vault = _vault(tmp_path)
    resultados = {"classified": [], "merged": [], "linked": [], "errors": []}
    criadas = asyncio.run(organizer._process_sections(
        object(), vault, vault.cfg, [("Deploy", TEXTO)], None, "markdown", "Decisions",
        vault.cfg.vault / "_inbox" / "relatorio.md", "2026-12-29", resultados, True))
    assert not resultados["errors"] and len(criadas) == 1
    (nota,) = _notas(vault)
    assert TOKEN not in nota and not any(TOKEN in c for c in vault.indexado)
    assert resultados["secrets_redacted"] == ["relatorio.md[Deploy]: {'github': 1}"]


# ---------------------------------------------------------------- o merge numa nota que ja existe

def _nota_parecida(vault):
    base = "o conselho aprovou o plano de trinta dias e a fase dois comeca em janeiro\n" * 3
    nota = vault.cfg.vault / "Decisions" / "plano.md"
    nota.write_text(base, encoding="utf-8")
    hits = [{"path": "Decisions/plano.md", "title": "plano", "similarity": 0.99, "folder": "Decisions"}]
    return nota, base, hits


def test_merge_cobre_o_texto_que_chega(tmp_path):
    from delegation_core import merger

    vault = _vault(tmp_path)
    nota, base, hits = _nota_parecida(vault)
    ok, caminho = merger.try_merge(vault, hits, base, base + f"GITHUB_TOKEN={TOKEN}\n",
                                   "Decisions", "deploy.txt", "2026-12-29")
    assert ok and caminho == "Decisions/plano.md"
    texto = nota.read_text(encoding="utf-8")
    assert TOKEN not in texto and not any(TOKEN in c for c in vault.indexado)
    assert texto.startswith(base) and "Merged from `deploy.txt`" in texto


def test_merge_com_redigir_segredos_desligado_nao_cobre(tmp_path):
    from delegation_core import merger

    vault = _vault(tmp_path, redigir_segredos=False)
    nota, base, hits = _nota_parecida(vault)
    ok, _ = merger.try_merge(vault, hits, base, base + f"GITHUB_TOKEN={TOKEN}\n",
                             "Decisions", "deploy.txt", "2026-12-29")
    assert ok and TOKEN in nota.read_text(encoding="utf-8")


def test_merge_do_inbox_diz_o_que_cobriu(tmp_path, organizer, monkeypatch):
    """O merge cobria e so escrevia no log: o resultado da manutencao nao dizia nada."""
    vault = _vault(tmp_path)
    _nota, base, hits = _nota_parecida(vault)
    monkeypatch.setattr(vault, "search", lambda *a, **k: hits, raising=False)
    (vault.cfg.vault / "_inbox" / "deploy.txt").write_text(base + f"GITHUB_TOKEN={TOKEN}\n", encoding="utf-8")
    r = _rodar(organizer, vault)
    assert r["merged"] and not r["errors"], r
    assert r["secrets_redacted"] == ["deploy.txt: {'github': 1}"]
