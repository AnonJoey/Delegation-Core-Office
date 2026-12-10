"""A ingestao cobre segredo antes de indexar, como a escrita de nota ja fazia.

09/12/2026, servidor gss: o indice tinha o texto de um client_secret OAuth do Google
(prefixo GOCSPX-) de um .json ingerido de ~/Downloads. A ingestao era o unico caminho
que escreve no indice sem passar pelo pacote `segredos`, e o pacote nao conhecia o prefixo.
Os segredos daqui sao montados no teste, nenhum e de verdade.
"""
import json

import pytest

from delegation_core.config import Config
from delegation_core.ingest import IngestManager
from delegation_core.segredos import redigir

OAUTH = "GOCSPX-" + "Ab1_" * 7          # 28 depois do prefixo, como o do console
ANTHROPIC = "sk-ant-" + "x9Y8" * 10


class VaultQueGuardaTexto:
    def __init__(self, cfg):
        self.cfg = cfg
        self.textos: dict[str, str] = {}
        self.collection = None

    def index_note(self, content, metadata, doc_id=""):
        self.textos[doc_id] = content

    def _ensure_ready(self):
        pass


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    import delegation_core.ingest as ingest_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(ingest_mod, "_REGISTRY_FILE", tmp_path / "ingested_sources.json")
    return Config(vault_path=str(tmp_path / "vault"))


def _fonte(tmp_path):
    src = tmp_path / "baixados"
    src.mkdir()
    (src / "cliente.json").write_text(json.dumps({"installed": {
        "client_id": "123-abc.apps.googleusercontent.com", "client_secret": OAUTH}}), encoding="utf-8")
    (src / "anotacao.md").write_text(f"# Chaves\n\nA chave da API e {ANTHROPIC} e fica aqui.\n", encoding="utf-8")
    return src


def test_o_texto_indexado_nao_tem_o_segredo_e_a_resposta_conta(cfg, tmp_path):
    vault = VaultQueGuardaTexto(cfg)
    r = IngestManager(vault).ingest(str(_fonte(tmp_path)))
    tudo = "\n".join(vault.textos.values())
    assert vault.textos, r
    assert OAUTH not in tudo and ANTHROPIC not in tudo
    assert "[REDIGIDO:google_oauth" in tudo and "[REDIGIDO:anthropic" in tudo
    assert "client_id" in tudo and "fica aqui" in tudo
    assert r["secrets_redacted"] == {"google_oauth": 1, "anthropic": 1}
    assert OAUTH not in json.dumps(r) and ANTHROPIC not in json.dumps(r)


def test_com_redigir_segredos_desligado_o_texto_entra_como_esta(cfg, tmp_path):
    cfg.redigir_segredos = False
    vault = VaultQueGuardaTexto(cfg)
    r = IngestManager(vault).ingest(str(_fonte(tmp_path)))
    tudo = "\n".join(vault.textos.values())
    assert OAUTH in tudo and ANTHROPIC in tudo
    assert "secrets_redacted" not in r


def test_sem_segredo_a_resposta_nao_traz_a_chave(cfg, tmp_path):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text("# Nota\n\n" + "texto comum " * 30, encoding="utf-8")
    vault = VaultQueGuardaTexto(cfg)
    r = IngestManager(vault).ingest(str(src))
    assert vault.textos and "secrets_redacted" not in r


def test_o_server_token_tambem_e_coberto_na_ingestao(cfg, tmp_path):
    cfg.server_token = "tok_" + "Zz9" * 8
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text(f"# Config\n\ntoken: {cfg.server_token}\n" + "texto " * 30, encoding="utf-8")
    vault = VaultQueGuardaTexto(cfg)
    r = IngestManager(vault).ingest(str(src))
    assert cfg.server_token not in "\n".join(vault.textos.values())
    assert r["secrets_redacted"] == {"conhecido": 1}


def test_padrao_do_client_secret_do_google():
    texto, n = redigir(f'"client_secret": "{OAUTH}"')
    assert OAUTH not in texto and n == {"google_oauth": 1}
    assert texto.endswith(f'[REDIGIDO:google_oauth:{OAUTH[-4:]}]"')
    # prefixo sem o corpo de 20+ nao e segredo
    assert redigir("GOCSPX-curto")[1] == {}
