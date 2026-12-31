"""Motor local, indice, download de modelo e partida: os defeitos achados na varredura de 30/12/2026."""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from delegation_core import cli, cliente_fino, downloader, embed_llama, indice_sqlite
from delegation_core import engine as E
from delegation_core.config import Config

M3, BASE = "BAAI/bge-m3", "BAAI/bge-base-en-v1.5"


@pytest.fixture(autouse=True)
def fila_limpa():
    E._reset_queue_for_tests()
    yield
    E._reset_queue_for_tests()


# ── embeddings ─────────────────────────────────────────────────────────────

def test_gguf_do_modelo_errado_e_recusado_em_toda_chamada(monkeypatch):
    cfg = Config(bge_model=M3)
    ef = embed_llama.LlamaCppEmbeddingFunction(cfg, server=object())
    monkeypatch.setattr(ef, "_lote", lambda textos: np.ones((len(textos), 768), dtype=np.float32))
    for _ in range(3):
        with pytest.raises(embed_llama.EmbedLlamaError, match="wrong model"):
            ef(["a"])


def test_preparar_nao_reaproveita_o_gguf_do_outro_modelo(tmp_path, monkeypatch):
    binario = tmp_path / "llama-server"
    binario.write_text("x")
    velho = tmp_path / embed_llama.GGUF_CATALOGO[BASE][1]
    velho.write_bytes(b"GGUF")
    cfg = Config(bge_model=M3, embed_gguf=str(velho), embed_llama_binary=str(binario))
    monkeypatch.setattr(type(cfg), "models_dir", property(lambda self: tmp_path / "modelos"))
    r = embed_llama.preparar(cfg, baixar=False)
    assert r["step"] == "gguf" and "bge-m3" in r["detail"]


@pytest.mark.skipif(sys.platform == "win32", reason="usa um script de shell como servidor")
def test_servidor_de_embeddings_que_nao_responde_e_encerrado(tmp_path, monkeypatch):
    binario = tmp_path / "llama-server"
    binario.write_text("#!/bin/sh\nexec sleep 60\n")
    binario.chmod(0o755)
    gguf = tmp_path / "m.gguf"
    gguf.write_bytes(b"GGUF")
    cfg = Config(bge_model=M3, embed_gguf=str(gguf), embed_llama_binary=str(binario))
    monkeypatch.setattr(type(cfg), "embed_log_path", property(lambda self: tmp_path / "e.log"))
    monkeypatch.setattr(embed_llama, "ESPERA_DE_PARTIDA_S", 0)
    srv = embed_llama.EmbedServer(cfg)
    monkeypatch.setattr(srv, "healthy", lambda: False)
    with pytest.raises(embed_llama.EmbedLlamaError, match="did not answer"):
        srv._start()
    assert srv._proc.poll() is not None


# ── partida do modelo local ────────────────────────────────────────────────

class _Proc:
    vivos: list = []

    def __init__(self, *a, **k):
        self.codigo = None
        _Proc.vivos.append(self)

    def poll(self):
        return self.codigo

    def terminate(self):
        self.codigo = -15

    def wait(self, timeout=None):
        return self.codigo


def test_partida_lenta_nao_sobe_um_segundo_servidor(tmp_path, monkeypatch):
    binario, modelo = tmp_path / "llama-server", tmp_path / "m.gguf"
    binario.write_text("x")
    modelo.write_bytes(b"GGUF")
    cfg = Config(engine_mode="local", llama_binary=str(binario), llama_model=str(modelo), llama_device="cpu")
    monkeypatch.setattr(type(cfg), "llama_log_path", property(lambda self: tmp_path / "l.log"))
    monkeypatch.setattr(_Proc, "vivos", [])
    monkeypatch.setattr(E.subprocess, "Popen", _Proc)
    monkeypatch.setattr(E.time, "sleep", lambda s: None)
    eng = E.DelegationEngine(cfg)
    monkeypatch.setattr(eng, "_is_healthy", lambda: False)
    assert eng._start_locked() is False and len(_Proc.vivos) == 1
    assert eng._start_locked() is False                                     # espera de novo pelo mesmo
    assert len(_Proc.vivos) == 1 and _Proc.vivos[0].poll() is None          # lento nao e travado: segue carregando
    monkeypatch.setattr(E, "_TETO_DA_CARGA_S", -1)
    assert eng._start_locked() is False
    assert len(_Proc.vivos) == 1 and _Proc.vivos[0].poll() is not None      # passou do teto: desiste dele
    assert eng._start_locked() is False and len(_Proc.vivos) == 2           # so entao sobe outro
    monkeypatch.setattr(eng, "_is_healthy", lambda: True)
    assert eng._start_locked() is True
    eng._shutdown()
    assert all(p.poll() is not None for p in _Proc.vivos)


