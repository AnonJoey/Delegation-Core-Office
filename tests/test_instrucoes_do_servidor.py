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
