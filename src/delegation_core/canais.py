"""Canais de atualizacao e reversao do `delegation-core update`.

Trazido do Paperclip (`update --channel stable|beta|nightly` e `--rollback`).
Aqui ha dois canais, porque e o que um checkout git sustenta sem servidor de
release:

- `branch` (padrao, o comportamento de sempre): `git pull --ff-only` no branch atual.
- `stable`: a tag de versao mais nova (`v*`, ordem de versao) do remoto que o checkout segue,
  em HEAD destacado.

Antes de mexer no checkout, o `update` grava o commit em que estava em
`update_history.json`. `update --rollback` volta para o ultimo registrado,
tambem em HEAD destacado: nada e apagado nem reescrito, e `git switch <branch>`
devolve o checkout ao branch.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from .arquivos_json import ler_json, substituir

CANAIS = ("branch", "stable")
MANTER = 20


def _historico() -> Path:
    from . import config
    return config.CONFIG_DIR / "update_history.json"


def ler_historico() -> list[dict]:
    return ler_json(_historico(), list)


def registrar_antes(raiz: Path, destino: str) -> dict | None:
    """Grava o commit atual antes de o update trocar o checkout."""
    from . import git_local
    codigo, sha = git_local._git(raiz, "rev-parse", "HEAD")
    if codigo != 0:
        return None
    _, ramo = git_local._git(raiz, "rev-parse", "--abbrev-ref", "HEAD")
    item = {"when": datetime.now().isoformat(timespec="seconds"), "sha": sha.strip(),
            "branch": ramo.strip(), "to": destino}
    hist = (ler_historico() + [item])[-MANTER:]
    arq = _historico()
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(hist, indent=2), encoding="utf-8")
    substituir(tmp, arq)
    return item


def _remoto(raiz: Path) -> tuple[str, str]:
    """(remoto, erro): de onde o canal estavel le as tags.

    O remoto do branch seguido; depois do primeiro update estavel o HEAD fica destacado e nao
    segue nada, entao `origin`; sem `origin`, o unico remoto. ("", "") quando nao ha remoto.
    """
    from . import git_local
    codigo, saida = git_local._git(raiz, "remote")
    nomes = [n.strip() for n in saida.splitlines() if n.strip()] if codigo == 0 else []
    if not nomes:
        return "", ""
    codigo, seguido = git_local._git(raiz, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    candidato = seguido.strip().split("/", 1)[0] if codigo == 0 else ""
    if candidato in nomes:
        return candidato, ""
    if "origin" in nomes:
        return "origin", ""
    if len(nomes) == 1:
        return nomes[0], ""
    return "", (f"cannot tell which remote the stable channel follows ({', '.join(nomes)}): "
                "set an upstream branch or name one of them origin")


def _versoes(tags: list[str]) -> list[str]:
    """So as tags de versao lancada (`v1.2.3`), da mais nova para a mais velha.

    `v[0-9]*` casa tambem `v0.19.0-rc1`, e a ordem de versao do git poe o sufixo depois da versao
    lancada: o canal estavel instalava o candidato no lugar dela (29/12/2026).
    """
    limpas = [t for t in tags if re.fullmatch(r"v\d+(\.\d+)*", t)]
    return sorted(limpas, key=lambda t: tuple(int(n) for n in t[1:].split(".")), reverse=True)


def commits_a_menos(raiz: Path, ref: str) -> int:
    """Quantos commits do HEAD o `ref` nao tem, quando o `ref` e um passado do HEAD; senao 0."""
    from . import git_local
    if git_local._git(raiz, "merge-base", "--is-ancestor", ref, "HEAD")[0] != 0:
        return 0
    codigo, n = git_local._git(raiz, "rev-list", "--count", f"{ref}..HEAD")
    return int(n) if codigo == 0 and n.strip().isdigit() else 0


def alvo_estavel(raiz: Path) -> tuple[str, str]:
    """(tag, erro): a tag de versao mais nova do remoto, ja trazida para o checkout.

    As tags vem do remoto (`git ls-remote`), e nao de `git tag --list`: a lista local junta as
    tags de todo remoto que ja foi buscado. Num checkout que tambem busca o repositorio de onde
    este e um fork, a mais nova da lista local e uma versao que nao esta na historia do branch
    (medido em 10/12/2026: v0.17.0, de outro remoto, contra nenhuma tag no proprio). Sem remoto,
    as tags locais sao tudo o que ha.
    """
    from . import git_local
    remoto, erro = _remoto(raiz)
    if erro:
        return "", erro
    if not remoto:
        codigo, saida = git_local._git(raiz, "tag", "--list", "v[0-9]*", "--sort=-v:refname")
        tags = _versoes([t.strip() for t in saida.splitlines()]) if codigo == 0 else []
        return (tags[0], "") if tags else ("", "no version tag (v*) found for the stable channel")
    codigo, saida = git_local._git(raiz, "ls-remote", "--tags", "--refs", "--sort=-v:refname",
                                   remoto, "v[0-9]*")
    if codigo != 0:
        return "", f"could not list the tags of {remoto}: {saida.strip()[:200]}"
    tags = _versoes([linha.split("refs/tags/", 1)[1].strip()
                     for linha in saida.splitlines() if "refs/tags/" in linha])
    if not tags:
        return "", f"no version tag (v*) on {remoto}: the stable channel has nothing to follow"
    tag = tags[0]
    # Sem `+`: uma tag local com o mesmo nome e outro commit nao e sobrescrita, vira erro.
    codigo, saida = git_local._git(raiz, "fetch", "--quiet", "--no-tags", remoto,
                                   f"refs/tags/{tag}:refs/tags/{tag}")
    if codigo != 0:
        return "", (f"could not bring tag {tag} from {remoto}; a local tag with that name may point "
                    f"elsewhere: {saida.strip()[:200]}")
    return tag, ""


def tag_estavel(raiz: Path) -> str:
    """A tag do canal estavel, ou '' (o motivo vem em `alvo_estavel`)."""
    return alvo_estavel(raiz)[0]


def ref_para(raiz: Path, canal: str, reverter: bool = False) -> tuple[str, str]:
    """(ref, erro). ref vazio com erro vazio quer dizer "o pull de sempre"."""
    if canal not in CANAIS:
        return "", f"unknown channel {canal!r}: use one of {', '.join(CANAIS)}"
    if reverter:
        hist = ler_historico()
        if not hist:
            return "", "no previous version recorded: nothing to roll back to"
        # Um update que nao trouxe commit novo tambem fica registrado, com o commit em que ja se estava:
        # voltar para ele nao volta nada (29/12/2026). Vale o mais recente que difere do HEAD.
        from . import git_local
        codigo, atual = git_local._git(raiz, "rev-parse", "HEAD")
        for item in reversed(hist):
            sha = str(item.get("sha") or "") if isinstance(item, dict) else ""
            if sha and (codigo != 0 or sha != atual.strip()):
                return sha, ""
        return "", "every recorded version is the current one: nothing to roll back to"
    if canal == "stable":
        return alvo_estavel(raiz)
    return "", ""
