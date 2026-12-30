"""Defeitos de 30/12/2026 na memoria do adaptador, na fila local, no dag_run, na conversao e ingestao, na CLI e no boletim."""

import json
import os
import subprocess
import time
import unicodedata
from types import SimpleNamespace as N

import pytest

from delegation_core import (
    adaptador_paperclip as ap,
    boletim,
    cli,
    codigo_vault as cv,
    config,
    extractor,
    graphbridge as gb,
    ingest,
    linker,
    localqueue as q,
    markitdown,
    memoria,
    merger,
    server,
    standup,
    vault as vault_mod,
)
from delegation_core.config import Config
from delegation_core.dag_runner import DAGRunner
from delegation_core.ingest import IngestManager
from delegation_core.vault import VaultManager

E = {"companyId": "acme"}
TOK = "ghp_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dE3fG5"
T = "O faturamento SIGILOSO de novembro fechou em 120 mil reais com margem de 32 por cento.\n"
B = "O faturamento de novembro fechou em 120 mil reais com margem de 32 por cento segundo a planilha do contador."
so_posix = pytest.mark.skipif(os.name == "nt", reason="linha de shell")


@pytest.fixture
def v(tmp_path, monkeypatch):
    from tests.test_indice_sqlite_vault import _Embedder

    raiz = tmp_path / "vault"
    for d in ("Reference", "Sessions", "_inbox"):
        (raiz / d).mkdir(parents=True)
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "conf")
    monkeypatch.setattr(ingest, "_REGISTRY_FILE", tmp_path / "registro.json")
    return VaultManager(
        Config(
            vault_path=str(raiz),
            vault_folders=["Reference", "Sessions"],
            index_backend="sqlite",
            embed_device="cpu",
            engine_mode="agent",
            search_threshold=0.0,
        )
    )


@pytest.fixture
def fila(tmp_path, monkeypatch):
    monkeypatch.setattr(q, "STORE_PATH", tmp_path / "local_tasks.json")
    monkeypatch.setattr(q, "_cache", None)


# ── adaptador do Paperclip ────────────────────


def test_token_nao_fica_no_nome_do_arquivo(v):
    r = ap.capture(v, E, None, {"text": TOK + " e o token do deploy"})
    rel = r["records"][0]["providerRecordId"]
    assert TOK not in rel and TOK not in (v.cfg.vault / rel).read_text(encoding="utf-8")


def test_token_no_resumo_nao_vai_para_titulo_do_indice(v):
    ap.upsert_records(v, E, [{"text": "nota", "summary": "chave " + TOK}])
    metas = v.collection.get(include=["metadatas"])["metadatas"]
    assert TOK not in json.dumps(metas)


def test_nota_cp1252_nao_derruba_list_nem_query(v):
    r = ap.capture(v, E, None, {"text": "primeira"})
    ap.capture(v, E, None, {"text": "segunda"})
    p = v.cfg.vault / r["records"][0]["providerRecordId"]
    p.write_bytes(p.read_text(encoding="utf-8").replace("primeira", "reunião").encode("cp1252"))
    assert len(ap.list_records(v, E)["items"]) == 2


def test_link_quebrado_nao_derruba_list(v):
    r = ap.capture(v, E, None, {"text": "primeira"})
    p = v.cfg.vault / r["records"][0]["providerRecordId"]
    try:
        os.symlink("nada", p.parent / ".#x.md")
    except OSError:
        pytest.skip("sem atalho simbolico aqui")
    assert len(ap.list_records(v, E)["items"]) == 1


def test_bom_nao_esconde_registro(v):
    r = ap.capture(v, E, None, {"text": "primeira"})
    p = v.cfg.vault / r["records"][0]["providerRecordId"]
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    assert len(ap.list_records(v, E)["items"]) == 1


def test_u2028_no_metadado(v):
    ap.capture(v, E, None, {"text": "a", "metadata": {"tema": "deploy", "titulo": "linha\u2028outra"}})
    ap.capture(v, E, None, {"text": "b", "metadata": {"tema": "deploy"}})
    r = ap.list_records(v, E, metadata_filter={"tema": "deploy"})
    assert len(r["items"]) == 2


def test_upsert_que_falha_no_meio_nao_grava_metade(v):
    with pytest.raises(ap.ErroDeEscopo):
        ap.upsert_records(v, E, [{"text": "um"}, {"text": ""}])
    assert ap.list_records(v, E)["items"] == []


def test_upsert_de_agente_nao_esconde_registro_da_empresa(v):
    h = ap.capture(v, E, None, {"text": "deploy na 9090"})["records"][0]
    ap.upsert_records(
        v, {**E, "agentId": "a1"}, [{"text": "deploy na 9091", "metadata": {"providerRecordId": h["providerRecordId"]}}]
    )
    assert ap.get(v, h, E) is not None


