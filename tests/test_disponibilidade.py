from __future__ import annotations

import asyncio
import json

from delegation_core import disponibilidade
from delegation_core.config import Config


#: Porte do ai-memory (docs/ai-memory.md): nasce tudo desligado, e desligado a ferramenta nem aparece.
DESLIGADAS_POR_PADRAO = {"vault_forget_sweep", "vault_note_feedback", "handoff_create", "handoff_pickup", "handoff_list", "handoff_cancel"}


def test_padrao_esconde_a_busca_web_e_o_porte_do_ai_memory():
    assert set(disponibilidade.escondidas(Config(), tem_grafo=True)) == {"search_web"} | DESLIGADAS_POR_PADRAO


def test_ligar_as_chaves_do_porte_mostra_as_ferramentas():
    e = disponibilidade.escondidas(Config(envelhecimento_enabled=True, passagem_enabled=True), tem_grafo=True)
    assert set(e) == {"search_web"}
    desligado = disponibilidade.escondidas(Config(passagem_enabled=True), tem_grafo=True)
    assert "vault_forget_sweep" in desligado and "handoff_create" not in desligado
    assert "envelhecimento_enabled=false" in desligado["vault_forget_sweep"]["reason"]


def test_chaves_desligadas_e_extra_ausente():
    cfg = Config(sonho_enabled=False, web_search_enabled=True)
    e = disponibilidade.escondidas(cfg, tem_grafo=False)
    assert {"dream_run", "dream_apply", "graph_build", "graph_preview"} <= set(e)
    assert "search_web" not in e
    assert "sonho_enabled=false" in e["dream_run"]["reason"] and "[graph]" in e["graph_build"]["fix"]


def test_toda_ferramenta_citada_existe():
    from tests.test_escopos import _ferramentas
    todas = _ferramentas()
    citadas = {f for fs in disponibilidade.POR_CHAVE.values() for f in fs} | set(disponibilidade.EXTRA_GRAFO)
    assert citadas <= todas


def test_cliente_nao_ve_a_escondida_e_capabilities_explica(monkeypatch):
    from fastmcp import Client, FastMCP
    import delegation_core.server as server

    app = FastMCP("t")

    @app.tool()
    def search_web(query: str) -> str:
        return "x"

    @app.tool()
    def search_vault(query: str) -> str:
        return "y"
    ocultas = disponibilidade.aplicar(app, Config())

    async def roda():
        async with Client(app) as c:
            return [t.name for t in await c.list_tools()]
    assert asyncio.run(roda()) == ["search_vault"]
    assert set(ocultas) >= {"search_web"}

    monkeypatch.setattr(server, "_OCULTAS", ocultas)
    monkeypatch.setattr(server, "_vault", None)
    rel = json.loads(asyncio.run(server.capabilities()))
    assert "web_search_enabled" in rel["hidden_tools"]["search_web"]["reason"]


def test_processos_desligados_escondem_so_o_que_escreve():
    """processos_enabled=false: some criar e mudar processo; consultar o historico continua."""
    e = disponibilidade.escondidas(Config(processos_enabled=False), tem_grafo=True)
    assert {"process_create", "process_update", "process_update_full", "process_claim"} <= set(e)
    assert not {"process_get", "process_list", "process_watchdog"} & set(e)
    assert "processos_enabled=false" in e["process_update"]["reason"]
    assert "process_create" not in disponibilidade.escondidas(Config(), tem_grafo=True)


# ── ferramenta bloqueada para todo cliente pela politica ──────────────────────

def test_bloqueada_para_todos_pela_politica_sai_da_lista():
    """`"*": {"ask_vault": "block"}`: a ferramenta recusa toda chamada, entao nao e anunciada.

    Medido em 29/12/2026: uma instalacao em modo agent bloqueou o `ask_vault` pela politica para o
    modelo local nao ser acordado, e a ferramenta seguia no `tools/list`, com a descricao que manda
    chama-la, e respondia `policy_blocked` a cada tentativa.
    """
    e = disponibilidade.escondidas(Config(tool_policies={"*": {"ask_vault": "block"}}), tem_grafo=True)
    assert "ask_vault" in e
    assert "tool_policies['*']['ask_vault']" in e["ask_vault"]["reason"]
    assert "restart" in e["ask_vault"]["fix"]
    assert "search_vault" not in e


