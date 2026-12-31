"""Defeitos do sonho, da digestao, do envelhecimento, dos ganchos e do proxy achados em 30/12/2026, reproduzidos antes."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from delegation_core import digestao_vault as dv
from delegation_core import envelhecimento_vault as ev
from delegation_core import historico_vault, sonho_vault
from delegation_core.config import Config
from delegation_core.hooks import session_export as se


class Vault:
    def __init__(self, cfg, hits=()):
        self.cfg, self._hits = cfg, list(hits)

    def index_note(self, *a, **k):
        return True

    def stamp_indexed(self, *a):
        pass

    def delete_notes(self, *a):
        return 0

    def search(self, *a, **k):
        return list(self._hits)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    for pasta in ("Sessions", "Reference"):
        (v / pasta).mkdir(parents=True)
    monkeypatch.setattr("delegation_core.config.CONFIG_DIR", tmp_path / "dc")
    c = Config(vault_path=str(v), vault_folders=["Sessions", "Reference"], envelhecimento_enabled=True,
               historico_dir=str(tmp_path / "h"))
    c.envelhecimento_path = str(tmp_path / "acessos.sqlite3")
    c.achados_path = str(tmp_path / "achados.sqlite3")
    c.recordacao_path = str(tmp_path / "recordacao.sqlite3")
    return c


def _nota(cfg, rel, texto, dias=300):
    p = cfg.vault / rel
    p.write_text(texto, encoding="utf-8")
    quando = p.stat().st_mtime - dias * 86_400
    os.utime(p, (quando, quando))
    return p


PROSA = "---\ntitle: Conversa\n---\n\nPrimeiro paragrafo.\n\n" + "PROSA IMPORTANTE decidimos isto. " * 80


# ── envelhecimento ─────────────────────────────────────────────────────────


def test_sem_historico_nada_e_compactado(cfg):
    cfg.historico_enabled = False
    p = _nota(cfg, "Sessions/2026-01-05-conversa.md", PROSA)
    r = ev.varrer(Vault(cfg), aplicar=True)
    assert "history" in r["applied"][0]["skipped"]
    assert p.read_text(encoding="utf-8") == PROSA


def test_historico_que_falha_tambem_segura_a_nota(cfg, monkeypatch):
    p = _nota(cfg, "Sessions/2026-01-05-conversa.md", PROSA)

    class Quebrado:
        def registrar(self, *a, **k):
            raise OSError("disk full")

    monkeypatch.setattr(historico_vault, "abrir", lambda c: Quebrado())
    r = ev.varrer(Vault(cfg), aplicar=True)
    assert "disk full" in r["applied"][0]["skipped"]
    assert p.read_text(encoding="utf-8") == PROSA


def test_transcricao_pendente_espera_a_digestao(cfg):
    _nota(cfg, "Sessions/2026-01-06-Session Transcript abc.md", "---\ntitle: T\n---\n\n### You\n\n" + "fala longa. " * 300)
    assert ev.varrer(Vault(cfg))["to_compact"] == []
    cfg.digestao_enabled = False  # sem digestao, esperar seria nunca compactar
    assert len(ev.varrer(Vault(cfg))["to_compact"]) == 1


def test_transcricao_ja_compactada_nao_e_resumida(cfg):
    _nota(cfg, "Sessions/2026-01-06-Session Transcript abc.md", "---\ntitle: T\ncompacted: true\n---\n\nresto\n")
    assert dv.pendentes(cfg) == []


# ── digestao ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("stem", ["2026-12-01-Session Transcript - 'foo'", "'Transcript' de Ana", "Transcript de Ana: x",
                                  "2026-12-03-Transcript sk-ant-api03-" + "Zz9" * 12])
def test_transcricao_resumida_sai_da_fila(cfg, stem):
    (cfg.vault / "Sessions" / f"{stem}.md").write_text("### You\n\nola mundo\n", encoding="utf-8")
    for _ in range(3):
        dv.digerir(Vault(cfg), 5, lambda s, p: "- DONE: algo")
    assert len(list((cfg.vault / "Sessions").iterdir())) == 2
    assert dv.pendentes(cfg) == []


def test_resumo_gravado_sem_aspas_continua_valendo(cfg):
    (cfg.vault / "Sessions" / "Transcript a.md").write_text("### You\n\nola\n", encoding="utf-8")
    resumo = cfg.vault / "Sessions" / "2026-12-01-Resumo.md"
    resumo.write_text("---\ngerado_por: digestao\ndigere: Transcript a\n---\n\n- DONE\n", encoding="utf-8")
    assert dv.pendentes(cfg) == []


def test_linha_unica_enorme_sai_em_pedacos():
    from delegation_core.digestao import pedacos
    texto = "### You\n\n" + "a b " * 50_000
    partes = pedacos(texto)
    assert max(map(len, partes)) <= 15_000
    assert "".join(partes).count("a b") == 50_000


# ── exportacao da sessao ───────────────────────────────────────────────────


@pytest.fixture
def exportar(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "Sessions").mkdir(parents=True)
    conf = tmp_path / "config.json"
    conf.write_text(json.dumps({"vault_path": str(v), "vault_folders": ["Sessions"], "transcript_capture": "auto"}))
    monkeypatch.setattr(se, "CONFIG_PATH", conf)
    monkeypatch.setattr(se, "_trigger_reindex", lambda: False)
    monkeypatch.setattr(se, "transcript_mode", lambda c: "auto")

    def _exportar(texto, cwd="/x"):
        t = tmp_path / "s.jsonl"
        t.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": texto},
                                 "timestamp": "2026-12-30T10:00:00Z"}))
        assert se.main(json.dumps({"transcript_path": str(t), "session_id": "abcdefgh-1", "cwd": cwd})) == 0
        return sorted((v / "Sessions").iterdir())
    return _exportar


def test_emoji_cortado_nao_perde_a_sessao(exportar):
    (nota,) = exportar("a decisao foi azul \ud83d")
    assert nota.suffix == ".md" and "a decisao foi azul" in nota.read_text(encoding="utf-8")


def test_gravacao_que_falha_nao_deixa_tmp(exportar, monkeypatch):
    def recusa(*a, **k):
        raise OSError("read-only")
    monkeypatch.setattr(se.os, "replace", recusa)
    assert exportar("oi") == []


def test_credencial_no_corte_nao_vai_para_a_nota(exportar):
    token = "sk-ant-api03-" + "Zz9" * 30
    (nota,) = exportar("y" * (se.MAX_TEXT_LENGTH - 20) + " " + token)
    texto = nota.read_text(encoding="utf-8")
    assert "sk-ant" not in texto and "segredos_removidos: 1" in texto


def test_pasta_com_dois_pontos_nao_invalida_o_frontmatter(exportar):
    from delegation_core.cabeca_da_nota import frontmatter_de
    (nota,) = exportar("oi", cwd="/home/x/Cliente: ACME")
    fm = frontmatter_de(nota.read_text(encoding="utf-8"))
    assert fm["cwd"] == "/home/x/Cliente: ACME" and fm["type"] == "session-transcript"


# ── passagem ───────────────────────────────────────────────────────────────


def test_sessao_retomada_recebe_a_passagem_de_outra_e_nao_a_propria(tmp_path):
    from delegation_core import passagem_vault as pv
    c = {"passagem_enabled": True, "passagem_path": str(tmp_path / "p.db")}
    msgs = [{"role": "user", "text": "pedido"}]
    ev_ = lambda s: {"session_id": s, "cwd": str(tmp_path)}  # noqa: E731
    pv.ao_comecar(c, ev_("A"))
    pv.ao_terminar(c, ev_("A"), msgs)
    assert pv.ao_comecar(c, ev_("A")) is None  # a que ela mesma deixou
    assert pv.ao_comecar(c, ev_("B")) is not None
    pv.ao_terminar(c, ev_("B"), msgs)
    assert pv.ao_comecar(c, ev_("A")) is not None


# ── proxy ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("caminho, cabecalhos, dono", [
    ("/v1/models", {"authorization": "Bearer sk-proj-abc"}, "openai"),
    ("/v1/files", {"authorization": "Bearer sk-abc"}, "openai"),
    ("/v1/audio/transcriptions", {}, "openai"),
    ("/v1/containers", {"authorization": "Bearer sk-proj-abc"}, "openai"),
    ("/v1/embeddings", {"x-api-key": "sk-ant-x"}, "anthropic"),
    ("/v1/messages", {"authorization": "Bearer sk-do-gateway"}, "anthropic"),
    ("/v1/models", {"x-api-key": "sk-ant-x", "anthropic-version": "2023-06-01"}, "anthropic"),
    ("/v1/models", {"authorization": "Bearer sk-ant-oat01-x"}, "anthropic"),
    ("/v1/messages", {"authorization": "Bearer gateway"}, "anthropic"),
    ("/v1/messages/batches", {}, "anthropic"),
    ("/v1/models", {}, "anthropic"),
    ("/v1/models", {"authorization": "Bearer token-do-gateway"}, "anthropic"),
    ("/v1/models", {"authorization": "Bearer sk-abc", "anthropic-beta": "x"}, "anthropic"),
    ("/api/event_logging/batch", {"authorization": "Bearer sk-abc"}, "anthropic"),
])
def test_a_chave_vai_so_ao_provedor_dela(caminho, cabecalhos, dono):
    from delegation_core.proxy.servidor import _upstream
    assert dono in _upstream(SimpleNamespace(), caminho, cabecalhos)


def test_o_pedido_de_verdade_leva_o_cabecalho_ao_dono():
    import httpx
    from starlette.testclient import TestClient
    from delegation_core.proxy.servidor import criar_app
    idos = []

    def provedor(req):
        idos.append(req.url.host)
        return httpx.Response(200, stream=httpx.ByteStream(b"{}"))

    app = criar_app(SimpleNamespace(), cliente_http=httpx.AsyncClient(transport=httpx.MockTransport(provedor)))
    TestClient(app).get("/v1/models", headers={"Authorization": "Bearer sk-proj-abc"})
    assert idos == ["api.openai.com"]


def test_memo_vencido_grava_o_original_de_novo(monkeypatch):
    from delegation_core.proxy import reescrita as re_
    chamadas = []

    def comprimir(texto):
        chamadas.append(texto)
        return {"output": "curto", "compressor": "x"}

    agora = [1_000.0]
    monkeypatch.setattr(re_.time, "time", lambda: agora[0])
    rel = re_.Relatorio(comprimir=comprimir)
    texto = "memo vencido " * 50
    for _ in range(2):
        assert re_.comprimir_texto(texto, 10, rel) == "curto"
    assert len(chamadas) == 1
    agora[0] += re_._MEMO_VALE_S + 1
    re_.comprimir_texto(texto, 10, rel)
    assert len(chamadas) == 2


# ── busca, sonho e cartoes ─────────────────────────────────────────────────


def test_pergunta_sem_resultado_vira_lacuna(cfg, monkeypatch):
    from delegation_core import server
    monkeypatch.setattr(server, "_vault", Vault(cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    for _ in range(2):
        r = json.loads(asyncio.run(server._buscar("onde fica o alvara", 5, scope="notes")))
        assert r["sources"] == []
    lac = sonho_vault.registro(cfg).lacunas()
    assert [x["vezes"] for x in lac] == [2]


def test_sonho_com_indice_quebrado_diz_o_erro(cfg):
    (cfg.vault / "Reference" / "nova.md").write_text("---\ntitle: nova\n---\n\ntexto da nota\n", encoding="utf-8")
    r = sonho_vault.sonhar(Vault(cfg, [{"error": "index corrupted"}]), lambda s, p: "")
    assert "index corrupted" in r["error"] and r["pares"] == 0


def test_cartao_com_busca_quebrada_nao_perde_o_que_foi_visto(cfg, monkeypatch, tmp_path):
    from delegation_core import cartoes, server
    monkeypatch.setattr(cartoes, "_ler", lambda: json.loads(estado[0]))
    monkeypatch.setattr(cartoes, "_gravar", lambda d: estado.__setitem__(0, json.dumps(d)))
    estado = [json.dumps({"cards": {"porta": {"query": "porta"}}, "seen": {}})]
    cartoes.atualizar(lambda c: ["a.md"], tmp_path, "eu")
    monkeypatch.setattr(server, "_vault", Vault(cfg, [{"error": "index corrupted"}]))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    r = cartoes.atualizar(server._buscar_cartao, tmp_path, "eu")
    assert r["changed"] == 0 and "index corrupted" in r["cards"][0]["error"]
    assert json.loads(estado[0])["seen"]["eu"]["porta"]["paths"] == ["a.md"]


def test_renomear_leva_leituras_achados_e_buscas(cfg, monkeypatch):
    from delegation_core import server
    velha = "Sessions/2026-06-01-velha.md"
    _nota(cfg, velha, "---\ntitle: velha\n---\n\ntexto\n", dias=0)
    monkeypatch.setattr(server, "_vault", Vault(cfg))
    ev.acessos(cfg).registrar(velha, vezes=30)
    sonho_vault.achados(cfg).registrar(velha, "Reference/nova.md", "updates", "a", "b")
    sonho_vault.registro(cfg).registrar("pergunta", [velha], "high", 0.9)
    r = json.loads(server.vault_rename_note(velha, "Outro nome"))
    assert ev.acessos(cfg).obter(r["path"])["total"] == 30
    assert list(sonho_vault.achados(cfg).sobre([velha, r["path"]])) == [r["path"]]
    con = sonho_vault.registro(cfg)._con
    assert con.execute("SELECT caminho FROM devolvidas").fetchall() == [(r["path"],)]


# ── modulos soltos ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("texto, lixo", [
    ("# Decisao\n\nO produto sai sob Apache License 2.0.", False),
    ("Creative Commons ou MIT: qual usar no curso", False),
    ("Apache License 2.0 foi a escolha do produto", False),
    ("                                 Apache License\n                           Version 2.0, January 2004", True),
    ("GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007", True),
    ("Mozilla Public License Version 2.0\n====", True),
    ("BSD 3-Clause License\n\nCopyright (c) 2020", True),
    ("Creative Commons Legal Code\n\nCC0 1.0 Universal", True),
])
def test_so_o_texto_da_licenca_e_descartado(texto, lixo):
    from delegation_core.junk import is_junk
    assert bool(is_junk("nota-qualquer-do-usuario.md", texto)) is lixo


def test_sem_permissao_nao_e_caminho_morto(monkeypatch):
    from delegation_core.referencias import caminhos

    def nega(p):
        raise PermissionError(p)
    with monkeypatch.context() as m:  # o pytest usa os.stat ao desmontar o teste
        m.setattr(caminhos.os, "stat", nega)
        achou = caminhos.existe_ou_negado("/root/x")
    assert achou


def test_caminho_que_nao_existe_continua_morto(tmp_path):
    from delegation_core.referencias.caminhos import existe_ou_negado
    assert not existe_ou_negado(str(tmp_path / "nada"))
    assert existe_ou_negado(str(tmp_path))


def test_linha_removida_com_dois_hifens_nao_vira_arquivo():
    from delegation_core.ligacao_codigo import faixas_do_diff
    d = ("diff --git a/a.sql b/a.sql\n--- a/a.sql\n+++ b/a.sql\n@@ -3 +2,0 @@\n--- um comentario\n@@ -9,2 +8 @@\n-x\n-y\n+z\n"
         "diff --git a/meu arquivo.py b/meu arquivo.py\n--- a/meu arquivo.py\t\n+++ b/meu arquivo.py\t\n@@ -1 +1 @@\n-a\n"
         "\\ No newline at end of file\n+b\n")
    assert faixas_do_diff(d) == {"a.sql": [(3, 3), (9, 10)], "meu arquivo.py": [(1, 1)]}


def test_entrada_torta_nao_recusa_o_token_bom():
    from delegation_core import auth
    v = object.__new__(auth.LocalTokenAuth)
    v._token = "mestre"
    v._nomeados = lambda: {"ruim": "abc", "numero": {"token": 5}, "bom": {"token": "certo", "scope": "read"}}
    assert asyncio.run(v.verify_token("certo")).client_id == "client:bom"
    assert asyncio.run(v.verify_token("abc")) is None


@pytest.mark.parametrize("resposta, pasta", [
    ("Decisões", "Decisões"), ("decisões.", "Decisões"), ("**Meeting Notes**", "Meeting Notes"),
    ("Folder: Notes", "Notes"), ("banana", None), ("", None),
])
def test_pasta_com_acento_ou_espaco_e_reconhecida(resposta, pasta):
    from delegation_core.classifier import _pasta_da_resposta
    assert _pasta_da_resposta(resposta, ["Reference", "Decisões", "Notes", "Meeting Notes"]) == pasta


def test_parentese_sem_fecho_nao_junta_a_lista():
    from delegation_core.listas import separar
    assert separar("Ligar (para Ana, Medir (a, b), Decidir") == ["Ligar (para Ana", "Medir (a, b)", "Decidir"]


def test_rotulo_em_camelcase_conta_todos_os_termos():
    from delegation_core.consulta_grafo.motor import Grafo
    nos = [{"id": "longo", "label": "refreshAccessTokenForLegacyClientSession()", "file_type": "code"},
           {"id": "curto", "label": "token_refresh()", "file_type": "code"}]
    assert Grafo.de_dados({"nodes": nos, "links": []}).achar("refresh token agora")[0][0] == "curto"
