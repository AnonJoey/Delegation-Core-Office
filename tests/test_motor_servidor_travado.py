"""Servidor do modelo travado: o motor percebe e a digestao para o lote.

Medido num Mac em 09 e 10/12/2026: o mlx_lm.server aceitava conexao, o /health
dava 200 e nenhum pedido era respondido. O motor esperava 3600 s por tentativa,
3 tentativas por pedaco de transcricao, e a digestao ficou 21 horas parada,
segurando a fila do modelo local para todas as outras ferramentas.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from delegation_core import digestao_vault
from delegation_core import engine as eng_mod
from delegation_core.config import Config
from delegation_core.engine import (
    DelegationEngine, ServidorTravado, _PRAZO_TETO_S, _prazo_de_leitura,
)


# ── o prazo ─────────────────────────────────────────────────────────────────

def test_prazo_sem_velocidade_medida_e_o_de_antes():
    assert _prazo_de_leitura(0, 500, 10_000) == _PRAZO_TETO_S == 3600.0


def test_prazo_com_velocidade_medida():
    # 9000 caracteres viram 3000 tokens, mais 500 de resposta, a 20 tok/s: 175 s, vezes 3, mais 60
    assert _prazo_de_leitura(20.0, 500, 9_000) == pytest.approx(585.0)
    assert _prazo_de_leitura(1000.0, 10, 0) == 120.0          # piso
    assert _prazo_de_leitura(0.5, 1200, 10_000) == 3600.0     # teto


# ── o motor ─────────────────────────────────────────────────────────────────

class _R:
    status_code = 200

    def __init__(self, texto="ok"):
        self._texto = texto

    def json(self):
        return {"choices": [{"message": {"content": self._texto}, "finish_reason": "stop"}]}


def _motor(tmp_path, monkeypatch, respostas, tok_sec=20.0):
    """Motor com o POST trocado: cada item de `respostas` e uma excecao ou uma resposta."""
    engine = DelegationEngine(Config(vault_path=str(tmp_path)))
    pedidos = []

    async def _post(url, json=None, timeout=None, **kw):     # noqa: A002
        pedidos.append({"max_tokens": (json or {}).get("max_tokens"),
                        "leitura": timeout.read if timeout is not None else None})
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def _ensure(force=False):
        return True

    monkeypatch.setattr(eng_mod.calibracao, "ler", lambda *a, **k: tok_sec)
    monkeypatch.setattr(engine, "ensure_running", _ensure)
    monkeypatch.setattr(engine._async_client, "post", _post)
    return engine, pedidos


def test_servidor_travado_para_na_primeira_tentativa(tmp_path, monkeypatch):
    engine, pedidos = _motor(tmp_path, monkeypatch,
                             [httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado"),
                              _R("nunca"), _R("nunca")])
    with pytest.raises(ServidorTravado, match="stuck"):
        asyncio.run(engine.invoke("resuma isto", max_tokens=500, task="digestao",
                                  force_local=True, retry_delay=0))
    # um pedido de verdade e uma sonda de 1 token, e nenhuma segunda tentativa
    assert [p["max_tokens"] for p in pedidos] == [500, 1]
    assert pedidos[0]["leitura"] < _PRAZO_TETO_S
    assert pedidos[1]["leitura"] <= pedidos[0]["leitura"]


def test_servidor_lento_mas_vivo_tenta_de_novo_com_o_prazo_de_antes(tmp_path, monkeypatch):
    """Controle: a sonda responde, entao o servidor so estava lento e o motor tenta de novo."""
    engine, pedidos = _motor(tmp_path, monkeypatch,
                             [httpx.ReadTimeout("lento"), _R("."), _R("o resumo")])
    r = asyncio.run(engine.invoke("resuma isto", max_tokens=500, task="digestao",
                                  force_local=True, retry_delay=0))
    assert r == "o resumo"
    assert [p["max_tokens"] for p in pedidos] == [500, 1, 500]
    assert pedidos[0]["leitura"] < _PRAZO_TETO_S
    assert pedidos[2]["leitura"] == _PRAZO_TETO_S


def test_sem_velocidade_medida_o_primeiro_prazo_e_o_de_antes(tmp_path, monkeypatch):
    engine, pedidos = _motor(tmp_path, monkeypatch, [_R("ok")], tok_sec=0.0)
    assert asyncio.run(engine.invoke("x", force_local=True, retry_delay=0)) == "ok"
    assert pedidos[0]["leitura"] == _PRAZO_TETO_S



def test_sem_velocidade_medida_a_sonda_espera_no_maximo_10_minutos(tmp_path, monkeypatch):
    engine, pedidos = _motor(tmp_path, monkeypatch,
                             [httpx.ReadTimeout("parado"), httpx.ReadTimeout("parado")], tok_sec=0.0)
    with pytest.raises(ServidorTravado):
        asyncio.run(engine.invoke("x", force_local=True, retry_delay=0))
    assert [p["leitura"] for p in pedidos] == [_PRAZO_TETO_S, 600.0]

# ── a digestao ──────────────────────────────────────────────────────────────

FALA = "### You\n\nconfere o vault\n\n### Claude\n\nconferi.\n"


class _V:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    s = tmp_path / "Sessions"
    s.mkdir()
    for i in range(1, 4):
        (s / f"2026-12-0{i}-transcript-t{i}.md").write_text(FALA + f"\nT{i}\n", encoding="utf-8")
    return _V(Config(vault_path=str(tmp_path), vault_folders=["Sessions"], engine_mode="local"))


def _modelo(erro_em, erro, chamadas):
    def perguntar(system, prompt):
        chamadas.append(prompt[-4:])
        if erro_em in prompt:
            raise erro
        return "- conferiu o vault" if "T" in prompt else "## Resumo\nConferiu o vault."
    return perguntar


def test_digestao_para_o_lote_quando_o_servidor_trava(vault):
    chamadas = []
    r = digestao_vault.digerir(vault, maximo=3,
                               perguntar=_modelo("T", ServidorTravado("the local model server is stuck"), chamadas))
    assert len(chamadas) == 1
    assert "stuck" in r["servidor_travado"]
    assert r["falhas"] == [] and r["feitos"] == []


def test_digestao_segue_quando_a_falha_e_da_transcricao(vault):
    """Controle: outro erro e da transcricao, e a fila anda."""
    chamadas = []
    r = digestao_vault.digerir(vault, maximo=3,
                               perguntar=_modelo("T", RuntimeError("resposta ruim"), chamadas))
    assert len([c for c in chamadas if "T" in c]) == 3  # fora o pedido de prova, que nao e transcricao
    assert len(r["falhas"]) == 3 and "servidor_travado" not in r


def test_servidor_travado_nao_conta_contra_a_transcricao(vault):
    """Com uma feita antes na mesma execucao, a falha de outra contaria; a do servidor nao conta."""
    chamadas = []
    r = digestao_vault.digerir(vault, maximo=3,
                               perguntar=_modelo("T2", ServidorTravado("stuck"), chamadas))
    # a fila vem da mais nova para a mais antiga: t3 resume, t2 encontra o servidor parado
    assert [f["transcricao"] for f in r["feitos"]] == ["2026-12-03-transcript-t3.md"]
    assert "servidor_travado" in r
    assert digestao_vault._falhas_conhecidas(vault.cfg) == {}