@pytest.mark.parametrize("modo", ["agent", "local"])
@pytest.mark.parametrize("sobe", [True, False])
def test_o_daemon_sobe_sem_a_calibracao(modo, sobe, tmp_path, monkeypatch):
    from delegation_core import embeddings, filtro_de_log, instancia, server
    cfg = Config(engine_mode=modo, budget_mode="auto", tok_sec=0.0, vault_path=str(tmp_path))
    servidas, tentativas = [], []

    async def ensure(self, force=False):
        tentativas.append(modo)
        return sobe

    async def calibrar(self):
        raise ConnectionError("fora do ar")

    monkeypatch.setattr(Config, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(Config, "is_configured", lambda self: True)
    monkeypatch.setattr(type(cfg), "log_path", property(lambda self: tmp_path / "s.log"))
    monkeypatch.setattr(embeddings, "prefer_offline", lambda *a, **k: None)
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    monkeypatch.setattr(filtro_de_log, "instalar", lambda *a, **k: None)
    monkeypatch.setattr(instancia, "vigiar_pai_do_ambiente", lambda *a, **k: None)
    monkeypatch.setattr(E.calibracao, "ler", lambda *a, **k: 0.0)
    monkeypatch.setattr(E.DelegationEngine, "ensure_running", ensure)
    monkeypatch.setattr(E.DelegationEngine, "calibrate", calibrar)
    monkeypatch.setattr(server, "run_server", servidas.append)
    monkeypatch.setenv("FASTMCP_CHECK_FOR_UPDATES", "off")
    cli.cmd_run(types.SimpleNamespace(recalibrate=False))
    assert servidas == [cfg]
    assert tentativas == ([] if modo == "agent" else ["local"])


@pytest.mark.parametrize("status,corpo", [(500, {"error": "x"}), (200, {"choices": [{"message": {"content": None}}]})])
def test_calibracao_nao_inventa_velocidade(status, corpo, monkeypatch):
    gravadas = []
    monkeypatch.setattr(E.calibracao, "gravar", gravadas.append)
    eng = E.DelegationEngine(Config(engine_mode="local"))

    async def pronto(force=False):
        return True

    class Cliente:
        async def post(self, *a, **k):
            return E.httpx.Response(status, json=corpo, request=E.httpx.Request("POST", "http://x"))

    monkeypatch.setattr(eng, "ensure_running", pronto)
    monkeypatch.setattr(E.DelegationEngine, "_async_client", property(lambda self: Cliente()))
    with pytest.raises((E.httpx.HTTPStatusError, RuntimeError)):
        asyncio.run(eng.calibrate())
    assert gravadas == []


def test_espera_cancelada_devolve_a_vaga(monkeypatch):
    eng = E.DelegationEngine(Config(engine_mode="local"))
    vaga = E._gate(1)
    assert vaga.acquire(blocking=False)

    async def usar():
        async with eng._queued():
            pass

    async def main():
        pedido = asyncio.ensure_future(usar())
        while E.queue_stats()["waiting"] != 1:
            await asyncio.sleep(0.01)
        pedido.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pedido
        vaga.release()

    asyncio.run(main())
    assert vaga.acquire(blocking=False), "a espera cancelada ficou com a vaga"
    vaga.release()


# ── download ───────────────────────────────────────────────────────────────

MODELO = {"name": "m", "filename": "m.gguf", "url": "http://x/m.gguf"}


def _baixa(conteudo):
    def baixar(url, dest, label):
        dest.write_bytes(conteudo)
        return True
    return baixar


@pytest.mark.parametrize("conteudo,extra", [(b"<html>entre na rede</html>", {}), (b"GGUF" + b"x" * 10, {"bytes": 99})])
def test_o_que_nao_e_o_modelo_nao_vira_modelo(conteudo, extra, tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "_download_file", _baixa(conteudo))
    assert downloader.download_model({**MODELO, **extra}, tmp_path) is None
    assert not (tmp_path / "m.gguf").exists() and not (tmp_path / "m.gguf.part").exists()


def test_modelo_estragado_no_disco_e_guardado_e_baixado_de_novo(tmp_path, monkeypatch):
    (tmp_path / "m.gguf").write_bytes(b"<html>")
    monkeypatch.setattr(downloader, "_download_file", _baixa(b"GGUFbom"))
    assert downloader.download_model(MODELO, tmp_path) == tmp_path / "m.gguf"
    assert (tmp_path / "m.gguf").read_bytes() == b"GGUFbom"
    assert (tmp_path / "m.gguf.invalid").read_bytes() == b"<html>"
    monkeypatch.setattr(downloader, "_download_file", lambda *a: pytest.fail("baixou de novo o que ja estava certo"))
    assert downloader.download_model(MODELO, tmp_path) == tmp_path / "m.gguf"


def test_dois_downloads_do_mesmo_modelo_nao_dividem_o_arquivo(tmp_path, monkeypatch):
    dentro, sair, chamadas = threading.Event(), threading.Event(), []

    def baixar(url, dest, label):
        chamadas.append(dest)
        dentro.set()
        sair.wait(30)
        dest.write_bytes(b"GGUFbom")
        return True

    monkeypatch.setattr(downloader, "_download_file", baixar)
    with ThreadPoolExecutor(1) as ex:
        primeiro = ex.submit(downloader.download_model, MODELO, tmp_path)
        try:
            assert dentro.wait(30)
            assert downloader.download_model(MODELO, tmp_path) is None
        finally:
            sair.set()
        assert primeiro.result(30) == tmp_path / "m.gguf"
    assert len(chamadas) == 1


@pytest.mark.parametrize("maquina,arq", [("aarch64", "arm64"), ("x86_64", "x64")])
def test_linux_escolhe_o_binario_da_maquina(maquina, arq, monkeypatch):
    nomes = [f"llama-b1-bin-ubuntu-{a}.tar.gz" for a in ("arm64", "x64")]
    resposta = types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
        "assets": [{"name": n, "browser_download_url": f"http://x/{n}"} for n in nomes]})
    monkeypatch.setattr(downloader.requests, "get", lambda *a, **k: resposta)
    assert downloader._get_release_asset("Linux", maquina)[1] == f"llama-b1-bin-ubuntu-{arq}.tar.gz"


