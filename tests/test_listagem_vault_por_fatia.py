"""notas_do_vault por fatia de string da a mesma lista que o Path.relative_to de antes.

No gss, em 09/12/2026, com 81.527 notas: 1,94 s antes e 0,03 s depois, listas iguais.
O oraculo e a implementacao de antes, copiada aqui.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import listagem_vault, vigia


def _antes(cfg) -> list[str]:
    raiz = Path(cfg.vault)
    saida = []
    for pasta in getattr(cfg, "vault_folders", []) or []:
        base = raiz / pasta
        if not base.is_dir():
            continue
        for dirpath, dirnames, arquivos in os.walk(base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for a in arquivos:
                if a.endswith(".md"):
                    saida.append((Path(dirpath) / a).relative_to(raiz).as_posix())
    return saida


def _arvore(raiz: Path) -> None:
    for rel in ("Fixes/a.md", "Fixes/sub/b.md", "Fixes/sub/fundo/c.md", "Fixes/.oculta/d.md",
                "Fixes/sub/.git/e.md", "Fixes/f.txt", "Fixes/.g.md", "Reference/r.md",
                "Reference/externo/x y/z.md", "Sessions/s.md", "Fora/o.md"):
        p = raiz / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")


PASTAS = ["Fixes", "Reference", "Sessions", "NaoExiste"]


def test_mesma_lista_que_antes(tmp_path):
    _arvore(tmp_path / "v")
    cfg = SimpleNamespace(vault=tmp_path / "v", vault_folders=PASTAS)
    novo = listagem_vault.notas_do_vault(cfg)
    assert novo == _antes(cfg)
    assert "Reference/externo/x y/z.md" in novo and "Fixes/sub/fundo/c.md" in novo
    assert not any("/.oculta/" in n or "/.git/" in n or n.startswith("Fora/") for n in novo)


def test_vault_com_barra_no_fim_e_relativo(tmp_path, monkeypatch):
    _arvore(tmp_path / "v")
    com_barra = SimpleNamespace(vault=str(tmp_path / "v") + "/", vault_folders=PASTAS)
    assert listagem_vault.notas_do_vault(com_barra) == _antes(com_barra)
    # vault em ".": Path(".") / "Fixes" e "Fixes", e cortar pela raiz levaria letras do nome da pasta
    monkeypatch.chdir(tmp_path / "v")
    ponto = SimpleNamespace(vault=Path("."), vault_folders=PASTAS)
    assert listagem_vault.notas_do_vault(ponto) == _antes(ponto)
    assert "Fixes/a.md" in listagem_vault.notas_do_vault(ponto)


def test_pasta_configurada_com_subpasta(tmp_path):
    _arvore(tmp_path / "v")
    cfg = SimpleNamespace(vault=tmp_path / "v", vault_folders=["Fixes/sub", "Reference/externo"])
    assert listagem_vault.notas_do_vault(cfg) == _antes(cfg)
    assert "Fixes/sub/b.md" in listagem_vault.notas_do_vault(cfg)


def _ctx(tmp_path):
    return SimpleNamespace(cfg=SimpleNamespace(vault=tmp_path, vault_folders=["Fixes"]))


def test_regra_de_nuvem_sem_st_flags_nem_lista_o_vault(tmp_path, monkeypatch):
    from delegation_core import notas_na_nuvem

    def nao_deveria(cfg):
        raise AssertionError("sem st_flags a regra nao pode varrer o vault")

    monkeypatch.setattr(notas_na_nuvem, "_tem_st_flags", lambda v: False)
    monkeypatch.setattr(listagem_vault, "notas_do_vault", nao_deveria)
    assert vigia.regra_notas_so_na_nuvem(_ctx(tmp_path)) == []


def test_regra_de_nuvem_com_st_flags_continua_varrendo(tmp_path, monkeypatch):
    from delegation_core import notas_na_nuvem

    vistas = []
    monkeypatch.setattr(notas_na_nuvem, "_tem_st_flags", lambda v: True)
    monkeypatch.setattr(listagem_vault, "notas_do_vault", lambda cfg: vistas.append(cfg) or [])
    assert vigia.regra_notas_so_na_nuvem(_ctx(tmp_path)) == [] and len(vistas) == 1


@pytest.mark.skipif(not hasattr(os.stat_result, "st_flags"), reason="so onde o stat tem st_flags")
def test_onde_ha_st_flags_a_checagem_real_diz_que_ha(tmp_path):
    from delegation_core import notas_na_nuvem
    assert notas_na_nuvem._tem_st_flags(tmp_path) is True
