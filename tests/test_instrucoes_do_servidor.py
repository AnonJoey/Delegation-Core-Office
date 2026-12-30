"""O servidor manda ao cliente MCP o protocolo de procurar no vault antes de responder.

Relato de um usuario em 10/12/2026: fora do Claude Code (sem o CLAUDE.md da maquina),
o Claude respondia de memoria e so abria o material do vault quando alguem
mandava. O servidor nao mandava `instructions` no `initialize`.
"""
import re

from delegation_core import server


def test_o_servidor_manda_instrucoes_no_initialize():
    assert server.mcp.instructions == server.INSTRUCOES_DO_SERVIDOR
    texto = server.INSTRUCOES_DO_SERVIDOR
    assert "Search before you answer" in texto
    assert "unprompted" in texto
    assert "not their client" in texto


def test_toda_ferramenta_citada_nas_instrucoes_existe():
    """Um nome velho nas instrucoes mandaria o modelo chamar uma ferramenta que nao existe."""
    citadas = set(re.findall(r"`([a-z_]+)`", server.INSTRUCOES_DO_SERVIDOR))
    assert citadas >= {"ask_vault", "search_vault", "write_note", "vault_update_note"}
    for nome in citadas:
        assert callable(getattr(server, nome, None)), nome


# ── modo agent (28/12/2026) ─────────────────────────────────────────────────
# Uma instalacao em `agent` recebia a instrucao de chamar o `ask_vault`, que ali devolve erro,
# antes de responder sobre qualquer pessoa ou empresa.

def test_trecho_do_ask_vault_existe_no_texto():
    """Se o texto mudar e o trecho sumir, a troca do modo agent deixaria de acontecer sem aviso."""
    assert server.INSTRUCOES_DO_SERVIDOR.count(server._TRECHO_ASK_VAULT) == 1


def test_modo_agent_nao_cita_o_ask_vault():
    texto = server.instrucoes_para("agent")
    assert "ask_vault" not in texto
    assert "call `search_vault`" in texto
    assert "Search before you answer" in texto and "not their client" in texto


def test_modo_agent_le_maiuscula_e_espaco():
    assert "ask_vault" not in server.instrucoes_para(" Agent ")


def test_outros_modos_mantem_o_texto():
    for modo in ("local", "hybrid", "", None):
        assert server.instrucoes_para(modo) == server.INSTRUCOES_DO_SERVIDOR


def test_run_server_troca_as_instrucoes_pelo_modo(monkeypatch, tmp_path):
    """run_server escolhe o texto antes de subir o motor: um motor falso interrompe ali."""
    from delegation_core.config import Config

    class Parou(Exception):
        pass

    def motor(_cfg):
        raise Parou()

    antes = server.mcp.instructions
    monkeypatch.setattr(server, "DelegationEngine", motor)
    monkeypatch.setattr(server.versao_em_execucao, "fixar", lambda: None)
    cfg = Config(vault_path=str(tmp_path), engine_mode="agent")
    try:
        try:
            server.run_server(cfg)
        except Parou:
            pass
        assert "ask_vault" not in server.mcp.instructions
    finally:
        server.mcp.instructions = antes


def test_ask_vault_bloqueado_para_todos_sai_das_instrucoes_em_qualquer_modo():
    bloqueio = {"*": {"ask_vault": "block"}}
    for modo in ("local", "hybrid"):
        assert "ask_vault" not in server.instrucoes_para(modo, bloqueio)
        # um cliente liberado mantem a ferramenta na lista, e o texto e um so para todos
        assert "ask_vault" in server.instrucoes_para(modo, {**bloqueio, "painel": {"ask_vault": "allow"}})
