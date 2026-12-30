"""O que a revisao independente achou nas correcoes de 30/12/2026, cada caso reproduzido antes de corrigir."""

from __future__ import annotations

import os

import pytest

from delegation_core import digestao_vault, downloader, junk
from delegation_core.config import Config


@pytest.fixture
def sessoes(tmp_path, monkeypatch):
    monkeypatch.setattr("delegation_core.config.CONFIG_DIR", tmp_path / "dc")
    pasta = tmp_path / "vault" / "Sessions"
    pasta.mkdir(parents=True)
    return Config(vault_path=str(tmp_path / "vault"), vault_folders=["Sessions"]), pasta


COMPACTADA = "---\ntitle: x\ncompacted: true\n---\n\n## Resumo\n"
BRUTA = "---\ntype: session-transcript\n---\n\n### You\noi\n\n### Claude\nola\n"


def test_sessao_curada_e_compactada_ainda_cura_o_dia(sessoes):
    cfg, pasta = sessoes
    (pasta / "2026-01-05-Session Transcript abc.md").write_text(BRUTA, encoding="utf-8")
    assert len(digestao_vault.pendentes(cfg)) == 1
    (pasta / "2026-01-05-Sessao curada.md").write_text(COMPACTADA, encoding="utf-8")
    assert digestao_vault.pendentes(cfg) == []


def test_indice_de_parte_compactada_continua_fora_da_fila(sessoes):
    cfg, pasta = sessoes
    (pasta / "Transcript reuniao-parte-1.md").write_text(COMPACTADA, encoding="utf-8")
    (pasta / "Transcript reuniao.md").write_text("[[Transcript reuniao-parte-1]]\n", encoding="utf-8")
    assert digestao_vault.pendentes(cfg) == []


def test_modelo_presente_em_pasta_so_de_leitura(tmp_path, monkeypatch):
    modelo = {"filename": "m.gguf", "name": "m", "url": "http://x"}

    def sem_permissao(*a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(downloader, "arquivo_travado", sem_permissao)
    with pytest.raises(PermissionError):
        downloader.download_model(modelo, tmp_path)
    (tmp_path / "m.gguf").write_bytes(b"GGUF" + os.urandom(8))
    assert downloader.download_model(modelo, tmp_path) == tmp_path / "m.gguf"


def test_texto_oficial_da_creative_commons_e_licenca():
    assert junk.is_junk("cc.txt", "Attribution-ShareAlike 4.0 International\n\n====\n\nCreative Commons Corporation is not...")
    assert junk.is_junk("nota.md", "Attribution of the 4.0 report\n\nQuem fez cada parte.") is None
