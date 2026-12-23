"""Cartoes de status: a leitura que falhava virava "nenhum cartao" e era gravada por cima.

`cartoes._ler` devolvia `{"cards": {}, "seen": {}}` para qualquer `OSError` ou
JSON quebrado, e as tres operacoes (`salvar`, `apagar`, `atualizar`) gravam de
volta o que leram. Com UMA leitura negada (um leitor segurando o arquivo no
Windows, o antivirus), ate o `status_cards`, que so consulta, gravava o vazio
por cima: os cartoes salvos sumiam. O mesmo com o arquivo truncado.

O criterio e o do tracker (`ArmazemIlegivel`): arquivo que existe e nao da para
ler nao e gravado por cima, e quem chamou fica sabendo. Ausente ou em branco
segue como vazio.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import cartoes


@pytest.fixture
def arquivo(tmp_path, monkeypatch):
    arq = tmp_path / "estado" / "status_cards.json"
    arq.parent.mkdir()
    monkeypatch.setattr(cartoes, "_arquivo", lambda: arq)
    monkeypatch.setattr(server, "_vault", SimpleNamespace(cfg=SimpleNamespace(vault=tmp_path)))
    return arq


@pytest.fixture
def com_dois(arquivo):
    cartoes.salvar("incidentes", "incidentes abertos")
    cartoes.salvar("cliente-x", "decisoes do cliente x")
    cartoes.atualizar(lambda card: ["Decisions/a.md"], arquivo.parent, "claude-code")
    return arquivo


def _negar_leitura(monkeypatch, vezes: int):
    """As proximas `vezes` leituras do status_cards.json sao negadas; depois volta ao normal."""
    de_verdade = Path.read_text
    resta = [vezes]

    def read_text(self, *a, **k):
        if self.name == "status_cards.json" and resta[0] > 0:
            resta[0] -= 1
            raise PermissionError(13, "Acesso negado", str(self))
        return de_verdade(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)


def _nomes(arq) -> list[str]:
    return sorted(json.loads(arq.read_text(encoding="utf-8"))["cards"])


# ── o arquivo que nao da para ler fica como esta ─────────────────────────────

def test_consulta_com_a_leitura_negada_uma_vez_nao_apaga_os_cartoes(com_dois, monkeypatch):
    _negar_leitura(monkeypatch, 1)

    try:
        cartoes.atualizar(lambda card: [], com_dois.parent, "claude-code")
    except OSError:
        pass

    assert _nomes(com_dois) == ["cliente-x", "incidentes"], "a consulta gravou o vazio por cima dos cartoes"
    r = cartoes.atualizar(lambda card: ["Decisions/a.md"], com_dois.parent, "claude-code")
    assert [c["name"] for c in r["cards"]] == ["cliente-x", "incidentes"]
    assert r["changed"] == 0, "o que este leitor ja tinha visto tambem ficou"


def test_salvar_com_o_arquivo_truncado_nao_grava_por_cima(com_dois):
    inteiro = com_dois.read_bytes()
    com_dois.write_bytes(inteiro[: len(inteiro) // 2])
    truncado = com_dois.read_bytes()

    with pytest.raises(OSError) as erro:
        cartoes.salvar("novo", "outra busca")

    assert com_dois.read_bytes() == truncado, "o que sobrou do arquivo foi trocado por um cartao so"
    assert getattr(erro.value, "transitorio", None) is False
    assert "nothing was written" in str(erro.value)


def test_apagar_com_a_leitura_negada_nao_grava_e_diz_que_e_para_tentar_de_novo(com_dois, monkeypatch):
    antes = com_dois.read_bytes()
    _negar_leitura(monkeypatch, 1)

    with pytest.raises(OSError) as erro:
        cartoes.apagar("incidentes")

    assert com_dois.read_bytes() == antes
    assert getattr(erro.value, "transitorio", None) is True
    assert cartoes.apagar("incidentes") is True      # a leitura voltou: agora apaga
    assert _nomes(com_dois) == ["cliente-x"]


# ── ausente e em branco continuam sendo "nenhum cartao" ──────────────────────

def test_arquivo_ausente_continua_vazio_e_o_primeiro_cartao_e_gravado(arquivo):
    assert not arquivo.exists()

    cartoes.salvar("incidentes", "incidentes abertos")

    assert _nomes(arquivo) == ["incidentes"]


def test_arquivo_em_branco_continua_vazio(arquivo):
    arquivo.write_text("  \n", encoding="utf-8")

    assert cartoes.atualizar(lambda card: [], arquivo.parent, "claude-code")["cards"] == []
    cartoes.salvar("incidentes", "incidentes abertos")

    assert _nomes(arquivo) == ["incidentes"]


# ── as ferramentas respondem erro com tipo, nao excecao ──────────────────────

def test_as_ferramentas_respondem_erro_tipado_com_o_arquivo_quebrado(com_dois):
    com_dois.write_text('{"cards": {"incidentes": {"query": "inc', encoding="utf-8")
    quebrado = com_dois.read_bytes()

    for chamar in (lambda: server.status_card_save("novo", "outra busca"),
                   lambda: server.status_card_delete("incidentes"),
                   lambda: asyncio.run(server.status_cards())):
        r = json.loads(chamar())
        assert r.get("error_type") == "failure" and r.get("retryable") is False, r
        assert "nothing was written" in r.get("error", "")
    assert com_dois.read_bytes() == quebrado


def test_as_ferramentas_respondem_indisponivel_com_a_leitura_negada(com_dois, monkeypatch):
    _negar_leitura(monkeypatch, 3)

    for chamar in (lambda: server.status_card_save("novo", "outra busca"),
                   lambda: server.status_card_delete("incidentes"),
                   lambda: asyncio.run(server.status_cards())):
        r = json.loads(chamar())
        assert r.get("error_type") == "unavailable" and r.get("retryable") is True, r
    assert _nomes(com_dois) == ["cliente-x", "incidentes"]
