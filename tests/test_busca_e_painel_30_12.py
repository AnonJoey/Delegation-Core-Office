"""Busca, ask_vault, renomeacao, conversao e painel: respostas erradas dadas como certas (varredura de 30/12/2026)."""
import asyncio
import json
import os
import urllib.error
import urllib.request

import pytest

from delegation_core import (
    busca_hibrida, dashboard_api, extractor, feedback_busca, historico_vault, ingest, markitdown, server,
)
from delegation_core.engine import DelegationEngine
from delegation_core.resposta import Fonte, janela
from delegation_core.resposta.responder import conferir
from delegation_core.tracker import ProcessTracker
from tests.test_ingestao_30_12 import v  # noqa: F401

TOKEN = "ghp_" + "a1B2" * 9
sem_permissao = pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                                   reason="precisa de chmod que valha para quem roda")


@pytest.fixture
def srv(v, monkeypatch):  # noqa: F811
    busca_hibrida._estado.update(indice=None, sincronizado_em=0.0, reordenador=None, indice_externo=None,
                                 externo_sincronizado_em=0.0, externo_sincronizando=False)
    historico_vault._INSTANCIAS.clear()
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", DelegationEngine(v.cfg))
    v.cfg.busca_reordenar = False
    return server


def _nota(v, rel, texto, enc="utf-8"):
    p = v.cfg.vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.encode(enc))
    return p


def _buscar(q, **k):
    return json.loads(asyncio.run(server.search_vault(q, **k)))


def _perguntar(q, monkeypatch, citacao, **k):
    vistos = []

    def modelo(sistema, prompt):
        vistos.append(prompt)
        return json.dumps({"found": True, "claims": [{"text": "resposta", "source": 1, "quote": citacao}]})

    monkeypatch.setattr(server.sonho_vault, "perguntar_local", lambda *a, **kw: modelo)
    return json.loads(asyncio.run(server.ask_vault(q, **k))), vistos


# ── ask_vault ────────────────────────────────────────────────────────────────

def test_ask_vault_responde_com_a_fila_do_modelo_ocupada(v, srv, monkeypatch):
    _nota(v, "Reference/porta.md", "---\ntitle: Porta\n---\nA porta do servidor de teste e 8123 desde ontem.\n")
    v.reindex_vault()
    v.cfg.engine_mode = "local"
    monkeypatch.setattr(server, "_local_model_queue_stats", lambda: {"running": 9, "waiting": 1})
    r, _ = _perguntar("qual a porta do servidor", monkeypatch, "A porta do servidor de teste e 8123")
    assert r["found"] and r["sources"] == ["Reference/porta.md"]


def test_ask_vault_le_o_texto_do_docx_e_nao_os_bytes(v, srv, monkeypatch, tmp_path):
    import docx
    d = docx.Document()
    for i in range(12):
        d.add_paragraph(f"Clausula {i}: o prazo do contrato Nortex termina em 31 de marco de 2027 conforme aditivo.")
    (tmp_path / "docs").mkdir()
    d.save(tmp_path / "docs" / "c.docx")
    ingest.IngestManager(v).ingest(str(tmp_path / "docs"))
    r, vistos = _perguntar("prazo do contrato Nortex", monkeypatch, "termina em 31 de marco de 2027", scope="external")
    assert r["found"] and "PK\x03" not in vistos[0]


@pytest.mark.parametrize("citacao,vale", [
    ("5 de dezembro de 2026", False), ("valor total aprovado foi 12", False), ("aprovado foi 120 mil reais", True),
    ("500 reais em caixa", False), ("Vence em 15 de dezembro", True), ("ence em 15 de dezembro", False)])
def test_citacao_nao_corta_numero_nem_palavra(citacao, vale):
    fonte = Fonte("n", "Vence em 15 de dezembro de 2026. O valor total aprovado foi 120 mil reais, com saldo de 1.500 reais "
                       "em caixa e saldo de 500,75 reais em conta.")
    ok, _ = conferir([{"text": "x", "source": 1, "quote": citacao}], [fonte])
    assert bool(ok) is vale


def test_janela_acha_termo_com_sublinhado():
    assert "embed_device" in janela("abertura qualquer. " * 200 + "\nembed_device: cpu\n", ["embed_device"])


# ── search_vault ─────────────────────────────────────────────────────────────

def test_filtro_de_data_acha_a_nota_atras_de_muitas_fora_da_faixa(v, srv):
    for i in range(130):
        _nota(v, f"Reference/2026-12-{i % 28 + 1:02d}-orc{i}.md", f"---\ntitle: orc{i}\n---\norcamento\n")
    _nota(v, "Reference/2026-01-05-antiga.md",
          "---\ntitle: antiga\n---\n" + "texto de apoio sobre orcamento e varios outros assuntos do mes. " * 10)
    v.reindex_vault()
    r = _buscar("orcamento", since="2026-01-01", until="2026-01-31")
    assert [h["path"] for h in r["sources"]] == ["Reference/2026-01-05-antiga.md"]


