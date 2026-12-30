"""Defeitos achados na varredura de 30/12/2026 em indice, saidas guardadas, PDF, imagem, sonho, passagem, proxy e doctor."""
import asyncio
import json
import os
import re
import shutil
import sqlite3
import subprocess
import types
from pathlib import Path

import pytest

import delegation_core.server as server
from delegation_core import config, doctor, erros, livro_mcp, organizer, passagem_vault, sonho_vault
from delegation_core.compressao import pool
from delegation_core.extractor import extract, is_no_text_stub
from delegation_core.filtros_saida import execucao
from delegation_core.imagens import leitura
from delegation_core.index_lock import abrir_cliente
from delegation_core.sonho.contradicao import citacao_existe
from delegation_core.splitter import should_split
from tests.test_ingestao_30_12 import _manter, v  # noqa: F401
from tests.test_sonho_vault import HOJE, VaultFalso, base  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
TOKEN = "ghp_" + "c1D2" * 9
LOG = "\n".join(f"2026-12-30 10:00:{i % 60:02d} INFO compiling module {i} ok" for i in range(600)) + "\nERROR: falhou\n"
sem_permissao = pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                                   reason="precisa de chmod que valha para quem roda")


# ── indice ───────────────────────────────────────────────────────────────────

@sem_permissao
def test_indice_so_de_leitura_nao_vai_para_quarentena(v):  # noqa: F811
    v.cfg.index_backend = "sqlite"
    pasta = v.cfg.sqlite_path
    abrir_cliente(v.cfg).close()
    antes = sorted(p.name for p in pasta.parent.iterdir())
    for p in pasta.glob("indice.db*"):
        p.chmod(0o444)
    try:
        abrir_cliente(v.cfg).close()
    except sqlite3.OperationalError:
        pass
    assert sorted(p.name for p in pasta.parent.iterdir()) == antes


def test_indice_estragado_ainda_vai_para_quarentena(v):  # noqa: F811
    v.cfg.index_backend = "sqlite"
    pasta = v.cfg.sqlite_path
    abrir_cliente(v.cfg).close()
    for p in pasta.glob("indice.db-*"):
        p.unlink()
    (pasta / "indice.db").write_bytes(b"isto nao e um banco " * 300)
    abrir_cliente(v.cfg).close()
    assert any("danificado" in p.name for p in pasta.parent.iterdir())


# ── saidas guardadas ─────────────────────────────────────────────────────────