# ── indice ─────────────────────────────────────────────────────────────────

def _colecao(pasta):
    cliente = indice_sqlite.ClienteSqlite(pasta)
    return cliente, cliente.get_or_create_collection("c")


def _por(col, *ids):
    col.upsert(ids=list(ids), embeddings=np.eye(4, dtype=np.float32)[:len(ids)], documents=[f"texto {i}" for i in ids],
               metadatas=[{"path": i} for i in ids])


@pytest.mark.parametrize("ler", [
    lambda c: c.get(), lambda c: c.query(query_embeddings=[[1, 1, 1, 1]], n_results=3), lambda c: c.buscar_texto("texto")])
def test_leitura_com_outro_processo_apagando(ler, tmp_path, monkeypatch):
    """O outro cliente apaga entre a sincronia do cache e a leitura do texto."""
    _, col = _colecao(tmp_path)
    _por(col, "a", "b", "c")
    _, outra = _colecao(tmp_path)
    original, vezes = type(col)._linhas, []

    def linhas(self, c, rids, colunas):
        if self is col and not vezes:
            vezes.append(1)
            with ThreadPoolExecutor(1) as ex:
                ex.submit(outra.delete, ids=["b"]).result(30)
        return original(self, c, rids, colunas)

    monkeypatch.setattr(type(col), "_linhas", linhas)
    ler(col)                                     # a foto de antes: sem KeyError
    assert vezes and col.count() == 2            # e a leitura seguinte ja ve a mudanca


def test_hibrida_sem_o_trecho_apagado_no_meio(tmp_path, monkeypatch):
    _, col = _colecao(tmp_path)
    _por(col, "a", "b")
    original = type(col).get
    monkeypatch.setattr(type(col), "get", lambda self, ids=None, **k: original(self, ids=[i for i in ids if i != "b"], **k))
    assert col.hibrida("texto", query_embeddings=[[1, 1, 0, 0]])["ids"] == ["a"]


def test_disco_cheio_diz_que_o_disco_encheu(tmp_path):
    cliente, col = _colecao(tmp_path)
    cliente._conexao().execute("PRAGMA max_page_count=60")
    with pytest.raises(Exception, match="full"):
        for k in range(200):
            col.upsert(ids=[f"{k}-{i}" for i in range(20)], embeddings=np.ones((20, 256), dtype=np.float32),
                       documents=["texto"] * 20, metadatas=[{}] * 20)


# ── cliente fino ───────────────────────────────────────────────────────────

def test_comando_com_nome_fora_de_utf8_nao_derruba_o_cliente(monkeypatch):
    monkeypatch.setattr(cliente_fino, "_destino", lambda: (1, "t"))
    assert cliente_fino.chamar("/x", {"comando": b"echo rela\xe7ao".decode("utf-8", "surrogateescape")}) is None