@sem_permissao
def test_nota_ilegivel_nao_para_a_busca_por_palavras(v, srv):
    for i in range(4):
        _nota(v, f"Reference/n{i}.md", f"---\ntitle: N{i}\n---\npalavra{i}xyz unica\n")
    v.reindex_vault()
    p = v.cfg.vault / "Reference/n1.md"
    p.chmod(0)
    try:
        hits, modo = busca_hibrida.buscar_com_modo(v, "palavra3xyz", reordenar=False)
    finally:
        p.chmod(0o644)
    # Pelo indice de palavras: a ordem final desempata pela densa, que com o duble do modelo segue a ordem do disco.
    palavras = busca_hibrida._estado["indice"]
    assert modo == "hybrid" and hits and palavras.buscar("palavra3xyz")[0][0] == "Reference/n3.md"
    busca_hibrida._estado["sincronizado_em"] = 0.0
    busca_hibrida.buscar_com_modo(v, "palavra1xyz", reordenar=False)
    assert palavras.buscar("palavra1xyz")[0][0] == "Reference/n1.md"


def test_acerto_so_lexico_traz_cliente_subtipo_e_acento(v, srv):
    _nota(v, "Sessions/2026-12-01-transcript-x.md",
          "---\ntitle: T\ntype: session-transcript\nclient: Acme\n---\nzebrafoo bruto\n")
    _nota(v, "Reference/r.md", "---\ntitle: Reunião\n---\nA reunião de orçamento\n", "cp1252")
    v.reindex_vault()
    v.cfg.search_threshold = 2.0
    h = busca_hibrida.buscar_com_modo(v, "zebrafoo", reordenar=False)[0][0]
    assert (h["client"], h["subkind"]) == ("acme", "transcript")
    assert "orçamento" in busca_hibrida.buscar_com_modo(v, "reunião orçamento", reordenar=False)[0][0]["snippet"]


def test_find_similar_mostra_a_falha_do_indice(v, srv, monkeypatch):
    _nota(v, "Reference/a.md", "aaa bbb\n")
    v.reindex_vault()

    def cai(**k):
        raise RuntimeError("Error finding id")

    monkeypatch.setattr(v.collection, "query", cai, raising=False)
    assert "Error finding id" in server.vault_find_similar("a")


def test_find_notes_acha_pelo_titulo_com_barra_e_dois_pontos(v, srv):
    titulo = "Contrato A/B: revisao do prazo"
    json.loads(server.write_note("Reference", titulo, "## x\ntexto"))
    assert json.loads(server.vault_find_notes(titulo))["count"] == 1


def test_pasta_dentro_de_pasta_nao_torna_a_nota_ambigua(v, srv):
    v.cfg.vault_folders = ["Reference", "Reference/clients"]
    _nota(v, "Reference/clients/acordo-nortex.md", "texto do acordo\n")
    assert "texto do acordo" in server.read_note("acordo")


# ── renomear e saude ─────────────────────────────────────────────────────────

def test_renomear_repoe_link_sem_data_em_tabela_e_na_raiz(v, srv):
    _nota(v, "Reference/2026-08-22-Diag.md", "---\ntitle: Diag\n---\nx\n")
    b = _nota(v, "Reference/b.md", "veja [[Diag]] e [[Diag#A|rotulo]]\n")
    c = _nota(v, "Reference/c.md", "| [[2026-08-22-Diag\\|diag]] | y |\n")
    m = _nota(v, "MEMORY.md", "[[2026-08-22-Diag]]\n")
    guardado = _nota(v, "_processed/orig.md", "[[Diag]]\n")
    v.reindex_vault()
    r = json.loads(server.vault_rename_note("Reference/2026-08-22-Diag.md", "Laudo"))
    assert r["links_rewritten"] == 3, r
    assert b.read_text() == "veja [[2026-08-22-Laudo]] e [[2026-08-22-Laudo#A|rotulo]]\n"
    assert c.read_text() == "| [[2026-08-22-Laudo\\|diag]] | y |\n" and m.read_text() == "[[2026-08-22-Laudo]]\n"
    assert guardado.read_text() == "[[Diag]]\n"
    assert "MEMORY.md" not in {m["path"] for m in v.collection.get(include=["metadatas"])["metadatas"]}


