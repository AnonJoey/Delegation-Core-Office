"""Pasta e titulo no indice, nomes com acento e caixa, e a conferencia de hash do vault_update_note.

Achados da revisao de 29/12/2026. Vault e indice SQLite de verdade; so o embedder e falso
(o de test_indice_sqlite_vault).
"""
import json
import unicodedata

import pytest

from delegation_core import memoria, notewriter, session
from delegation_core.linker import inject_backlinks
from delegation_core.secao_da_nota import secao, titulos
from tests.test_indice_sqlite_vault import _vault

SUB = "Reference/clientes/daily-longa.md"
TEXTO = "---\ntitle: Daily longa\n---\nA daily da equipe comeca as quatorze horas."


@pytest.fixture
def vm(tmp_path, monkeypatch):
    v = _vault(tmp_path, monkeypatch, "sqlite", "v")
    alvo = v.cfg.vault / SUB
    alvo.parent.mkdir(parents=True)
    alvo.write_text(TEXTO, encoding="utf-8")
    v.reindex_vault(force=True)
    return v


def _linhas(vm, rel):
    return vm.collection.get(where={"path": rel}, include=["metadatas"])["metadatas"]


def _pasta_e_titulo(vm, rel):
    return {(m["folder"], m["title"]) for m in _linhas(vm, rel)}


# ── pasta e titulo ────────────────────────────────────────────────────────────

def test_update_note_em_subpasta_mantem_a_pasta_do_filtro(vm):
    assert vm.update_note(SUB, "mais texto")["status"] == "ok"
    assert _pasta_e_titulo(vm, SUB) == {("Reference", "Daily longa")}
    achados = [h["path"] for h in vm.search("daily quatorze horas", folder="Reference")]
    assert SUB in achados


def test_link_de_volta_e_save_note_gravam_a_mesma_pasta_e_titulo(vm):
    assert inject_backlinks(vm, "semaforo", [SUB]) == 1
    assert _pasta_e_titulo(vm, SUB) == {("Reference", "Daily longa")}
    assert notewriter.save_note(vm, SUB, TEXTO + "\nmudou")["status"] == "ok"
    assert _pasta_e_titulo(vm, SUB) == {("Reference", "Daily longa")}


def test_reindex_corrige_linha_com_pasta_antiga_e_texto_igual(vm):
    texto = (vm.cfg.vault / SUB).read_text(encoding="utf-8")
    assert vm._indexada_igual(SUB, texto)
    got = vm.collection.get(where={"path": SUB}, include=["documents", "metadatas", "embeddings"])
    vm.collection.upsert(ids=got["ids"], documents=got["documents"], embeddings=got["embeddings"],
                         metadatas=[{**m, "folder": "clientes"} for m in got["metadatas"]])
    assert not vm._indexada_igual(SUB, texto)


# ── hash ──────────────────────────────────────────────────────────────────────

def test_update_com_hash_cobre_so_o_texto_anexado(vm, monkeypatch):
    from delegation_core import server
    monkeypatch.setattr(server, "_vault", vm)
    chave = "ghp_" + "a1B2" * 9
    alvo = vm.cfg.vault / SUB
    antigo = TEXTO + f"\nexemplo antigo: {chave}\n"
    alvo.write_text(antigo, encoding="utf-8")
    f = getattr(server.vault_update_note, "fn", server.vault_update_note)
    r = json.loads(f(SUB, f"novo: {chave}", expected_hash=memoria.hash_texto(alvo.read_bytes())))
    assert r["status"] == "ok" and r["secrets_redacted"]
    depois = alvo.read_text(encoding="utf-8")
    assert depois.startswith(antigo)
    assert chave not in depois[len(antigo):]
    assert r["hash"] == memoria.hash_texto(alvo.read_bytes())


def test_update_com_hash_velho_nao_escreve(vm, monkeypatch):
    from delegation_core import server
    monkeypatch.setattr(server, "_vault", vm)
    f = getattr(server.vault_update_note, "fn", server.vault_update_note)
    r = json.loads(f(SUB, "x", expected_hash="0" * 16))
    assert "conflict" in json.dumps(r) and "current_hash" in json.dumps(r)
    assert (vm.cfg.vault / SUB).read_text(encoding="utf-8") == TEXTO


# ── nomes ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("no_disco,pedido", [("NFD", "NFC"), ("NFC", "NFD")])
def test_nota_com_acento_e_achada_nas_duas_formas(vm, no_disco, pedido):
    nome = unicodedata.normalize(no_disco, "Reunião técnica")
    (vm.cfg.vault / "Decisions" / f"{nome}.md").write_text("# r\n", encoding="utf-8")
    pedir = unicodedata.normalize(pedido, "Reunião técnica")
    for forma in (pedir, f"Decisions/{pedir}", f"Decisions/{pedir}.md", pedir[:7]):
        p, erro = memoria.resolver_unica(vm, forma)
        assert erro is None, (forma, erro)
        assert p.is_file()
    assert [n["match_rank"] for n in vm.find_notes(pedir)] == [0]


