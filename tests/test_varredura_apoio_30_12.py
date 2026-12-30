"""Titulo com credencial, reparo com nota em cp1252, votos e cache: achados de 30/12/2026, reproduzidos antes."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from delegation_core import feedback_busca, notewriter, repair, session
from delegation_core.config import Config

TOKEN = "ghp_" + "aB3dE6gH9k" * 4


class Vault:
    def __init__(self, cfg):
        self.cfg, self.titulos = cfg, []

    def index_note(self, texto, meta, **k):
        self.titulos.append(meta["title"])
        return True

    def find_links(self, *a, **k):
        return []

    def __getattr__(self, nome):
        return lambda *a, **k: None


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    for pasta in ("Sessions", "Reference", "_processed", ".lixeira"):
        (v / pasta).mkdir(parents=True)
    monkeypatch.setattr("delegation_core.config.CONFIG_DIR", tmp_path / "dc")
    return Vault(Config(vault_path=str(v), vault_folders=["Sessions", "Reference"], historico_dir=str(tmp_path / "h")))


def _sem_token(vault):
    nomes = [p.name for p in vault.cfg.vault.rglob("*.md")]
    textos = [p.read_text(encoding="utf-8") for p in vault.cfg.vault.rglob("*.md")]
    return nomes and not any("ghp_" in x for x in [*nomes, *textos, *vault.titulos])


def test_credencial_no_titulo_nao_vira_nome_de_arquivo(vault):
    r = notewriter.create_note(vault, "Reference", f"Acesso {TOKEN}", "corpo")
    assert r["status"] == "ok" and r["secrets_redacted"] == {"github": 1} and _sem_token(vault)
    r = notewriter.rename_note(vault, r["path"], f"Outro {TOKEN}")
    assert r["status"] == "ok" and r["secrets_redacted"] == {"github": 1} and _sem_token(vault)


def test_credencial_no_titulo_da_sessao(vault):
    r = session.export(vault, f"Sessao {TOKEN}", "resumo")
    assert r["status"] == "ok" and r["secrets_redacted"] == {"github": 1} and _sem_token(vault)


def test_titulo_comum_fica_como_foi_escrito(vault):
    r = notewriter.create_note(vault, "Reference", "Troca do token do cliente", "corpo")
    assert "secrets_redacted" not in r and r["path"].endswith("Troca do token do cliente.md")


def test_disco_cheio_no_export_vira_resposta(vault, monkeypatch):
    def cheio(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr("delegation_core.notes.criar_nota", cheio)
    assert "No space left" in session.export(vault, "Sessao", "resumo")["error"]


def test_reparo_passa_por_nota_ilegivel_e_pela_lixeira(vault):
    v = vault.cfg.vault
    for nome in ("vazio", "outro"):
        (v / "_processed" / f"{nome}.html").write_text("<div id=root></div>", encoding="utf-8")
    (v / "Reference" / "2026-01-01-vazio.md").write_bytes("coração".encode("cp1252"))
    (v / "Reference" / "2026-01-01-outro.md").write_text("inventado", encoding="utf-8")
    (v / ".lixeira" / "2026-01-01-outro.md").write_text("esquecida", encoding="utf-8")
    r = repair.encontrar(vault.cfg)
    assert [a["notes"] for a in r["found"]] == [["Reference/2026-01-01-outro.md"]]


def test_voto_com_separador_de_linha_e_arquivo_com_byte_estragado(vault):
    pergunta = "onde fica" + chr(0x2028) + "o alvara"
    feedback_busca.votar(pergunta, "a.md", 1)
    arq = feedback_busca._arquivo()
    arq.write_bytes(arq.read_bytes() + b'{"vote": 1, "query": 5}\n\xff\xfe\n')
    feedback_busca.votar("outra", "b.md", -1)
    assert [v["query"] for v in feedback_busca.ler()] == [pergunta, "outra"]
    assert feedback_busca.relatorio()["votes"] == 2


def test_resumo_com_credencial_nao_fica_no_cache(monkeypatch):
    from delegation_core import cache_resultado, server
    guardados = []
    monkeypatch.setattr(cache_resultado, "ler", lambda k: None)
    monkeypatch.setattr(cache_resultado, "gravar", lambda k, v: guardados.append(v))

    class Motor:
        cfg = SimpleNamespace(is_cpu_budget=False, route=lambda **k: "local", synthesis_lang="pt", llama_model="")

        def __init__(self, saida):
            self.saida = saida

        async def invoke(self, *a, **k):
            return self.saida

        def budget(self, *a):
            return 100

    comum = "Decidido: trocar o token do cliente amanha cedo"
    for saida in (f"O token novo do cliente e {TOKEN}, trocar amanha", comum):
        motor = Motor(saida)

        async def direto(nome, fazer, motor=motor):
            return await fazer(motor)
        monkeypatch.setattr(server, "_engine", motor)
        monkeypatch.setattr(server, "_run_or_queue", direto)
        r = json.loads(asyncio.run(server.compress(source="email", raw_content="texto longo " * 60, use_local=True)))
        assert r["compressed"] == saida
    assert guardados == [comum]
