"""`vault_update_note` appended text without the secret cover `write_note` and `save_note` apply, and wrote
non-atomically (review of 2026-12-25)."""

from __future__ import annotations


from delegation_core.config import Config

TOKEN_GITHUB = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


# ---------------------------------------------------------------- A5: vault_update_note com cobertura

class _VaultFalso:
    def __init__(self, cfg):
        self.cfg = cfg
        self.indexado = ""

    def index_note(self, texto, meta):
        self.indexado = texto
        return True

    def _parse_frontmatter(self, texto):
        return {}


def _nota(tmp_path, monkeypatch):
    from delegation_core import nome_de_nota

    (tmp_path / "Decisions").mkdir()
    nota = tmp_path / "Decisions" / "deploy.md"
    nota.write_text("# Deploy\n\ntexto de antes\n", encoding="utf-8")
    monkeypatch.setattr(nome_de_nota, "resolver_unica", lambda vault, nome: (nota, None))
    return nota, _VaultFalso(Config(vault_path=str(tmp_path), vault_folders=["Decisions"]))


def test_update_note_cobre_o_segredo_anexado(tmp_path, monkeypatch):
    from delegation_core.vault import VaultManager

    nota, vault = _nota(tmp_path, monkeypatch)
    r = VaultManager.update_note(vault, "deploy", f"token do deploy: {TOKEN_GITHUB}")
    texto = nota.read_text(encoding="utf-8")
    assert r["status"] == "ok" and r["secrets_redacted"] == {"github": 1}
    assert TOKEN_GITHUB not in texto and TOKEN_GITHUB not in vault.indexado
    assert texto.startswith("# Deploy\n\ntexto de antes\n"), "o texto de antes fica"
    assert not list(nota.parent.glob(".*.tmp")), "sem sobra da escrita atomica"


def test_update_note_sem_segredo_nao_diz_que_cobriu(tmp_path, monkeypatch):
    from delegation_core.vault import VaultManager

    nota, vault = _nota(tmp_path, monkeypatch)
    r = VaultManager.update_note(vault, "deploy", "so uma linha")
    assert r["status"] == "ok" and "secrets_redacted" not in r
    assert nota.read_text(encoding="utf-8").endswith("so uma linha")


def test_update_note_que_falha_ao_gravar_deixa_a_nota_inteira(tmp_path, monkeypatch):
    from delegation_core import arquivos_json
    from delegation_core.vault import VaultManager

    nota, vault = _nota(tmp_path, monkeypatch)

    def falha(origem, alvo):
        raise OSError("disco cheio")

    monkeypatch.setattr(arquivos_json, "substituir", falha)
    r = VaultManager.update_note(vault, "deploy", "texto novo")
    assert "error" in r
    assert nota.read_text(encoding="utf-8") == "# Deploy\n\ntexto de antes\n"
    assert not list(nota.parent.glob(".*.tmp"))