def test_renomear_nao_toma_o_link_curto_de_outra_nota(v, srv):
    _nota(v, "Reference/2026-08-22-Diag.md", "x\n")
    _nota(v, "Reference/Diag.md", "outra\n")
    b = _nota(v, "Reference/b.md", "[[Diag]]\n")
    server.vault_rename_note("Reference/2026-08-22-Diag.md", "Laudo")
    assert b.read_text() == "[[Diag]]\n"


def test_nota_citada_pelo_alias_ou_sem_a_data_nao_e_orfa(v, srv):
    _nota(v, "Reference/a.md", "---\ntitle: A\naliases: [Command Center]\n---\nx\n")
    _nota(v, "Reference/2026-01-01-d.md", "x\n")
    _nota(v, "Reference/b.md", "[[Command Center]] [[d]]\n")
    assert [o["stem"] for o in v.health_detail()["orphan_items"]] == ["b"]


# ── conversao ────────────────────────────────────────────────────────────────

def test_planilha_e_slide_nao_perdem_colunas_tabela_nem_grupo(tmp_path):
    import openpyxl
    import pptx
    from pptx.util import Inches
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("s")
    for linha in (["Relatorio"], ["cliente", "valor", "prazo"], ["Acme", "100", "maio"]):
        ws.append(linha)
    wb.save(tmp_path / "a.xlsx")
    assert "| Acme | 100 | maio |" in markitdown.convert_document(tmp_path / "a.xlsx")
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "Proposta comercial de manutencao predial para o ano que vem. " * 6
    t = s.shapes.add_table(1, 2, 0, 0, Inches(3), Inches(1)).table
    t.cell(0, 0).text, t.cell(0, 1).text = "PRECO", "900"
    s.shapes.add_group_shape().shapes.add_textbox(0, 0, 9, 9).text_frame.text = "EMGRUPO"
    p.save(tmp_path / "a.pptx")
    for texto in (markitdown.convert_document(tmp_path / "a.pptx"), extractor.extract(tmp_path / "a.pptx")):
        assert "PRECO | 900" in texto and "EMGRUPO" in texto


def test_linha_sem_voto_nao_derruba_o_relatorio(v):
    feedback_busca.votar("q", "Reference/a.md", 1)
    with feedback_busca._arquivo().open("a") as f:
        f.write('{"when": "2027-01-01", "query": "x"}\n')
    assert feedback_busca.relatorio()["useful"] == 1


# ── painel ───────────────────────────────────────────────────────────────────

@pytest.fixture
def pedir(v, srv, tmp_path):
    s = dashboard_api.serve_in_process(v.cfg, v, ProcessTracker(tmp_path / "p.json"))

    def req(rota, dados=None):
        r = urllib.request.Request(
            f"http://127.0.0.1:{s.server_address[1]}{rota}",
            data=json.dumps(dados).encode() if dados is not None else None,
            headers={"Authorization": f"Bearer {dashboard_api._token}", "Content-Type": "application/json"})
        try:
            return 200, json.load(urllib.request.urlopen(r))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    yield req
    s.shutdown()
    s.server_close()


def test_salvar_no_painel_nao_poe_segredo_nem_arquivo_de_fora_no_historico(v, pedir, tmp_path):
    _nota(v, "Reference/a.md", "um\n")
    assert pedir("/api/vault/note/save", {"path": "Reference/a.md", "content": f"dois {TOKEN}\n"})[0] == 200
    estado, corpo = pedir("/api/vault/note/diff?path=Reference/a.md")
    assert estado == 200 and "dois" in json.dumps(corpo) and TOKEN not in json.dumps(corpo)
    fora = tmp_path / "fora.txt"
    for texto in ("um", "dois"):
        fora.write_text(f"segredo {texto}\n")
        assert pedir("/api/vault/note/save", {"path": str(fora), "content": "z"})[0] == 400
    assert historico_vault.abrir(v.cfg).versoes(str(fora)) == []


def test_painel_abre_nota_em_cp1252_e_conta_notas_de_mesmo_nome(v, pedir):
    _nota(v, "Reference/w.md", "reunião\n", "cp1252")
    assert pedir("/api/vault/note?path=Reference/w.md")[1]["content"] == "reunião\n"
    _nota(v, "Reference/x/README.md", "[[w]]")
    _nota(v, "Reference/y/README.md", "[[w]]")
    assert pedir("/api/vault/graph")[1]["total_nodes"] == 3


def test_painel_desliga_com_o_texto_false(v, pedir, monkeypatch):
    from delegation_core.config import Config
    monkeypatch.setattr(Config, "save", lambda self: None)
    monkeypatch.setattr(Config, "save_changed", lambda self, *a, **k: None)
    assert pedir("/api/config/update", {"synthesis_enabled": "false"})[1]["config"]["synthesis_enabled"] is False
