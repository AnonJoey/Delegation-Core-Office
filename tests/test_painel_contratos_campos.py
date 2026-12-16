"""Field-contract guards: the Office dashboard reads only fields actually returned by real HTTP handlers.

Each test hits the real `_Handler` (or `_status`) and verifies that every property read in the
corresponding `main.js` / `observatorio.js` function exists in the live response payload.
"""
from __future__ import annotations

import http.client
import json
import re
import sys
import threading
from pathlib import Path

import pytest

from delegation_core import dashboard_api
from delegation_core.config import Config
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH, TOKEN
from tests.test_ocrmypdf_cli import _pdf_sem_texto

RAIZ = Path(__file__).resolve().parents[1] / "dashboard" / "src"
MAIN = (RAIZ / "main.js").read_text(encoding="utf-8")
OBSERVATORIO = (RAIZ / "grimstone" / "observatorio.js").read_text(encoding="utf-8")


def _corpo(js: str, nome: str) -> str:
    i = js.index(f"function {nome}(")
    return js[i:js.index("\n}\n", i)]


def _status(tmp_path) -> dict:
    cfg = Config()
    cfg.vault_path = str(tmp_path)
    cfg.llama_port = 9
    return dashboard_api._status(cfg, None)


def test_campos_do_status_existem_na_resposta(tmp_path):
    chaves = set(_status(tmp_path))
    lidos = {("main.js refreshStatus", c) for c in re.findall(r"\bs\.([A-Za-z_]+)", _corpo(MAIN, "refreshStatus"))}
    lidos |= {("main.js refreshInstancia", c)
              for c in re.findall(r"\bst\?\.([A-Za-z_]+)", _corpo(MAIN, "refreshInstancia"))}
    for nome in ("atualizarHud", "carregarPainel"):
        lidos |= {(f"observatorio.js {nome}", c) for c in re.findall(r"\bs\.([A-Za-z_]+)", _corpo(OBSERVATORIO, nome))}
    assert {f for f, _ in lidos} == {"main.js refreshStatus", "main.js refreshInstancia",
                                     "observatorio.js atualizarHud", "observatorio.js carregarPainel"}
    faltam = sorted((f, c) for f, c in lidos if c not in chaves)
    assert not faltam, f"campos lidos que /api/status nao manda: {faltam}"


def test_status_manda_o_modelo_de_busca_configurado(tmp_path):
    assert _status(tmp_path)["bge_model"] == Config().bge_model


