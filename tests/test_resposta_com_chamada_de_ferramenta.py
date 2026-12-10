"""Resposta vazia porque o modelo escreveu uma chamada de ferramenta: o erro diz qual.

Medido num Mac em 10/12/2026: a digestao guardou 22 falhas, quase todas
"llama.cpp answered with an empty message (finish_reason='tool_calls',
completion_tokens=N)", com N de 39 a 254, e a mensagem dizia que o orcamento
tinha ido para o raciocinio. Nenhum pedido do daemon oferece ferramenta. O
mlx_lm.server (0.32.2) passa para `tool_calls` tudo o que o modelo escreve
depois do marcador de chamada, com ou sem `tools` no pedido, e descarta o que
nao consegue ler. O motor jogava fora o `tool_calls` e o erro apontava a causa
errada.
"""
from __future__ import annotations

import asyncio

import pytest

from delegation_core import digestao_vault
from delegation_core.config import Config
from delegation_core.engine import DelegationEngine, EmptyAnswer, _chamada_de_ferramenta

ARGS = '{"title": "Resumo da sessao", "content": "## Resumo\\nA sessao tratou do vault"}'


def _resposta(tool_calls=None, finish="tool_calls", tokens=120):
    msg = {"role": "assistant", "content": ""}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"completion_tokens": tokens}}


def _chamada(nome="write_note", args=ARGS):
    return {"type": "function", "id": "x", "function": {"name": nome, "arguments": args}}


def test_chamada_lida_aparece_no_erro():
    with pytest.raises(EmptyAnswer) as e:
        DelegationEngine._answer_of(_resposta([_chamada()]))
    msg = str(e.value)
    assert "tool call instead of text" in msg
    assert "write_note(" in msg and '"title": "Resumo da sessao"' in msg
    assert "completion_tokens=120" in msg
    assert "reasoning" not in msg
    # a digestao guarda str(e)[:200]: o nome e o comeco dos argumentos cabem
    assert "write_note(" in msg[:200]


def test_chamada_que_o_servidor_descartou():
    """finish_reason='tool_calls' sem tool_calls: o servidor nao leu a chamada e a jogou fora."""
    for vazio in (None, []):
        with pytest.raises(EmptyAnswer) as e:
            DelegationEngine._answer_of(_resposta(vazio, tokens=200))
        msg = str(e.value)
        assert "could not read" in msg and "completion_tokens=200" in msg
        assert "reasoning" not in msg


def test_vazio_sem_chamada_mantem_a_mensagem_do_raciocinio():
    """Controle: o caso antigo (orcamento gasto no raciocinio) continua com a mensagem dele."""
    with pytest.raises(EmptyAnswer) as e:
        DelegationEngine._answer_of(_resposta(None, finish="length", tokens=4096))
    assert "reasoning channel" in str(e.value)
    assert "tool call" not in str(e.value)


def test_formato_da_chamada():
    assert _chamada_de_ferramenta(None) == ""
    assert _chamada_de_ferramenta([]) == ""
    assert _chamada_de_ferramenta([{"function": {"name": "f", "arguments": {"a": 1}}}]) == 'f({"a": 1})'
    duas = _chamada_de_ferramenta([_chamada("a", "{}"), _chamada("b", "{}")])
    assert duas == "a({}); b({})"
    longa = _chamada_de_ferramenta([_chamada("w", "x" * 500)])
    assert len(longa) == 120 and longa.endswith("...")


def test_invoke_levanta_com_o_nome_da_chamada(tmp_path, monkeypatch):
    """O caminho real: invoke recebe o 200 do servidor e o erro sai com a chamada."""
    engine = DelegationEngine(Config(vault_path=str(tmp_path)))
    corpo = _resposta([_chamada()])

    class _R:
        status_code = 200

        @staticmethod
        def json():
            return corpo

    async def _post(url, json=None, **kw):          # noqa: A002
        return _R()

    async def _ensure(force=False):
        return True

    monkeypatch.setattr(engine, "ensure_running", _ensure)
    monkeypatch.setattr(engine._async_client, "post", _post)
    with pytest.raises(EmptyAnswer, match=r"write_note\("):
        asyncio.run(engine.invoke("resuma", force_local=True, retry_delay=0))


def test_falha_da_digestao_guarda_o_nome_da_chamada(tmp_path, monkeypatch):
    """O que fica em falhas.json e o que a pessoa le: o nome tem que sobreviver ao corte de 200."""
    from delegation_core import notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    s = tmp_path / "Sessions"
    s.mkdir()
    (s / "2026-12-10-transcript-abc.md").write_text(
        "### You\n\nconfere o vault\n\n### Claude\n\nconferi.\n", encoding="utf-8")
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Sessions"], engine_mode="local")

    class _V:
        def __init__(self, c):
            self.cfg = c

    def perguntar(system, prompt):
        return DelegationEngine._answer_of(_resposta([_chamada()]))

    r = digestao_vault.digerir(_V(cfg), maximo=1, perguntar=perguntar)
    assert [f["transcricao"] for f in r["falhas"]] == ["2026-12-10-transcript-abc.md"]
    assert "write_note(" in r["falhas"][0]["erro"]
