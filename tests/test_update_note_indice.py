"""`VaultManager.update_note` diz quando o indice nao recebeu o texto anexado (revisao de 25/12).

`index_note` devolve False quando as linhas nao entraram. `update_note` ignorava o retorno e respondia
so `status: ok`: o texto estava no arquivo e fora da busca, sem nada na resposta dizendo isso.
"""
from __future__ import annotations

import pytest

from delegation_core.config import Config


class _VaultFalso:
    def __init__(self, cfg, indexa):
        self.cfg = cfg
        self._indexa = indexa

    def index_note(self, texto, meta):
        return self._indexa

    def _parse_frontmatter(self, texto):
        return {}


@pytest.fixture
def nota(tmp_path, monkeypatch):
    from delegation_core import nome_de_nota

    (tmp_path / "Decisions").mkdir()
    n = tmp_path / "Decisions" / "deploy.md"
    n.write_text("# Deploy\n\ntexto de antes\n", encoding="utf-8")
    monkeypatch.setattr(nome_de_nota, "resolver_unica", lambda vault, nome: (n, None))
    return n


def _vault(nota, indexa):
    return _VaultFalso(Config(vault_path=str(nota.parent.parent), vault_folders=["Decisions"]), indexa)


def test_update_note_avisa_quando_o_indice_nao_recebeu(nota):
    from delegation_core.vault import VaultManager

    r = VaultManager.update_note(_vault(nota, False), "deploy", "linha nova")
    assert r["status"] == "ok" and r["path"] == "Decisions/deploy.md"
    assert r["indexed"] is False
    assert "index did not take it" in r["warning"]
    assert nota.read_text(encoding="utf-8").endswith("linha nova"), "o texto esta no arquivo"


def test_update_note_indexada_nao_leva_aviso(nota):
    from delegation_core.vault import VaultManager

    r = VaultManager.update_note(_vault(nota, True), "deploy", "linha nova")
    assert r == {"status": "ok", "path": "Decisions/deploy.md", "appended_chars": len("linha nova")}
