"""A raiz do vault nasce no setup, nunca de passagem.

Medido em 10/12/2026 no master 5fb432c: depois de uma troca de nome da pasta do
vault, o fim de cada sessao do Claude Code (`hooks/session_export.py`) recriava
a pasta com o nome antigo so com `Sessions/`, e o organizador a recriava com
`_inbox`, `_processed` e `_failed`. Os dois fazem `mkdir(parents=True)` num
caminho dentro do vault, e o `parents` criava a raiz junto. O resultado era um
vault novo e vazio no caminho configurado: a saude passava a ve-lo como vault
que existe e esta vazio, e quem procurava o vault achava essa pasta. Num Mac,
em 24/11/2026, um vault novo e vazio foi movido por cima do antigo depois de
uma troca de nome, e o antigo se perdeu (quem o moveu nao foi apurado).

Consultam `presente` antes de gravar: o organizador, a agenda do vigia,
`write_note`, `export_session`, a memoria do Paperclip, a restauracao de uma nota
apagada pelo historico e a abertura do indice no `VaultManager` (o indice mora em
`.indice_sqlite`, dentro do vault, e abrir o daemon com a pasta ausente a recriava
so com ele). Subpasta de um vault que existe continua sendo criada
(`Sessions/` num vault que ainda nao a tinha); so a raiz nao.

O gancho de fim de sessao roda sob o python do sistema, so com a biblioteca
padrao, e repete esta regra em vez de importar este modulo.
"""
from __future__ import annotations

from pathlib import Path


class VaultAusente(FileNotFoundError):
    """A raiz do vault nao existe; quem grava fundo dentro de uma chamada levanta isto."""


def _vazio(vault) -> bool:
    """vault_path vazio chega aqui como `Path("")`, que e `Path(".")`: a pasta atual, que existe.
    Um config.json ilegivel cai nos padroes, e o padrao de vault_path e vazio. Medido em 13/12/2026
    com um config truncado: `create_note` gravou `fixes/<data>-<titulo>.md` na pasta atual do processo
    e respondeu ok (num servico de usuario do systemd, a pasta atual padrao e a home).

    "." escrito no config cai aqui tambem, de proposito: aqui ja e `Path` e nao se distingue do
    vazio, e um vault na pasta atual do processo e o mesmo risco (o doctor recusa os dois)."""
    return str(vault).strip() in ("", ".")


def presente(vault) -> bool:
    if _vazio(vault):
        return False
    return Path(vault).expanduser().is_dir()


def mensagem(vault) -> str:
    from .config import CONFIG_FILE

    if _vazio(vault):
        return (f"vault_path is empty or '.' in {CONFIG_FILE} (the file is unreadable, setup never ran, "
                "or it names the current folder), so nothing was written: that path would be the "
                "process's current folder. Fix the file or run `delegation-core setup`.")
    return (f"the vault folder {vault} does not exist (renamed, moved, or its disk or cloud folder "
            "is not mounted). delegation-core does not recreate it, so nothing was written there. "
            f"Bring the folder back, or point vault_path in {CONFIG_FILE} at where it is now. "
            "Do not move another folder over it: a folder moved over another replaces it.")


def garantir(vault) -> None:
    """Levanta VaultAusente quando a raiz nao existe, para quem nao devolve envelope de erro."""
    if not presente(vault):
        raise VaultAusente(mensagem(vault))