def test_upsert_guarda_versao_anterior(v):
    from delegation_core.historico_vault import abrir

    h = ap.capture(v, E, None, {"text": "TEXTO ANTIGO"})["records"][0]
    p = v.cfg.vault / h["providerRecordId"]
    p.write_text(p.read_text(encoding="utf-8") + "\neditado a mao pela pessoa\n", encoding="utf-8")
    ap.upsert_records(v, E, [{"text": "novo", "metadata": {"providerRecordId": h["providerRecordId"]}}])
    hist = abrir(v.cfg)
    assert hist is not None
    vs = hist.versoes(h["providerRecordId"])
    assert vs, "sem versao"


# ── fila local ────────────────────


def test_token_coberto_no_disco(fila):
    q.submit("resuma: GITHUB_TOKEN=" + TOK)
    assert TOK not in q.STORE_PATH.read_text(encoding="utf-8")


def test_lista_nao_devolve_prompts_inteiros(fila):
    for _ in range(20):
        q.submit("texto " * 10000)
    r = server.local_task_list()
    assert len(r) < 100_000


def test_entrada_malformada_nao_descarta_a_fila(fila):
    q.submit("a")
    d = json.loads(q.STORE_PATH.read_text(encoding="utf-8"))
    d.append("rascunho")
    q.STORE_PATH.write_text(json.dumps(d), encoding="utf-8")
    q._cache = None
    assert len(q.list_tasks()) == 1


def test_entrada_null(fila):
    q.submit("a")
    d = json.loads(q.STORE_PATH.read_text(encoding="utf-8"))
    d.append(None)
    q.STORE_PATH.write_text(json.dumps(d), encoding="utf-8")
    q._cache = None
    assert q.claim_next()


def test_worker_sobrevive_a_entrada_null(fila):
    from delegation_core.localworker import LocalTaskWorker

    q.submit("a")
    d = json.loads(q.STORE_PATH.read_text(encoding="utf-8"))
    d.append(None)

    class E:
        cfg = None

        async def invoke(self, *a, **k):
            return "ok"

        async def aclose(self):
            pass

    w = LocalTaskWorker(E(), poll_seconds=0.02, idle_shutdown_sec=0)
    w.start()
    time.sleep(0.3)
    assert w.running
    q.STORE_PATH.write_text(json.dumps(d), encoding="utf-8")
    time.sleep(0.5)
    vivo = w.running
    w.stop()
    assert vivo


def test_resposta_e_nota_da_tarefa_vao_cobertas(fila):
    t = q.submit("a", system="use " + TOK, note="com " + TOK)
    q.claim_next()
    q.finish(t["id"], result="o token e " + TOK)
    assert TOK not in q.STORE_PATH.read_text(encoding="utf-8")
    assert q.submit("GITHUB_TOKEN=" + TOK, cfg=N(redigir_segredos=False))["prompt"].endswith(TOK)


def test_arquivo_com_entrada_malformada_fica_guardado(fila):
    q.submit("a")
    original = json.dumps([*json.loads(q.STORE_PATH.read_text(encoding="utf-8")), "rascunho da pessoa"])
    q.STORE_PATH.write_text(original, encoding="utf-8")
    q._cache = None
    q.submit("b")
    assert len(q.list_tasks()) == 2
    assert q.STORE_PATH.with_suffix(".json.corrupt").read_text(encoding="utf-8") == original


# ── dag_run ────────────────────


def _r(tmp_path, y):
    r = DAGRunner(tmp_path / "d.db")
    return r, r.execute_workflow(r.parse_yaml(y))


@so_posix
def test_command_true_do_yaml_nao_deixa_rodada_presa(tmp_path):
    r = DAGRunner(tmp_path / "d.db")
    y = f"name: x\nsteps:\n  - id: a\n    command: touch {tmp_path}/fez\n  - id: b\n    command: true\n    depends_on: [a]\n"
    with pytest.raises(ValueError, match="command"):
        r.execute_workflow(r.parse_yaml(y))
    assert r.list_recent_runs() == []


@so_posix
def test_command_lista_nao_perde_argumentos(tmp_path):
    y = f"name: x\nsteps:\n  - id: a\n    command: [touch, {tmp_path}/fez]\n  - id: b\n    command: [echo, oi]\n"
    r, i = _r(tmp_path, y)
    st = r.get_run_status(i)
    b = [s for s in st["steps"] if s["step_id"] == "b"][0]
    assert not (b["status"] == "success" and "oi" not in b["output"])


@so_posix
def test_depends_on_texto(tmp_path):
    r, i = _r(
        tmp_path,
        "name: x\nsteps:\n  - id: build\n    command: 'true'\n  - id: t\n    command: 'true'\n    depends_on: build\n",
    )
    assert r.get_run_status(i)["run"]["status"] == "success"


