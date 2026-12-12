"""read_note(section=...) devolve uma seção da nota pelo título, e não a nota inteira.

No livro de chamadas do servidor gss (7 dias até 12/12/2026): 66 read_note, média de 7.570
caracteres, máximo de 39.395, sempre a nota inteira.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core.config import Config
from delegation_core.secao_da_nota import secao, sumario, titulos

NOTA = """---
title: "Decisões da GSS"
---

# Decisões da GSS

Abertura.

## Decisões

- R1 de 11/12.

### Detalhe da R1

Subtópico que pertence às Decisões.

```bash
# isto é comentário de shell, não título
echo oi
```

## Fontes

- ata de 11/12.

## Fontes antigas

- ata de 08/12.
"""


# ── o recorte ────────────────────────────────────────────────────────────────

def test_secao_vai_ate_o_proximo_titulo_do_mesmo_nivel_com_os_subtitulos():
    trecho, motivo = secao(NOTA, "Decisões")
    assert motivo is None
    assert trecho.startswith("## Decisões\n")
    assert "### Detalhe da R1" in trecho and "echo oi" in trecho
    assert "## Fontes" not in trecho


def test_comentario_dentro_de_bloco_de_codigo_nao_e_titulo():
    assert "isto é comentário de shell, não título" not in [t[2] for t in titulos(NOTA)]


def test_caixa_e_acento_nao_importam():
    assert secao(NOTA, "decisoes")[0] == secao(NOTA, "## DECISÕES")[0]


def test_titulo_igual_vence_o_que_so_contem_o_pedido():
    trecho, motivo = secao(NOTA, "Fontes")
    assert motivo is None and "08/12" not in trecho and "11/12" in trecho


def test_parte_de_um_titulo_so_basta():
    trecho, motivo = secao(NOTA, "antigas")
    assert motivo is None and trecho.startswith("## Fontes antigas") and trecho.rstrip().endswith("08/12.")


def test_parte_de_varios_titulos_volta_com_os_candidatos():
    trecho, motivo = secao(NOTA, "fon")
    assert trecho is None and motivo["candidatos"] == ["## Fontes", "## Fontes antigas"]


def test_titulo_que_nao_existe_volta_com_a_lista():
    trecho, motivo = secao(NOTA, "Riscos")
    assert trecho is None and "Decisões" in motivo["titulos"]


def test_titulo_de_nivel_1_leva_a_nota_ate_o_fim():
    trecho, _ = secao(NOTA, "Decisões da GSS")
    assert trecho.startswith("# Decisões da GSS") and "08/12" in trecho


# ── a ferramenta ─────────────────────────────────────────────────────────────

@pytest.fixture
def com_nota(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    (tmp_path / "home" / ".delegation_core").mkdir(parents=True)
    cfg = Config(vault_path=str(tmp_path / "vault"), vault_folders=["Decisions"])
    nota = cfg.vault / "Decisions" / "decisoes-gss.md"
    nota.parent.mkdir(parents=True)
    nota.write_text(NOTA, encoding="utf-8")
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=cfg, find_notes_by_stem=lambda nome: [nota]))


def test_read_note_com_secao_devolve_so_a_secao(com_nota):
    r = server.read_note(note_name="decisoes-gss", section="Fontes")
    assert r.startswith("## Fontes\n") and "R1 de 11/12" not in r


def test_read_note_sem_secao_continua_devolvendo_tudo(com_nota):
    assert server.read_note(note_name="decisoes-gss") == NOTA


def test_read_note_com_secao_que_nao_existe_diz_os_titulos(com_nota):
    r = json.loads(server.read_note(note_name="decisoes-gss", section="Riscos"))
    assert r["error_type"] == "invalid_input" and "Fontes antigas" in r["headings"]


def test_read_note_com_secao_ambigua_diz_os_candidatos(com_nota):
    r = json.loads(server.read_note(note_name="decisoes-gss", section="fon"))
    assert r["error_type"] == "invalid_input" and r["candidates"] == ["## Fontes", "## Fontes antigas"]


# ── o sumário (outline=True) ─────────────────────────────────────────────────

def test_sumario_da_o_tamanho_exato_de_cada_secao():
    s = sumario(NOTA)
    assert [(h["level"], h["heading"]) for h in s["headings"]] == [
        (1, "Decisões da GSS"), (2, "Decisões"), (3, "Detalhe da R1"), (2, "Fontes"), (2, "Fontes antigas")]
    for h in s["headings"]:
        trecho, motivo = secao(NOTA, h["heading"])
        assert motivo is None and h["chars"] == len(trecho), h["heading"]
    assert s["chars"] == len(NOTA)


def test_sumario_conta_o_que_vem_antes_do_primeiro_titulo():
    s = sumario(NOTA)
    assert s["before_first_heading"] == len('---\ntitle: "Decisões da GSS"\n---\n')
    sem = sumario("só texto, sem título\n")
    assert sem["headings"] == [] and sem["before_first_heading"] == sem["chars"]


def test_read_note_outline_devolve_o_sumario_e_nao_o_texto(com_nota):
    bruto = server.read_note(note_name="decisoes-gss", outline=True)
    r = json.loads(bruto)
    assert r["path"] == "Decisions/decisoes-gss.md" and r["chars"] == len(NOTA)
    assert [h["heading"] for h in r["headings"]][:2] == ["Decisões da GSS", "Decisões"]
    assert "R1 de 11/12" not in bruto and "Decisões" in bruto   # sem o corpo; acento como caractere


def test_read_note_outline_com_secao_e_recusado(com_nota):
    r = json.loads(server.read_note(note_name="decisoes-gss", section="Fontes", outline=True))
    assert r["error_type"] == "invalid_input" and "not both" in r["error"]


def test_read_note_outline_com_o_vault_atras_de_link_simbolico(tmp_path, monkeypatch):
    """resolve_in_vault devolve o caminho resolvido; com o vault configurado por um link, o
    relative_to contra o caminho do config levantava ValueError (achado na revisão de 12/12)."""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    (tmp_path / "home" / ".delegation_core").mkdir(parents=True)
    real = tmp_path / "vault-real"
    (real / "Decisions").mkdir(parents=True)
    (real / "Decisions" / "decisoes-gss.md").write_text(NOTA, encoding="utf-8")
    link = tmp_path / "vault"
    link.symlink_to(real, target_is_directory=True)
    cfg = Config(vault_path=str(link), vault_folders=["Decisions"])
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=cfg, find_notes_by_stem=lambda nome: []))
    r = json.loads(server.read_note(note_name="Decisions/decisoes-gss.md", outline=True))
    assert r["path"] == "Decisions/decisoes-gss.md" and r["headings"]