def test_grafia_igual_vence_a_que_so_difere_no_acento(vm):
    nfc, nfd = (unicodedata.normalize(f, "ação") for f in ("NFC", "NFD"))
    pasta = vm.cfg.vault / "Decisions"
    (pasta / f"{nfc}.md").write_text("composta\n", encoding="utf-8")
    (pasta / f"{nfd}.md").write_text("decomposta\n", encoding="utf-8")
    if len([p for p in pasta.iterdir() if "a" in p.name and p.read_text(encoding="utf-8").endswith("posta\n")]) != 2:
        pytest.skip("este disco trata as duas formas como o mesmo nome")
    for nome, texto in ((nfc, "composta\n"), (nfd, "decomposta\n")):
        p, _ = memoria.resolver_unica(vm, f"Decisions/{nome}.md")
        assert p.read_text(encoding="utf-8") == texto


@pytest.mark.parametrize("pedido", ["./Decisions/semaforo.md", "Decisions//semaforo.md",
                                    "Decisions/../Decisions/semaforo.md"])
def test_rename_por_caminho_torto_nao_deixa_linha_do_nome_antigo(vm, pedido):
    r = notewriter.rename_note(vm, pedido, "Semaforo novo")
    assert r["status"] == "ok" and r["previous_path"] == "Decisions/semaforo.md"
    assert _linhas(vm, "Decisions/semaforo.md") == []


# ── titulo no rename ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("titulo", ["Pasta C:\\temp", "Pasta C:\\Users\\x", "Grupo \\1 e \\g<0>"])
def test_rename_com_contrabarra_guarda_o_titulo_pedido(vm, titulo):
    r = notewriter.rename_note(vm, "Decisions/semaforo.md", titulo)
    assert r["status"] == "ok", r
    texto = (vm.cfg.vault / r["path"]).read_text(encoding="utf-8")
    assert vm._parse_frontmatter(texto)["title"] == titulo


def test_rename_nao_mexe_em_title_no_corpo(vm):
    p = vm.cfg.vault / "Decisions/sem-fm.md"
    p.write_text("# Nota\n\ntitle: exemplo do autor\n", encoding="utf-8")
    r = notewriter.rename_note(vm, "Decisions/sem-fm.md", "Outro nome")
    assert (vm.cfg.vault / r["path"]).read_text(encoding="utf-8") == "# Nota\n\ntitle: exemplo do autor\n"


# ── substituto solto e export de sessao ───────────────────────────────────────

def test_save_note_com_substituto_solto_devolve_erro_e_mantem_a_nota(vm):
    r = notewriter.save_note(vm, SUB, "quebrado \ud83d")
    assert "error" in r
    assert (vm.cfg.vault / SUB).read_text(encoding="utf-8") == TEXTO


def test_export_session_segue_as_regras_de_titulo_do_write_note(vm):
    from datetime import datetime
    hoje = datetime.now().strftime("%Y-%m-%d")
    assert "error" in session.export(vm, "  \n ", "resumo")
    r = session.export(vm, f"{hoje} Titulo\nem duas linhas", "resumo com \x00 nulo")
    assert r["path"] == f"{hoje}-Titulo em duas linhas.md"
    texto = (vm.cfg.vault / r["folder"] / r["path"]).read_text(encoding="utf-8")
    assert "\x00" not in texto and "# Titulo em duas linhas" in texto


# ── secoes ────────────────────────────────────────────────────────────────────

def test_titulo_que_termina_em_cerquilha_e_fechamento_atx():
    assert [t[2] for t in titulos("## C#\n\n## Fim ##\n")] == ["C#", "Fim"]


def test_cerca_maior_nao_fecha_com_a_menor_e_frontmatter_nao_tem_titulo():
    texto = "---\n# comentario\ntitle: x\n---\n````\n```\n# dentro\n```\n````\n# fora\n"
    assert [t[2] for t in titulos(texto)] == ["fora"]


def test_titulo_repetido_se_escolhe_pelo_ordinal():
    texto = "## Notas\num\n## Notas\ndois\n"
    trecho, motivo = secao(texto, "Notas")
    assert trecho is None and motivo["candidatos"] == ["## Notas#1", "## Notas#2"]
    for i, corpo in enumerate(("um", "dois"), 1):
        assert secao(texto, motivo["candidatos"][i - 1])[0] == f"## Notas\n{corpo}\n"
    assert secao(texto, "Notas#3")[0] is None