@pytest.fixture
def rota(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    from delegation_core.cores import unified_facade

    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(dashboard_api, "_cfg", Config(vault_path=str(tmp_path / "vault")))
    monkeypatch.setattr(dashboard_api, "_token", TOKEN)
    monkeypatch.setattr(unified_facade, "_GLOBAL_BRIDGE", unified_facade.UnifiedCoresBridge(str(tmp_path / "skills.db")))
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def pedir(metodo: str, caminho: str, corpo: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=30)
        cab = {**AUTH, "Content-Type": "application/json"} if corpo is not None else AUTH
        conn.request(metodo, caminho, headers=cab, body=None if corpo is None else json.dumps(corpo))
        r = conn.getresponse()
        saida = r.status, json.loads(r.read())
        conn.close()
        return saida

    yield pedir
    srv.shutdown()
    srv.server_close()


def _campos(js: str, variavel: str, *funcoes: str) -> set[str]:
    padrao = re.compile(rf"\b{re.escape(variavel)}\??\.([A-Za-z_]+)")
    return {c for f in funcoes for c in padrao.findall(_corpo(js, f))}


def test_campos_da_skill_existem_na_busca_e_no_detalhe(rota, tmp_path):
    from delegation_core.cores.agent_harness.db import get_connection, init_db

    conn = get_connection(str(tmp_path / "skills.db"))
    init_db(conn)
    conn.execute("INSERT INTO skills(source_repo, title, rel_path, category, content, char_count) VALUES (?,?,?,?,?,?)",
                 ("repo-x", "Python test helper", "skills/py.md", "testing", "Use pytest to write python tests.", 33))
    conn.commit()
    conn.close()
    st, busca = rota("GET", "/api/cores/skills?q=python&limit=40")
    assert st == 200 and busca["results"], busca
    linha = busca["results"][0]
    st, inteira = rota("GET", f"/api/cores/skill?id={linha['id']}")
    assert st == 200, inteira

    lidos = _campos(MAIN, "s", "searchSkills", "skillTrecho") | _campos(MAIN, "skill", "renderSkillDetail")
    assert {"title", "source_repo", "snippet"} <= lidos, f"o padrao da busca deixou de casar: {sorted(lidos)}"
    assert lidos <= set(linha), f"campos que a busca de skills nao manda: {sorted(lidos - set(linha))}"
    do_detalhe = _campos(MAIN, "inteira", "renderSkillDetail")
    assert do_detalhe == {"content"} and do_detalhe <= set(inteira), (do_detalhe, sorted(inteira))


def test_campos_do_sanitizer_existem_e_o_score_e_de_0_a_1(rota):
    st, res = rota("POST", "/api/cores/sanitize", {"text": "Let us delve into this tapestry and leverage synergy."})
    assert st == 200, res
    assert res["audit"]["slop_detected"]
    corpo = _corpo(MAIN, "runPromptSanitizer")
    lidos_res, lidos_audit = _campos(MAIN, "res", "runPromptSanitizer"), _campos(MAIN, "audit", "runPromptSanitizer")
    assert lidos_res and lidos_audit
    assert lidos_res <= set(res), f"campos que /api/cores/sanitize nao manda: {sorted(lidos_res - set(res))}"
    assert lidos_audit <= set(res["audit"]), f"campos que o audit nao manda: {sorted(lidos_audit - set(res['audit']))}"
    assert 0.0 <= res["score"] <= 1.0
    assert re.search(r"res\.score[^;]*\*\s*100", corpo)


def test_o_sanitizer_mostra_as_marcas_do_humanizer_que_tiram_a_nota(rota):
    st, res = rota("POST", "/api/cores/sanitize", {"text": "The report is ready. I hope this helps!"})
    assert st == 200, res
    audit = res["audit"]
    assert not audit["slop_detected"] and audit["humanizer"] and audit["total_violations"] >= 1 and res["score"] < 1
    lidos_audit = _campos(MAIN, "audit", "runPromptSanitizer")
    assert {"humanizer", "total_violations"} <= lidos_audit
    lidos_marca = _campos(MAIN, "marca", "runPromptSanitizer")
    assert {"trecho", "padrao", "secao"} <= lidos_marca
    faltam = {c for m in audit["humanizer"] for c in lidos_marca if c not in m}
    assert not faltam, f"campos que a marca do humanizer nao tem: {sorted(faltam)}"
    assert 'id="sanitizer-humanizer-chips"' in (RAIZ / "index.html").read_text(encoding="utf-8")


def test_a_conversao_mostra_o_texto_de_cada_ramo(rota, tmp_path, monkeypatch):
    import shutil
    from delegation_core.cores.multimodal.documents import ocrmypdf_cli

    (tmp_path / "a.md").write_text("# Titulo\n\nUma linha.\n", encoding="utf-8")
    _pdf_sem_texto(tmp_path / "sem_texto.pdf")
    real_which = shutil.which
    monkeypatch.setattr(ocrmypdf_cli.shutil, "which", lambda name, *a, **kw: None if name == "ocrmypdf" else real_which(name, *a, **kw))
    ramos = {}
    for nome, arquivo, conteudo in (("documento", "a.md", "markdown"),
                                    ("erro", "nao_existe.pdf", "error"),
                                    ("pdf", "sem_texto.pdf", "ocr")):
        st, res = rota("POST", "/api/cores/multimodal/convert", {"file_path": str(tmp_path / arquivo)})
        assert st == 200 and res.get(conteudo), (nome, res)
        ramos[nome] = (conteudo, res)
    lidos = _campos(MAIN, "res", "runMultimodalConvert") - {"transcription"}
    for nome, (conteudo, res) in ramos.items():
        assert conteudo in lidos, f"o texto do ramo {nome} vem em `{conteudo}`, e a tela nao le esse campo"
    todos = set().union(*(set(r) for _, r in ramos.values()))
    assert lidos <= todos, f"campos que nenhum ramo manda: {sorted(lidos - todos)}"


def _ocrmypdf_lido(rota, pdf) -> dict:
    st, res = rota("POST", "/api/cores/multimodal/convert", {"file_path": str(pdf)})
    assert st == 200 and res.get("ocr"), res
    assert "ocr" in _campos(MAIN, "res", "runMultimodalConvert")
    lidos_ocr, lidos_om = _campos(MAIN, "ocr", "runMultimodalConvert"), _campos(MAIN, "ocrmypdf", "runMultimodalConvert")
    assert {"status", "ocrmypdf"} <= lidos_ocr
    assert {"status", "message", "exit_code", "exit_name"} <= lidos_om
    assert lidos_ocr <= set(res["ocr"]), sorted(lidos_ocr - set(res["ocr"]))
    om = res["ocr"]["ocrmypdf"]
    assert lidos_om <= set(om), sorted(lidos_om - set(om))
    return om


def test_a_conversao_de_pdf_sem_texto_mostra_que_o_ocrmypdf_nao_esta_instalado(rota, tmp_path, monkeypatch):
    import shutil
    from delegation_core.cores.multimodal.documents import ocrmypdf_cli

    real_which = shutil.which
    monkeypatch.setattr(ocrmypdf_cli.shutil, "which", lambda name, *a, **kw: None if name == "ocrmypdf" else real_which(name, *a, **kw))
    om = _ocrmypdf_lido(rota, _pdf_sem_texto(tmp_path / "escaneado.pdf"))
    assert om["status"] == "NOT_INSTALLED" and om["message"], om


@pytest.mark.skipif(sys.platform == "win32", reason="CLI stub uses POSIX shebang")
def test_a_conversao_de_pdf_sem_texto_mostra_o_codigo_de_saida_do_ocrmypdf(rota, tmp_path, monkeypatch):
    import os
    from tests.test_ocrmypdf_cli import DUBLE

    pasta = tmp_path / "bin"
    pasta.mkdir()
    exe = pasta / "ocrmypdf"
    exe.write_text(DUBLE.replace("{python}", sys.executable), encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(pasta) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("DUBLE_LOG", str(tmp_path / "chamadas.jsonl"))
    monkeypatch.setenv("DUBLE_SAIDA", "6")
    om = _ocrmypdf_lido(rota, _pdf_sem_texto(tmp_path / "escaneado.pdf"))
    assert (om["status"], om["exit_code"]) == ("FAILED", 6) and om["exit_name"], om


def test_a_vigia_mostra_o_gasto_por_cliente_mcp(rota, tmp_path, monkeypatch):
    import delegation_core.server as server
    from delegation_core import livro_mcp, sonho_vault

    monkeypatch.setattr(server, "_vigia", None)
    livro_mcp._LIVROS.clear()
    try:
        lv = livro_mcp.livro(dashboard_api._cfg)
        assert lv.caminho.parent == tmp_path, lv.caminho
        lv.registrar("search_vault", 0.2, 40, 1200, cliente="claude-code")
        lv.registrar("heartbeat", 0.01, 2, 2104, cliente="claude-code")
        lv.registrar("ask_vault", 0.5, 30, 400, cliente="codex")
        st, res = rota("GET", "/api/vigia")
    finally:
        for obj in livro_mcp._LIVROS.values():
            obj.fechar()
        for obj in sonho_vault._REGISTRO.values():
            obj.fechar()
        livro_mcp._LIVROS.clear()
        sonho_vault._REGISTRO.clear()
    assert st == 200, res
    uso = res["uso"]
    assert uso["por_cliente"]["claude-code"] == {"chamadas": 2, "chars_entrada": 42, "chars_saida": 3304,
                                                 "tokens_entregues_estimados": 826}, uso
    lidos_uso = _campos(MAIN, "uso", "refreshVigia")
    assert "por_cliente" in lidos_uso
    assert lidos_uso <= set(uso) | {"erro"}
    lidos_gasto = _campos(MAIN, "gasto", "refreshVigia")
    assert {"chamadas", "chars_entrada", "chars_saida", "tokens_entregues_estimados"} <= lidos_gasto
    faltam = {c for g in uso["por_cliente"].values() for c in lidos_gasto if c not in g}
    assert not faltam, sorted(faltam)


def test_telemetria_e_selfhosted_leem_so_campos_reais(rota):
    st, hw = rota("GET", "/api/cores/hardware")
    assert st == 200
    lidos_hw = _campos(MAIN, "data", "refreshTelemetryStudio")
    assert {"host", "disk_home", "memory_ram", "system_load"} <= lidos_hw
    assert lidos_hw <= set(hw), sorted(lidos_hw - set(hw))
    assert _campos(MAIN, "disk", "refreshTelemetryStudio") <= set(hw["disk_home"])
    assert _campos(MAIN, "ram", "refreshTelemetryStudio") <= set(hw["memory_ram"])

    st, sh = rota("GET", "/api/cores/selfhosted")
    assert st == 200 and sh["services"]
    lidos_sh = _campos(MAIN, "data", "loadSelfHostedCatalog")
    assert {"services", "domains", "count"} <= lidos_sh
    assert lidos_sh <= set(sh), sorted(lidos_sh - set(sh))
    lidos_item = _campos(MAIN, "s", "loadSelfHostedCatalog")
    assert {"name", "domain", "port", "role", "upstream_repo"} <= lidos_item
    assert lidos_item <= set(sh["services"][0]), sorted(lidos_item - set(sh["services"][0]))


def test_vault_note_manda_title_do_frontmatter(rota, tmp_path):
    nota = tmp_path / "vault" / "reference" / "exemplo.md"
    nota.parent.mkdir(parents=True, exist_ok=True)
    nota.write_text("---\ntitle: Nota de Teste\n---\n\nCorpo da nota.\n", encoding="utf-8")
    st, res = rota("GET", "/api/vault/note?path=reference/exemplo.md")
    assert st == 200
    assert res["title"] == "Nota de Teste" and res["path"] == "reference/exemplo.md"