@pytest.fixture
def banco(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(execucao, "_CON", {})
    monkeypatch.setattr(execucao, "_ESCRITOR", True)
    return tmp_path / "saidas.sqlite3"


def test_credencial_no_comando_nao_vai_para_o_disco(banco):
    g = execucao.guardar("x\n" * 400, f"curl -H 'Authorization: Bearer {TOKEN}' https://api", 1)
    con = sqlite3.connect(banco)
    assert TOKEN not in str(con.execute("select comando from s").fetchall())
    con.close()
    assert TOKEN not in execucao.recuperar(g["hash"])["command"]


@pytest.mark.parametrize("workers", ["0", "1"])
def test_sem_poder_guardar_a_saida_volta_inteira(banco, monkeypatch, workers):
    monkeypatch.setenv("DELEGATION_CORE_COMPRESS_WORKERS", workers)
    banco.write_bytes(b"lixo que nao e sqlite " * 100)
    try:
        r = json.loads(asyncio.run(server.compress_output(LOG)))
    finally:
        pool.encerrar()
    assert r["output"] == LOG and r["compressor"] == "none" and r["cache_key"] is None
    assert json.loads(server.recall_output("0" * 24))["error_type"] == "unavailable"


def test_recall_com_linha_negativa_comeca_na_primeira(banco):
    from delegation_core.compressao.ccr import Guarda
    Guarda().put("a" * 24, "\n".join(map(str, range(100))))
    r = json.loads(server.recall_output("a" * 24, -5))
    assert r["from_line"] == 1 and r["output"].startswith("0\n1\n")


def test_emoji_cortado_na_saida_nao_levanta(banco):
    assert execucao.guardar("linha \ud83d\n" * 700, "make all", 1)["hash"]


# ── PDF e imagem ─────────────────────────────────────────────────────────────

LINHAS = [f"Clausula {i}: o valor do contrato e de {i}00 mil reais, pago em doze parcelas." for i in range(30)]


def _pdf(p, paginas):
    objs, filhos = ["<</Type/Catalog/Pages 2 0 R>>", "", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"], []
    for t in paginas:
        s = "BT /F1 8 Tf 20 800 Td 10 TL " + " ".join(f"({x}) Tj T*" for x in t) + " ET" if t else ""
        objs.append(f"<</Length {len(s)}>>stream\n{s}\nendstream")
        objs.append("<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 850]/Resources<</Font<</F1 3 0 R>>>>"
                    f"/Contents {len(objs)} 0 R>>")
        filhos.append(f"{len(objs)} 0 R")
    objs[1] = f"<</Type/Pages/Count {len(filhos)}/Kids[{' '.join(filhos)}]>>"
    b, pos = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        pos.append(len(b))
        b += f"{i} 0 obj\n{o}\nendobj\n".encode()
    fim = len(b)
    b += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in pos)
    p.write_bytes(b + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{fim}\n%%EOF".encode())
    return p


def test_pagina_com_texto_no_meio_de_escaneadas_nao_se_perde(tmp_path):
    t = extract(_pdf(tmp_path / "c.pdf", [LINHAS] + [None] * 60))
    assert "Clausula 29" in t and "2-61" in t and not is_no_text_stub(t)
    assert is_no_text_stub(extract(_pdf(tmp_path / "e.pdf", [None] * 5)))
    assert is_no_text_stub(extract(_pdf(tmp_path / "n.pdf", [[str(i)] for i in range(60)])))


def test_pdf_dividido_traz_o_numero_real_e_as_paginas_sem_texto(tmp_path):
    p = _pdf(tmp_path / "m.pdf", [LINHAS] + [None] * 8 + [LINHAS[:3]])
    secoes = should_split(extract(p), p, types.SimpleNamespace(split_min_chars=3000, split_max_notes=10))
    assert [t for t, _ in secoes] == ["Page 1", "Page 10"] and "2-9" in secoes[-1][1]


def test_imagem_sem_texto_lido_nao_vai_ao_modelo(v, monkeypatch):  # noqa: F811
    from PIL import Image
    monkeypatch.setattr(leitura.shutil, "which", lambda n: None)
    Image.new("RGB", (400, 400), "white").save(v.cfg.vault / "_inbox" / "foto.png")
    v.cfg.synthesis_enabled = True
    chamadas = []

    async def sintetizar(engine, sc, raw, *a):
        chamadas.append(raw)
        return "---\ntitle: x\n---\n## Summary\nReuniao com Ana\n"

    async def classificar(*a, **k):
        return "Reference"

    monkeypatch.setattr(organizer, "synthesize", sintetizar)
    monkeypatch.setattr(organizer, "classify", classificar)
    r = _manter(v)
    assert chamadas == [] and len(r["stubs"]) == 1


def test_tesseract_que_falha_diz_que_falhou(tmp_path, monkeypatch):
    monkeypatch.setattr(leitura.shutil, "which", lambda n: "/bin/tesseract")
    monkeypatch.setattr(leitura, "idiomas_disponiveis", lambda t: ["por", "eng"])
    monkeypatch.setattr(leitura.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=1, stdout="", stderr="Failed loading language 'eng'\n"))
    assert "Failed loading language" in leitura.ocr(tmp_path / "a.png")[1]


# ── sonho ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("resposta", ["", "desculpe, nao sei", '{"relation": '])
def test_sonho_com_modelo_mudo_nao_conta_como_julgamento(base, resposta):  # noqa: F811
    r = sonho_vault.sonhar_e_registrar(VaultFalso(base.cfg, ["Decisions/2026-09-02-BGE na CPU.md"]),
                                       escrever_nota=False, perguntar=lambda s, p: resposta)
    assert r["julgados"] == 0 and r["sem_resposta"] == r["pares"] == 1 and r["error"]
    assert "Em 1 pares o modelo local nao deu resposta" in sonho_vault.relatorio(r, HOJE)[1]


@pytest.mark.parametrize("citacao", ["." * 15, "a ... o ... e ... de ... a"])
def test_citacao_de_pontos_ou_pedacinhos_nao_prova_nada(citacao):
    assert not citacao_existe(citacao, "Uma nota sobre o preco e a data de entrega a combinar")


# ── passagem ─────────────────────────────────────────────────────────────────

def test_passagem_nao_vai_para_outro_repositorio_de_mesmo_nome_nem_leva_token(tmp_path):
    cfg = {"passagem_enabled": True, "passagem_path": str(tmp_path / "p.db")}
    a, b = tmp_path / "clienteA/api", tmp_path / "clienteB/api"
    for x in (a, b):
        (x / ".git").mkdir(parents=True)
    passagem_vault.criar_manual(cfg, f"deploy do cliente A com token {TOKEN}", cwd=str(a), proximos=[f"usar {TOKEN}"])
    try:
        assert passagem_vault.ao_comecar(cfg, {"session_id": "sb", "cwd": str(b)}) is None
        texto = passagem_vault.ao_comecar(cfg, {"session_id": "sa", "cwd": str(a)})
    finally:
        passagem_vault.fechar_todos()
    assert "deploy do cliente A" in texto and TOKEN not in texto


# ── proxy, livro e doctor ────────────────────────────────────────────────────

def test_quadro_sse_com_separador_unicode_continua_json():
    from delegation_core.proxy import recuperacao
    dado = {"type": "content_block_delta", "delta": {"text": "A\u2028B\u0085C"}}
    quadro = f"event: x\r\ndata: {json.dumps(dado, ensure_ascii=False)}\r\n\r\n".encode()
    assert recuperacao._dados(quadro) == ("x", dado)


def test_erro_com_mensagem_longa_e_contado(tmp_path):
    cfg = types.SimpleNamespace(livro_enabled=True, livro_path=str(tmp_path / "l.db"), vault=tmp_path)
    m = livro_mcp.LivroMiddleware(cfg)
    for n in (10, 500):
        texto = json.dumps(erros.nao_encontrado("x" * n))
        m._lancar(types.SimpleNamespace(message=types.SimpleNamespace(name="read_note", arguments={})),
                  types.SimpleNamespace(content=[types.SimpleNamespace(text=texto)]), .1, "")
    assert livro_mcp.livro(cfg).relatorio()["ferramentas"][0]["erros"] == 2


def test_doctor_ve_o_grafo_atrasado_de_subpasta_e_de_worktree(tmp_path):
    def git(d, *a):
        subprocess.run(["git", "-C", str(d), "-c", "user.name=a", "-c", "user.email=a@a", *a], check=True, capture_output=True)

    repo, wt, reg = tmp_path / "repo", tmp_path / "wt", tmp_path / "g.json"
    (repo / "src").mkdir(parents=True)
    git(repo, "init")
    (repo / "src/a.py").write_text("x")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "x")
    git(repo, "worktree", "add", str(wt), "-b", "z")
    (tmp_path / "solta").mkdir()
    cfg = types.SimpleNamespace(graphs_registry_path=reg)
    for pasta, espera in ((repo, "warn"), (repo / "src", "warn"), (wt, "warn"), (tmp_path / "solta", "ok")):
        reg.write_text(json.dumps({"g": {"source_path": str(pasta), "built_at": "2020-01-01T00:00:00"}}))
        assert doctor.check_grafo_desatualizado(cfg)["status"] == espera, pasta


