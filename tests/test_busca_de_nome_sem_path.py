"""vault_find_notes monta o caminho por fatia de string, com o mesmo resultado.

09/12/2026, no vault do servidor (81.549 notas): o laco levava 1,8 s, quase tudo
em relative_to e as_posix por arquivo; por fatia, 0,16 s, com o mesmo top 30 em
quatro consultas. Este teste guarda o resultado, nao a velocidade.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from delegation_core.vault import VaultManager

PASTAS = ["Fixes", "Reference", "Projects"]
NOMES = ["Fixes/fork do delegation.md", "Fixes/fork do delegation core agents.md", "Fixes/x.tar.md",
         "Reference/sub/dir/2026-12-09-nota.md", "Reference/fork/outra coisa.md", "Projects/FORK.md",
         "Projects/a b/c.d.md", "Reference/2026-12/qualquer.md", "Fixes/nao e nota.txt"]


def _antigo(cfg, query, limit=30):
    # O laco de antes desta mudanca, para comparar.
    q = query.strip().lower()
    scored = []
    for folder in cfg.vault_folders:
        root = cfg.vault / folder
        if not root.exists():
            continue
        for f in root.rglob("*.md"):
            stem = f.stem.lower()
            rel = f.relative_to(cfg.vault).as_posix()
            if stem == q:
                rank = 0
            elif stem.startswith(q):
                rank = 1
            elif q in stem:
                rank = 2
            elif q in rel.lower():
                rank = 3
            else:
                continue
            scored.append((rank, len(stem), rel))
    scored.sort()
    return [(r, rel) for r, _, rel in scored[:limit]]


@pytest.fixture(params=["direto", "com_ponto_ponto"])
def cofre(tmp_path, request):
    raiz = tmp_path / "v"
    for n in NOMES:
        (raiz / n).parent.mkdir(parents=True, exist_ok=True)
        (raiz / n).write_text("x", encoding="utf-8")
    # Um vault configurado com .. no caminho: a fatia tem de cortar o mesmo prefixo.
    vault = raiz if request.param == "direto" else tmp_path / "v" / "Fixes" / ".."
    cfg = SimpleNamespace(vault=vault, vault_folders=PASTAS + ["Ausente"])
    return SimpleNamespace(cfg=cfg, _note_row=lambda f: {"path": f.relative_to(cfg.vault).as_posix()})


@pytest.mark.parametrize("consulta", ["fork do delegation", "FORK", "fork", "2026-12", "sub/dir", "reference/",
                                      "x.tar", "c.d", "nota", "a b/", "zzz",
                                      "/fixes", "/reference/sub"])
def test_mesmo_resultado_que_o_laco_antigo(cofre, consulta):
    novo = [(r["match_rank"], r["path"]) for r in VaultManager.find_notes(cofre, consulta)]
    assert novo == _antigo(cofre.cfg, consulta)


def test_caminho_vem_com_barra_e_sem_prefixo(cofre):
    r = VaultManager.find_notes(cofre, "2026-12-09-nota")
    assert [x["path"] for x in r] == ["Reference/sub/dir/2026-12-09-nota.md"]
