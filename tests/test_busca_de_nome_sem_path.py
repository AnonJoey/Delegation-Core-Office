"""vault_find_notes monta o caminho por fatia de string, com o mesmo resultado.

09/12/2026, no vault do servidor (81.549 notas): o laco levava 1,8 s, quase tudo
em relative_to e as_posix por arquivo; por fatia, 0,16 s, com o mesmo top 30 em
quatro consultas. Este teste guarda o resultado, nao a velocidade.
"""
from __future__ import annotations

from types import SimpleNamespace

import re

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
            # Desvio declarado (12/12/2026): dentro de cada rank, o casamento no
            # comeco de uma palavra vem antes do que esta no meio dela.
            meio = 0
            if rank >= 2 and q[0].isalnum():
                alvo = stem if rank == 2 else rel.lower()
                meio = 0 if re.search(r"(?<![^\W_])" + re.escape(q), alvo) else 1
            scored.append((rank, meio, len(stem), rel))
    scored.sort()
    return [(r, rel) for r, _, _, rel in scored[:limit]]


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


def test_comeco_de_palavra_vem_antes_do_meio(tmp_path):
    """12/12/2026: "GSS" trazia 40 artigos do grafo ("settingsstore" tem "gss" no
    meio) antes das notas "GSS em 11-12"; o desempate era so o tamanho do nome."""
    raiz = tmp_path / "v"
    nomes = ["Reference/SettingsStore.md", "Projects/2026-12-12-GSS em 11-12 regra de datas.md",
             "Reference/x_gss_y.md"]
    for n in nomes:
        (raiz / n).parent.mkdir(parents=True, exist_ok=True)
        (raiz / n).write_text("x", encoding="utf-8")
    cfg = SimpleNamespace(vault=raiz, vault_folders=["Reference", "Projects"])
    cofre = SimpleNamespace(cfg=cfg, _note_row=lambda f: {"path": f.relative_to(cfg.vault).as_posix()})
    r = [(x["match_rank"], x["path"]) for x in VaultManager.find_notes(cofre, "GSS")]
    assert r == [(2, "Reference/x_gss_y.md"),
                 (2, "Projects/2026-12-12-GSS em 11-12 regra de datas.md"),
                 (2, "Reference/SettingsStore.md")]


def _cofre_com(tmp_path, nomes, pastas):
    raiz = tmp_path / "v"
    for n in nomes:
        (raiz / n).parent.mkdir(parents=True, exist_ok=True)
        (raiz / n).write_text("x", encoding="utf-8")
    cfg = SimpleNamespace(vault=raiz, vault_folders=pastas)
    return SimpleNamespace(cfg=cfg, _note_row=lambda f: {"path": f.relative_to(cfg.vault).as_posix()})


def test_nota_escrita_a_mao_vem_antes_do_artigo_gerado(tmp_path):
    """12/12/2026, vault do servidor: "ClickUp" casava 14 notas e a primeira vinha em 11o,
    atras de artigos do grafo com rank melhor; com o padrao de 10, nenhuma aparecia."""
    cofre = _cofre_com(tmp_path, [f"Reference/graphs/repo/clickup_{i}.md" for i in range(12)]
                       + ["Projects/2026-12-10-Workspace ClickUp da GSS.md", "Reference/graphs/repo/x clickup.md"],
                       ["Reference", "Projects"])
    r = [(x["match_rank"], x["path"]) for x in VaultManager.find_notes(cofre, "ClickUp", limit=10)]
    assert r[0] == (2, "Projects/2026-12-10-Workspace ClickUp da GSS.md")
    assert [p for _, p in r[1:]] == [f"Reference/graphs/repo/clickup_{i}.md" for i in (0, 1, 2, 3, 4, 5, 6, 7, 8)]


def test_nome_exato_fica_no_topo_mesmo_gerado(tmp_path):
    cofre = _cofre_com(tmp_path, ["Reference/graphs/repo/vault.py.md", "Fixes/vault.py lento.md",
                                  "Fixes/o vault.py.md"], ["Reference", "Fixes"])
    r = [(x["match_rank"], x["path"]) for x in VaultManager.find_notes(cofre, "vault.py")]
    assert r == [(0, "Reference/graphs/repo/vault.py.md"), (1, "Fixes/vault.py lento.md"),
                 (2, "Fixes/o vault.py.md")]


def test_relatorio_do_grafo_no_topo_da_pasta_tambem_e_gerado(tmp_path):
    """O relatorio do graph_build fica fora de graphs/ e e reconhecido pelo nome. A nota a mao
    tem o nome mais comprido: sem a regra, o desempate pelo tamanho poria o relatorio antes."""
    longa = "Fixes/um relatorio bem comprido sobre o grafo do repo e o que ele mostrou.md"
    cofre = _cofre_com(tmp_path, ["Reference/2026-12-01-Code Graph Report - repo.md", longa],
                       ["Reference", "Fixes"])
    r = [x["path"] for x in VaultManager.find_notes(cofre, "repo")]
    assert r == [longa, "Reference/2026-12-01-Code Graph Report - repo.md"]