def test_registro_de_grafos_malformado_nao_derruba_o_doctor(v, tmp_path):  # noqa: F811
    v.cfg.graphs_registry_path.parent.mkdir(parents=True, exist_ok=True)
    for ruim in ("null", '["a"]', '{"a": "b"}'):
        v.cfg.graphs_registry_path.write_text(ruim)
        assert len(doctor.run_all(v.cfg)["checks"]) > 15


# ── painel ───────────────────────────────────────────────────────────────────

def _funcao(fonte, nome):
    i = fonte.index(f"async function {nome}(")
    return fonte[i:fonte.index("\n}\n", i) + 3]


@pytest.mark.skipif(not shutil.which("node"), reason="node nao esta instalado")
def test_painel_nao_mistura_nota_nem_perde_a_lista(tmp_path):
    fonte = (RAIZ / "dashboard/src/main.js").read_text(encoding="utf-8")
    js = """
const mudo = () => new Proxy(function () {}, { get: (t, k) => k === "querySelectorAll" ? () => [] : t[k] ?? mudo(), set: (t, k, v) => { t[k] = v; return true; } });
const nos = {}; const document = { getElementById: (i) => (nos[i] ??= { classList: { add() {}, remove() {} }, querySelectorAll: () => [] }), querySelectorAll: () => [] };
let editing = false, currentNotePath, currentNoteContent, currentNoteHash, noteChangedSinceOpened, currentListing;
const notesByDir = new Map(), NOTES_PAGE = 200;
const paneState = () => "", renderMarkdown = (x) => x, renderNoteLinks = () => {}, activateTab = () => {}, renderExplorer = () => {},
  setEditChrome = () => {}, parseFrontmatterHTML = () => "", escapeHtml = (x) => x;
let apiGet;
""" + _funcao(fonte, "loadNotes") + _funcao(fonte, "selectNote") + """
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
apiGet = async (u) => { const a = u.includes("A.md"); await esperar(a ? 40 : 5); return { title: a ? "A" : "B", content: a ? "A" : "B", hash: a ? "ha" : "hb" }; };
await Promise.all([selectNote("A.md"), selectNote("B.md")]);
const nota = [nos["note-view-title"].textContent, currentNotePath, currentNoteHash];
apiGet = async () => ({ total: 400, offset: 0, notes: [{ path: "x" }], has_more: true });
await loadNotes("R");
apiGet = async () => { throw new Error("HTTP 500"); };
await loadNotes("R", 200, true); await loadNotes("S");
console.log(JSON.stringify({ nota, r: notesByDir.get("R"), s: notesByDir.get("S") }));
"""
    arq = tmp_path / "t.mjs"
    arq.write_text(js, encoding="utf-8")
    saida = subprocess.run(["node", str(arq)], capture_output=True, text=True, timeout=60)
    assert saida.returncode == 0, saida.stderr
    r = json.loads(saida.stdout)
    assert r["nota"] == ["B", "B.md", "hb"]
    assert len(r["r"]["notes"]) == 1 and r["r"]["has_more"] and "HTTP 500" in r["r"]["error"]
    assert r["s"]["failed"] and re.search("HTTP 500", r["s"]["error"])
