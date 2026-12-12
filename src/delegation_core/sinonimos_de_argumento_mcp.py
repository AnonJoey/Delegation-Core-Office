"""Nome de argumento trocado numa ferramenta de nota vira o nome certo, antes da validacao.

Medido nos transcritos de sessao do PC em 12/12/2026 (51 sessoes): 17 chamadas a ferramentas de nota
recusadas pelo nome de um argumento, e cada uma custou um erro de validacao e uma volta. Oito eram
`read_note(path=...)`: `path` e o nome do campo que o `search_vault` devolve em cada fonte, entao e o
nome que o agente tem na mao. As outras: `vault_update_note` com `path`, `title`, `content` ou `append`,
e `vault_correct_note(note_name=...)`, que espera `note`. No livro de chamadas do servidor gss, de 07 a
12/12, 8 `ValidationError` em 1.153 chamadas.

A regra, por parametro canonico: so troca numa ferramenta de nota (`read_note` ou `vault_*`), quando
ela tem esse parametro, ele nao veio, veio exatamente um dos sinonimos, e o sinonimo nao e parametro da
propria ferramenta. Qualquer outro caso segue para a validacao como veio, e o erro continua o mesmo de
antes. A primeira versao (12/12) valia para qualquer ferramenta com o parametro: em `process_update`,
`process_update_full`, `local_task_submit` e `search_feedback` o `note` e texto livre, e um
`process_update(..., name="x")`, que era recusado, gravaria "x" como nota do processo.
"""
from __future__ import annotations

import logging

from fastmcp.server.middleware import Middleware

logger = logging.getLogger("delegation_core.sinonimos_de_argumento")

#: parametro canonico -> sinonimos aceitos no lugar dele (na ordem, so para a mensagem do log)
SINONIMOS: dict[str, tuple[str, ...]] = {
    "note_name": ("path", "note", "name", "title"),
    "note": ("note_name", "path", "name"),
    "append_content": ("content", "append", "text"),
}


def e_ferramenta_de_nota(nome: str) -> bool:
    """Ferramentas em que `note`, `note_name` e `append_content` falam de uma nota do vault."""
    return nome == "read_note" or nome.startswith("vault_")


def trocar(argumentos: dict, parametros: set[str]) -> dict:
    """Os argumentos com os sinonimos trocados pelo nome canonico; o mesmo objeto se nada mudou."""
    novos = dict(argumentos)
    mudou = False
    for canonico, sinonimos in SINONIMOS.items():
        if canonico not in parametros or canonico in novos:
            continue
        vieram = [s for s in sinonimos if s in novos and s not in parametros]
        if len(vieram) != 1:
            continue
        novos[canonico] = novos.pop(vieram[0])
        mudou = True
    return novos if mudou else argumentos


class SinonimosDeArgumentoMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        try:
            argumentos = getattr(context.message, "arguments", None)
            if isinstance(argumentos, dict) and argumentos and e_ferramenta_de_nota(context.message.name):
                ferramenta = await context.fastmcp_context.fastmcp.get_tool(context.message.name)
                esquema = getattr(ferramenta, "parameters", None) or {}
                novos = trocar(argumentos, set((esquema.get("properties") or {}).keys()))
                if novos is not argumentos:
                    logger.info("sinonimos_de_argumento: %s %s -> %s", context.message.name,
                                sorted(argumentos), sorted(novos))
                    context = context.copy(message=context.message.model_copy(update={"arguments": novos}))
        except Exception as e:  # noqa: BLE001 (e um extra: nunca derruba a chamada)
            logger.debug("sinonimos_de_argumento: %s", e)
        return await call_next(context)