def test_cliente_com_regra_propria_que_libera_mantem_a_ferramenta_na_lista():
    """A regra do cliente vence a de "*" (politica.py): para ele a ferramenta funciona."""
    politicas = {"*": {"ask_vault": "block"}, "painel": {"ask_vault": "allow"}}
    assert "ask_vault" not in disponibilidade.escondidas(Config(tool_policies=politicas), tem_grafo=True)
    # A classe do cliente tambem vence a ferramenta de "*": ask_vault e de leitura.
    politicas = {"*": {"ask_vault": "block"}, "painel": {"read": "rate_limit:10/60"}}
    assert "ask_vault" not in disponibilidade.escondidas(Config(tool_policies=politicas), tem_grafo=True)
    # Cliente que tambem bloqueia nao muda nada: segue bloqueada para todos.
    politicas = {"*": {"ask_vault": "block"}, "painel": {"ask_vault": "block"}}
    assert "ask_vault" in disponibilidade.escondidas(Config(tool_policies=politicas), tem_grafo=True)


def test_so_bloqueio_esconde_e_so_o_de_todos():
    base = set(disponibilidade.escondidas(Config(), tem_grafo=True))
    for politicas in (
        {"*": {"ask_vault": "require_approval"}},      # pede aprovacao: ainda da para chamar
        {"*": {"ask_vault": "rate_limit:1/60"}},       # limite de taxa: ainda da para chamar
        {"painel": {"ask_vault": "block"}},            # so um cliente: a lista e uma para todos
        {"*": {"ask_vault": "bloquear"}},              # acao invalida nao vale (politica.acao_valida)
        {"*": "block"},                                # forma errada: validar_politicas acusa, aqui nao esconde
        None,
    ):
        assert set(disponibilidade.escondidas(Config(tool_policies=politicas), tem_grafo=True)) == base, politicas


def test_bloqueio_de_classe_para_todos_esconde_a_classe_inteira():
    e = disponibilidade.escondidas(Config(tool_policies={"*": {"destructive": "block"}}), tem_grafo=True)
    from delegation_core.governanca.politica import DESTRUTIVAS
    assert DESTRUTIVAS <= set(e)
    assert "write_note" not in e and "search_vault" not in e


def test_chave_de_config_explica_antes_da_politica():
    """Desligada pela chave e bloqueada pela politica: o motivo e o da chave, que e o primeiro a mexer."""
    cfg = Config(sonho_enabled=False, tool_policies={"*": {"dream_run": "block"}})
    assert "sonho_enabled=false" in disponibilidade.escondidas(cfg, tem_grafo=True)["dream_run"]["reason"]


def test_tool_policy_sem_argumento_lista_a_ferramenta_escondida_pela_politica(monkeypatch, tmp_path):
    """A bloqueada para todos sai do tools/list; o `tool_policy()` percorria so a lista e nao a dizia."""
    import delegation_core.config as config_mod
    import delegation_core.server as server
    politicas = {"*": {"ask_vault": "block"}}
    arq = tmp_path / "config.json"
    arq.write_text(json.dumps({"tool_policies": politicas}), encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", arq)

    class SemFerramentas:
        async def list_tools(self):
            return []
    monkeypatch.setattr(server, "mcp", SemFerramentas())
    monkeypatch.setattr(server, "_OCULTAS", disponibilidade.escondidas(Config(tool_policies=politicas), tem_grafo=True))
    r = json.loads(asyncio.run(server.tool_policy()))
    assert [(p["tool"], p["action"]) for p in r["policies"]] == [("ask_vault", "block")]
