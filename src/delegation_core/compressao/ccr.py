"""Guarda reversivel (CCR do Headroom): o original fica, o comprimido aponta para ele.

O Headroom chama de CCR (Compress-Cache-Retrieve): quando uma compressao perde
linhas, o texto inteiro vai para um armazenamento com chave (md5, 24 hex) e o
comprimido termina com `Retrieve more: hash=<chave>`. Aqui o armazenamento e a
mesma base do `filtros_saida` (`saidas.sqlite3`), numa tabela propria, e
`recall_output` le as duas.

O que vai para o disco e o texto com as credenciais cobertas (`execucao.cobrir`,
pela chave `redigir_segredos`), e cada gravacao tira das duas tabelas o que
passou de `execucao.MANTER_DIAS`. A chave continua sendo a que o compressor
calculou sobre o original: ninguem a recalcula a partir do que foi guardado.
"""

from __future__ import annotations

import sqlite3
import time

from ..filtros_saida import execucao


class GuardaIndisponivel(Exception):
    """`saidas.sqlite3` travado ou ilegivel: sem o original guardado, nada pode sair cortado."""


class Guarda:
    """O `CcrStore` do Headroom: put(chave, conteudo) e get(chave)."""

    def _con(self):
        c = execucao._con()
        c.execute("CREATE TABLE IF NOT EXISTS ccr (chave TEXT PRIMARY KEY, conteudo TEXT, criado REAL)")
        c.execute("CREATE INDEX IF NOT EXISTS ccr_criado ON ccr (criado)")
        return c

    def put(self, chave: str, conteudo: str) -> None:
        if execucao._COLETOR is not None:
            # Worker do pool: quem grava e o daemon, quando o resultado volta (6.1.2).
            execucao._COLETOR.append((chave, conteudo))
            return
        if not execucao.e_escritor():
            from .. import cliente_fino
            if cliente_fino.guardar_ccr(chave, conteudo):
                return
        conteudo = execucao.cobrir(conteudo)
        try:
            with execucao._TRAVA:
                c = self._con()
                agora = time.time()
                c.execute("INSERT OR REPLACE INTO ccr VALUES (?, ?, ?)", (chave, conteudo, agora))
                execucao.podar(c, agora)
                c.commit()
        except sqlite3.Error as e:
            raise GuardaIndisponivel(f"{type(e).__name__}: {e}") from e

    def get(self, chave: str) -> str | None:
        try:
            with execucao._TRAVA:
                linha = self._con().execute("SELECT conteudo FROM ccr WHERE chave = ?", (chave,)).fetchone()
        except sqlite3.Error as e:
            raise GuardaIndisponivel(f"{type(e).__name__}: {e}") from e
        return linha[0] if linha else None