@so_posix
def test_saida_longa_guarda_o_fim(tmp_path):
    r, i = _r(tmp_path, 'name: x\nsteps:\n  - id: a\n    command: "seq 1 5000; echo ERRO-FINAL; exit 1"\n')
    assert "ERRO-FINAL" in r.get_run_status(i)["steps"][0]["output"]


@so_posix
def test_excecao_no_meio_fecha_a_rodada(tmp_path, monkeypatch):
    r = DAGRunner(tmp_path / "d.db")
    monkeypatch.setattr(r, "_run_single_step", lambda s: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        r.execute_workflow(r.parse_yaml("name: x\nsteps:\n  - id: a\n    command: ls\n"))
    rodada = r.list_recent_runs()[0]
    assert rodada["status"] == "failed" and "division" in rodada["error"]


# ── conversao ────────────────────


def test_csv_brasileiro(tmp_path):
    f = tmp_path / "v.csv"
    f.write_text("nome;valor;cidade\nAna;10,50;Recife\n", encoding="utf-8")
    s = markitdown.convert_document(f)
    assert "| Ana | 10,50 | Recife |" in s


def test_docx_texto_inserido_em_revisao(tmp_path):
    import docx
    from docx.oxml import parse_xml

    d = docx.Document()
    p = d.add_paragraph("O prazo e ")
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    p._p.append(parse_xml(f'<w:ins {ns} w:id="1" w:author="a"><w:r><w:t>30 dias</w:t></w:r></w:ins>'))
    d.add_paragraph("x" * 300)
    f = tmp_path / "c.docx"
    d.save(f)
    assert "30 dias" in markitdown.convert_document(f) and "30 dias" in extractor.extract(f)


def test_docx_controle_de_conteudo(tmp_path):
    import docx
    from docx.oxml import parse_xml

    d = docx.Document()
    d.add_paragraph("x" * 300)
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    d.element.body.insert(
        0,
        parse_xml(f"<w:sdt {ns}><w:sdtContent><w:p><w:r><w:t>Cliente Nortex</w:t></w:r></w:p></w:sdtContent></w:sdt>"),
    )
    f = tmp_path / "c.docx"
    d.save(f)
    assert "Cliente Nortex" in markitdown.convert_document(f) and "Cliente Nortex" in extractor.extract(f)


def test_docx_barra_na_celula(tmp_path):
    import docx

    d = docx.Document()
    t = d.add_table(2, 2)
    t.cell(1, 0).text = "a|b"
    t.cell(1, 1).text = "c"
    f = tmp_path / "c.docx"
    d.save(f)
    assert "a\\|b" in markitdown.convert_document(f)


def test_docx_ordem_da_tabela(tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("antes")
    d.add_table(1, 1).cell(0, 0).text = "TABELA"
    d.add_paragraph("depois")
    f = tmp_path / "c.docx"
    d.save(f)
    s = markitdown.convert_document(f)
    assert s.index("TABELA") < s.index("depois")


@pytest.mark.parametrize("m", ["conv", "ext"])
def test_xlsx_com_aba_de_grafico(tmp_path, m):
    import openpyxl
    from openpyxl.chart import BarChart, Reference

    w = openpyxl.Workbook()
    s = w.active
    for i in range(60):
        s.append(["linha", i, "texto"])
    c = w.create_chartsheet("Grafico")
    b = BarChart()
    b.add_data(Reference(s, min_col=2, min_row=1, max_row=60))
    c.add_chart(b)
    f = tmp_path / "p.xlsx"
    w.save(f)
    assert "linha" in (markitdown.convert_document(f) if m == "conv" else extractor.extract(f))


def test_pdf_sem_texto_avisa(tmp_path):
    import pypdf

    w = pypdf.PdfWriter()
    w.add_blank_page(200, 200)
    f = tmp_path / "scan.pdf"
    w.write(str(f))
    r = json.loads(server.convert_to_markdown(str(f)))
    assert r.get("status") != "ok" or "no text" in r["markdown"].lower() or "sem texto" in r["markdown"].lower()


def test_csv_campo_grande(tmp_path):
    f = tmp_path / "v.csv"
    f.write_text("a,b\n" + "x" * 140000 + ",2\n", encoding="utf-8")
    markitdown.convert_document(f)


@pytest.mark.parametrize(
    "texto,sep",
    [
        ("a,b\n1,2\n", ","),
        ("Relatorio de vendas\nn;v\nx;1,5\ny;2,5\n", ";"),
        ('a,b\n"x; y; z",1\n', ","),
        ("a\tb\n1\t2\n", "\t"),
        ("so uma coluna\n", ","),
        ("", ","),
    ],
)
def test_separador_do_csv(texto, sep):
    assert markitdown.separador_do_csv(texto) == sep


def test_docx_nao_traz_o_texto_apagado_em_revisao(tmp_path):
    import docx
    from docx.oxml import parse_xml

    d = docx.Document()
    p = d.add_paragraph("O prazo e 30 dias")
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    p._p.append(parse_xml(f"<w:del {ns}><w:r><w:delText>60 dias</w:delText></w:r></w:del>"))
    p.add_run("\tfim")
    f = tmp_path / "c.docx"
    d.save(f)
    assert "O prazo e 30 dias\tfim" in markitdown.convert_document(f)


# ── ingestao ────────────────────


def docs(v):
    return "\n".join(v.collection.get(include=["documents"])["documents"] or [])


def test_arquivo_esvaziado_sai_da_busca(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    f = d / "a.txt"
    f.write_text(T, encoding="utf-8")
    (d / "b.txt").write_text("outro texto qualquer", encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(d))
    assert "SIGILOSO" in docs(v)
    f.write_text("", encoding="utf-8")
    m.ingest(str(d))
    assert "SIGILOSO" not in docs(v)


@pytest.mark.parametrize("force", [False, True])
def test_padrao_de_exclusao_novo_avisa_do_que_segue_na_busca(v, tmp_path, force):
    d = tmp_path / "docs"
    (d / "privado").mkdir(parents=True)
    (d / "privado" / "a.txt").write_text(T, encoding="utf-8")
    (d / "b.txt").write_text("outro", encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(d))
    for _ in range(2):  # o aviso continua nas rodadas seguintes, tambem depois de uma com force
        r = m.ingest(str(d), exclude=["privado"], force=force)
        assert r["excluded_still_searchable_files"] == [str(d / "privado" / "a.txt")]
    m.forget(str(d / "privado"))
    assert "SIGILOSO" not in docs(v)
    assert "excluded_still_searchable" not in m.ingest(str(d), exclude=["privado"])


def test_arquivo_esvaziado_volta_quando_o_texto_volta(v, tmp_path):
    f = tmp_path / "docs" / "a.txt"
    f.parent.mkdir()
    m = IngestManager(v)
    for texto in (T, "", T):
        f.write_text(texto, encoding="utf-8")
        m.ingest(str(f.parent))
    assert "SIGILOSO" in docs(v)


def test_renomeado_com_copia(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.txt").write_text(T * 5, encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(d))
    os.rename(d / "a.txt", d / "b.txt")
    m.ingest(str(d))
    m.forget(str(d / "a.txt"))
    m.ingest(str(d))
    assert "SIGILOSO" in docs(v)


def test_pasta_movida(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.txt").write_text(T, encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(d))
    os.rename(d, tmp_path / "novo")
    m.ingest(str(tmp_path / "novo"))
    m.forget(str(d))
    assert docs(v).count("SIGILOSO") == 1 and m.status()["count"] == 1


def test_csv_acima_de_500_linhas_avisa(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "vendas.csv").write_text("nome,valor\n" + "".join(f"cliente{i},{i}\n" for i in range(800)), encoding="utf-8")
    r = IngestManager(v).ingest(str(d))
    assert "cliente700" in docs(v) or "trunc" in str(r).lower()


def test_status_apos_apagado_e_force(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.txt").write_text(T, encoding="utf-8")
    (d / "b.txt").write_text("x y z", encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(d))
    (d / "a.txt").unlink()
    m.ingest(str(d), force=True)
    assert m.status()["missing_file_count"] == 1


# ── links ────────────────────


def _par(v, dados):
    r = v.cfg.vault / "Reference"
    (r / "alvo.md").write_text("# Alvo\n\n" + B + "\n", encoding="utf-8")
    (r / "minha.md").write_bytes(dados)
    v.reindex_vault()
    return r / "minha.md"


def test_relink_nao_troca_byte_invalido(v):
    dados = ("# Nota de reunião, ação e decisão\n\n" + B + "\n").encode() + b"valor \x93citado\x94 fim\n"
    f = _par(v, dados)
    linker.relink_folder(v, "Reference", min_similarity=0.0)
    assert b"\xef\xbf\xbd" not in f.read_bytes()


def test_relink_nota_utf16(v):
    dados = ("# Nota de reunião\r\n\r\n" + B + "\r\n").encode("utf-16")
    f = _par(v, dados)
    linker.relink_folder(v, "Reference", min_similarity=0.0)
    if f.read_bytes() == dados:
        return
    assert "reunião" in f.read_text(encoding="utf-8")


def test_backlink_nota_byte_invalido(v):
    dados = ("# Nota de reunião, ação e decisão\n\n" + B + "\n").encode() + b"valor \x93citado\x94 fim\n"
    f = _par(v, dados)
    linker.inject_backlinks(v, "alvo", ["Reference/minha.md"])
    assert b"\xef\xbf\xbd" not in f.read_bytes()


def test_merge_nota_byte_invalido(v):
    dados = ("# Nota de reunião, ação e decisão\n\n" + B + "\n").encode() + b"valor \x93citado\x94 fim\n"
    f = _par(v, dados)
    hits = [{"path": "Reference/minha.md", "similarity": 0.99, "title": "x"}]
    assert merger.try_merge(v, hits, B, B, "Reference", "c.txt", "2026-12-30")[0] is False
    assert f.read_bytes() == dados


def test_relink_da_raiz_nao_mexe_na_lixeira(v):
    _par(v, ("# Minha\n\n" + B + "\n").encode())
    memoria.esquecer(v, "Reference/minha.md")
    lx = next((v.cfg.vault / ".lixeira").rglob("*.md"))
    antes = lx.read_bytes()
    linker.relink_folder(v, ".", min_similarity=0.0)
    paths = {m["path"] for m in v.collection.get(include=["metadatas"])["metadatas"]}
    assert lx.read_bytes() == antes and not any(".lixeira" in p for p in paths)


def test_item_com_continuacao(v):
    c = "# A\n\n## Related\n- [[x]]\n  comentario sobre x\n"
    s = linker.add_related_links(c, ["- [[y]]"])
    assert "- [[x]]\n  comentario sobre x" in s


def test_update_note_utf16(v):
    f = _par(v, ("# Nota de reunião\r\n\r\n" + B + "\r\n").encode("utf-16"))
    r = v.update_note("minha", "texto novo")
    assert "error" in r or "reunião" in f.read_text(encoding="utf-8")


# ── CLI ────────────────────


@pytest.fixture
def cfg(v, monkeypatch):
    monkeypatch.setattr(config.Config, "load", classmethod(lambda c: v.cfg))
    monkeypatch.setattr(config.Config, "is_configured", lambda s: True)
    monkeypatch.setenv("COLUMNS", "300")
    return v.cfg


def _busca(monkeypatch, titulo, trecho):
    monkeypatch.setattr(
        cli,
        "_delegate",
        lambda *a: {"sources": [{"title": titulo, "similarity": 0.9, "path": "Reference/a.md", "snippet": trecho}]},
    )
    cli.cmd_search(N(query="x", limit=3))


def test_search_com_colchete_de_caminho(cfg, monkeypatch, capsys):
    _busca(monkeypatch, "Config", "o arquivo [/etc/hosts] foi trocado")
    assert "[/etc/hosts]" in capsys.readouterr().out


def test_search_mostra_colchetes(cfg, monkeypatch, capsys):
    _busca(monkeypatch, "[urgente] Boleto", "- [x] pagar; ver [[nota]]")
    s = capsys.readouterr().out
    assert "[urgente]" in s and "[x]" in s and "[[nota]]" in s


def test_graph_affected_mostra_a_relacao(cfg, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_graph_config", lambda: cfg)
    monkeypatch.setattr(gb, "get_affected", lambda *a, **k: {"report": "- f() [calls] a.py:L1"})
    cli.cmd_graph_affected(N(name="g", query="x", depth=2))
    s = capsys.readouterr().out
    assert "[calls]" in s


def test_note_read_cp1252(v, cfg, capsys):
    (cfg.vault / "Reference" / "velha.md").write_bytes("# Reunião\n".encode("cp1252"))
    cli.cmd_note_read(N(name="velha"))
    assert "Reunião" in capsys.readouterr().out


def test_note_read_mostra_o_texto_da_nota(v, cfg, capsys):
    (cfg.vault / "Reference" / "n.md").write_text("- [x] feito\nver [[outra]] em [/etc/hosts]\n", encoding="utf-8")
    cli.cmd_note_read(N(name="n"))
    s = capsys.readouterr().out
    assert "[x]" in s and "[[outra]]" in s


def test_nota_esquecida_nao_volta_a_busca_depois_do_relink(v):
    r = v.cfg.vault / "Reference"
    for n in ("alvo", "minha"):
        (r / f"{n}.md").write_text(f"# {n}\n\n{B}\n", encoding="utf-8")
    v.reindex_vault()
    memoria.esquecer(v, "Reference/minha.md")
    f = lambda: [h["path"] for h in v.search(B, limit=10, scope="notes")]
    assert not any("lixeira" in p for p in f())
    linker.relink_folder(v, ".", min_similarity=0.0)
    assert not any("lixeira" in p for p in f())


# ── boletim e standup ────────────────────


def _cfg(tmp_path):
    (tmp_path / "v" / "Reference").mkdir(parents=True)
    return N(vault=tmp_path / "v", vault_folders=["Reference"], historico_enabled=False, sonho_enabled=False)


def test_data_ilegivel_na_agenda(tmp_path):
    (tmp_path / "agenda.json").write_text(json.dumps({"vigia": {"ultima_execucao": "ontem"}}), encoding="utf-8")
    boletim.coletar(_cfg(tmp_path), tmp_path, time.time() - 9e4)


def test_entrada_que_nao_e_objeto_na_agenda(tmp_path):
    (tmp_path / "agenda.json").write_text(json.dumps({"vigia": "x"}), encoding="utf-8")
    boletim.coletar(_cfg(tmp_path), tmp_path, time.time() - 9e4)


def test_historico_que_falha_aparece(tmp_path, monkeypatch):
    from delegation_core import historico_vault

    class H:
        def mudancas_desde(self, *a, **k):
            raise OSError("database disk image is malformed")

    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: H())
    f = boletim.coletar(_cfg(tmp_path), tmp_path, time.time() - 9e4)
    f["alertas_abertos"] = [{"severidade": "alta", "mensagem": "x"}]
    assert "malformed" in boletim.redigir(f, "2026-12-30")[1]


def test_projeto_com_acento_nfd(tmp_path):
    cfg = _cfg(tmp_path)
    (cfg.vault / "Reference" / unicodedata.normalize("NFD", "2026-12-30-Reunião.md")).write_text("x", encoding="utf-8")
    assert (
        standup.notas_recentes(cfg, time.time() - 60, "reunião")["created_count"]
        + standup.notas_recentes(cfg, time.time() - 60, "reunião")["modified_count"]
    )


# ── grafo ────────────────────


def _grafo(tmp_path, nos, links=(), **kw):
    d = tmp_path / "graphs" / "g"
    d.mkdir(parents=True)
    (d / "graph.json").write_text(
        json.dumps({"directed": True, "multigraph": False, "graph": {}, "nodes": nos, "links": list(links), **kw}),
        encoding="utf-8",
    )
    return N(
        graphs_dir=tmp_path / "graphs",
        vault=tmp_path / "vault",
        vault_folders=["Fixes"],
        codigo_enabled=True,
        codigo_path=str(tmp_path / "c.sqlite3"),
    )


def _n(i, l, t="code"):
    return {"id": i, "label": l, "file_type": t, "source_file": "a.py", "source_location": "L1"}


@pytest.mark.parametrize("ch", ["\x0c", "\x1b"])
def test_graphml_abre_de_volta(tmp_path, ch):
    import xml.etree.ElementTree as ET

    cfg = _grafo(
        tmp_path,
        [_n("a", "f()"), _n("b", f"nota{ch}x", "rationale")],
        [{"source": "b", "target": "a", "relation": "rationale_for"}],
    )
    r = gb.export_graph(cfg, "g", "graphml")
    ET.parse(r["path"])


def test_graphml_ids_que_so_diferem_no_controle(tmp_path):
    import networkx as nx
    from delegation_core.graph.export import to_graphml

    g = nx.Graph([("a\x01", "a\x02"), ("a\x02", "a ")])
    to_graphml(g, {}, str(tmp_path / "g.graphml"))
    h = nx.read_graphml(tmp_path / "g.graphml")
    assert h.number_of_nodes() == 3 and h.number_of_edges() == 2 and not list(nx.selfloop_edges(h))


def test_svg_com_cifrao(tmp_path):
    pytest.importorskip("matplotlib")
    cfg = _grafo(
        tmp_path,
        [_n("a", "f()"), _n("b", "Troca $HOME_ por $PATH_ no texto", "rationale")],
        [{"source": "b", "target": "a", "relation": "x"}],
    )
    r = gb.export_graph(cfg, "g", "svg")
    assert r.get("status") == "ok"


def test_affected_com_3000_chamadores(tmp_path):
    cfg = _grafo(
        tmp_path,
        [_n("a", "log()")] + [_n(f"n{i}", f"modulo.funcao_{i}()") for i in range(3000)],
        [{"source": f"n{i}", "target": "a", "relation": "calls"} for i in range(3000)],
    )
    r = json.dumps(gb.get_affected(cfg, "g", "log"))
    assert len(r) < 60000


@pytest.mark.parametrize("caso", ["acento", "noprefix"])
def test_changed_notes(tmp_path, monkeypatch, caso):
    from delegation_core import registro_grafos

    repo = tmp_path / "repo"
    repo.mkdir()
    nome = "relatório.py" if caso == "acento" else "relatorio.py"
    g = lambda *a: subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@a", *a],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    g("init")
    (repo / nome).write_text("def gerar_boleto():\n    return 1\n", encoding="utf-8")
    g("add", ".")
    g("commit", "-m", "1")
    c = g("rev-parse", "HEAD")
    if caso == "noprefix":
        g("config", "diff.noprefix", "true")
    (repo / nome).write_text("def gerar_boleto():\n    return 2\n", encoding="utf-8")
    g("commit", "-am", "2")
    cfg = _grafo(tmp_path, [{**_n("a", "gerar_boleto()"), "source_file": nome}], built_at_commit=c)
    (cfg.vault / "Fixes").mkdir(parents=True)
    (cfg.vault / "Fixes" / "n.md").write_text("Conserto em `gerar_boleto()` do arquivo.\n", encoding="utf-8")
    monkeypatch.setattr(registro_grafos, "_load_registry", lambda cfg: {"g": {"source_path": str(repo)}})
    r = cv.notas_de_codigo_mudado(cfg, "g")
    assert r["nodes_changed"] == 1 and r["notes_total"] == 1


# ── achados da revisao deste lote ─────────────


def test_pdf_escaneado_nao_e_sucesso_e_chama_o_ocr(tmp_path, monkeypatch):
    pypdf = pytest.importorskip("pypdf")
    from delegation_core.cores.multimodal import pipeline
    w = pypdf.PdfWriter()
    w.add_blank_page(width=200, height=200)
    f = tmp_path / "scan.pdf"
    w.write(str(f))
    monkeypatch.setattr(pipeline, "ocr_de_pdf", lambda *a, **k: {"status": "SUCCESS", "text": "TEXTO DO OCR"})
    assert "TEXTO DO OCR" in pipeline.MultimodalPipeline().ingest_asset(str(f))["markdown"]
    monkeypatch.setattr(pipeline, "ocr_de_pdf", lambda *a, **k: {"status": "ERROR"})
    assert pipeline.MultimodalPipeline().ingest_asset(str(f))["status"] != "SUCCESS"


@so_posix
def test_command_de_um_item_segue_linha_de_shell(tmp_path):
    r, i = _r(tmp_path, 'steps:\n  - id: a\n    command: ["echo um && echo dois"]\n')
    passo = r.get_run_status(i)["steps"][0]
    assert passo["status"] == "success" and "dois" in passo["output"]


def test_remocao_que_falha_e_tentada_de_novo(v, tmp_path, monkeypatch):
    f = tmp_path / "docs" / "a.txt"
    f.parent.mkdir()
    f.write_text(T, encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(f.parent))
    f.write_text("", encoding="utf-8")
    real = v.collection.delete

    def trava(*a, **k):
        raise RuntimeError("database is locked")
    for force in (False, True):
        monkeypatch.setattr(v.collection, "delete", trava, raising=False)
        assert any("locked" in e for e in m.ingest(str(f.parent), force=force)["errors"])
    monkeypatch.setattr(v.collection, "delete", real, raising=False)
    m.ingest(str(f.parent))
    assert "SIGILOSO" not in docs(v)


LONGO = "".join(f"{n}. No item {n} do contrato SIGILOSO o valor combinado foi de {n * 137} reais por mes.\n" for n in range(1, 40))


def test_copia_segue_na_busca_com_o_dedup_desligado(v, tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    for n in ("a.txt", "b.txt"):
        (d / n).write_text(LONGO, encoding="utf-8")
    m = IngestManager(v)
    copia, = m.ingest(str(d))["duplicate_files"]
    v.cfg.ingest_dedup_repeated_text = False
    (d / ("a.txt" if copia.endswith("b.txt") else "b.txt")).write_text("", encoding="utf-8")
    m.ingest(str(d))
    assert "SIGILOSO" in docs(v)


@pytest.mark.parametrize("so_o_arquivo", [False, True])
def test_copia_fora_da_subpasta_e_dita(v, tmp_path, so_o_arquivo):
    d = tmp_path / "docs"
    for n in ("p", "q"):
        (d / n).mkdir(parents=True)
        (d / n / "a.txt").write_text(LONGO, encoding="utf-8")
    m = IngestManager(v)
    copia, = m.ingest(str(d))["duplicate_files"]  # qual das duas e a copia depende da ordem da pasta no disco
    original = d / ("p" if copia == str(d / "q" / "a.txt") else "q") / "a.txt"
    original.write_text("", encoding="utf-8")
    r = m.ingest(str(original if so_o_arquivo else original.parent))
    assert r["waiting_for_other_sources"] == {str(d): [copia]}
    m.ingest(str(d))
    assert "SIGILOSO" in docs(v)


def test_esvaziado_ingerido_antes_pela_subpasta(v, tmp_path):
    f = tmp_path / "docs" / "sub" / "a.txt"
    f.parent.mkdir(parents=True)
    f.write_text(T, encoding="utf-8")
    m = IngestManager(v)
    m.ingest(str(f.parent))
    f.write_text("", encoding="utf-8")
    m.ingest(str(tmp_path / "docs"))
    assert "SIGILOSO" not in docs(v)


@pytest.mark.parametrize("texto,sep", [
    ("1,a;b;c\n2,d;e;f\n", ","),
    ("id,tags (a;b;c)\n1,x;y;z\n", ","),
    ("nome,obs\nAna,x; y\nBia,a, b; c\n", ","),
    ("1,5;2,5;3,5\n4,5;5,5;6,5\n", ";"),
    ('id,obs\n1,"a;b\nc;d\ne;f"\n2,"g;h\ni;j"\n', ","),
    ("nome;valor\nAna;1,50\nBia;2,75\n", ";"),
    ("A;x;Rua X, 10\nB;y;Rua Y, 20\n", ";"),
    ("Nome;Cidade, UF;Valor;Obs\nA;Recife, PE;1;k\n", ";"),
])
def test_separador_com_os_dois_no_texto(texto, sep):
    assert markitdown.separador_do_csv(texto) == sep


def _docx(tmp_path, corpo):
    docx = pytest.importorskip("docx")
    from docx.oxml import parse_xml
    d = docx.Document()
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')
    for x in corpo:
        d.element.body.insert(0, parse_xml(x.replace(">", f" {ns}>", 1)))
    d.save(str(tmp_path / "d.docx"))
    return extractor.extract(tmp_path / "d.docx"), markitdown.MarkItDown().convert(tmp_path / "d.docx")


def test_docx_celula_e_linha_em_controle(tmp_path):
    def cel(t):
        return f"<w:tc><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>"
    tabela = ("<w:tbl><w:tblPr/><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>"
              f"<w:tr>{cel('Cliente')}<w:sdt><w:sdtContent>{cel('ACME')}</w:sdtContent></w:sdt></w:tr>"
              f"<w:sdt><w:sdtContent><w:tr>{cel('Valor')}{cel('500')}</w:tr></w:sdtContent></w:sdt></w:tbl>")
    par = "<w:p><w:r><w:t>" + "Texto comprido do contrato para passar do piso de substancia. " * 4 + "</w:t></w:r></w:p>"
    ext, conv = _docx(tmp_path, [par, tabela])
    assert "Cliente | ACME" in ext and "Valor | 500" in ext
    assert "| Cliente | ACME |" in conv and "| Valor | 500 |" in conv


def test_docx_tabulacao_alternativa_e_controle_vazio(tmp_path):
    par = ('<w:p><w:r><w:t>Item</w:t><w:ptab w:relativeTo="margin" w:alignment="right" w:leader="none"/><w:t>R$ 10</w:t></w:r>'
           "<w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:t>XIS</w:t></mc:Choice><mc:Fallback><w:t>XIS</w:t>"
           "</mc:Fallback></mc:AlternateContent></w:r>"
           "<w:sdt><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent><w:r><w:t>Clique para digitar</w:t></w:r></w:sdtContent></w:sdt></w:p>")
    _, conv = _docx(tmp_path, [par])
    assert "Item\tR$ 10" in conv and conv.count("XIS") == 1 and "Clique" not in conv


def test_segunda_corrupcao_nao_apaga_a_primeira_copia(fila):
    boa = {"id": "a", "status": "queued", "prompt": "x", "run_after": None}
    for perdida in ("perdida1", "perdida2"):
        q.STORE_PATH.write_text(json.dumps([boa, {"id": 3, "prompt": perdida}]), encoding="utf-8")
        q._cache = None
        assert [t["id"] for t in q._read()] == ["a"]
    copias = " ".join(p.read_text(encoding="utf-8") for p in q.STORE_PATH.parent.glob("*.corrupt*"))
    assert "perdida1" in copias and "perdida2" in copias
    q._cache = None
    q._read()
    assert len(list(q.STORE_PATH.parent.glob("*.corrupt*"))) == 2
    for quebrado in ('[{"perdida3"', '[{"perdida4"', '[{"perdida4"'):  # JSON que nem abre
        q.STORE_PATH.write_text(quebrado, encoding="utf-8")
        q._cache = None
        assert q._read() == [] and not q.STORE_PATH.exists()
    copias = [p.read_text(encoding="utf-8") for p in q.STORE_PATH.parent.glob("*.corrupt*")]
    assert len(copias) == 4 and all(f"perdida{i}" in " ".join(copias) for i in (1, 2, 3, 4))


def test_upsert_com_metadado_que_nao_se_grava_nao_grava_nada(v):
    with pytest.raises(ap.ErroDeEscopo):
        ap.upsert_records(v, E, [{"text": "primeiro"}, {"text": "segundo", "metadata": {"a": {1, 2}}}])
    assert not [p for p in v.cfg.vault.rglob("*.md")]


def test_titulo_recuado_nao_entra_na_lista_de_links():
    t = linker.add_related_links("x\n\n## Related\n- [[a]]\n ## Outra\n texto\n", ["- [[b]]"])
    assert t.index("[[b]]") < t.index("## Outra")


def test_copia_antiga_ilegivel_nao_impede_a_nova(fila):
    q.STORE_PATH.with_suffix(".json.corrupt").mkdir(parents=True)
    q.STORE_PATH.write_text('[{"perdida"', encoding="utf-8")
    q._cache = None
    assert q._read() == []
    assert [p.read_text(encoding="utf-8") for p in q.STORE_PATH.parent.glob("*.corrupt-*")] == ['[{"perdida"']
