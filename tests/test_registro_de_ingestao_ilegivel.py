"""ingested_sources.json ilegivel virava registro vazio e era gravado por cima.

`ingest._load_registry` devolve `{}` para qualquer falha de leitura, e quem
gravava usava a mesma leitura: com o arquivo truncado, ou com UMA leitura negada
(o arquivo aberto por outro processo no Windows), o `ingest` tratava todo arquivo
como novo, reembutia a fonte inteira e trocava o registro de todas as fontes por
uma entrada so. O `forget` era pior: apagava os trechos do indice e gravava `{}`
por cima do registro, mesmo sem ter achado entrada nenhuma.

Agora quem le para gravar recebe `RegistroIlegivel` (um `OSError`) quando o
arquivo existe e nao da para ler: nada e gravado, o arquivo fica como estava, e
`ingest` e `forget` respondem com erro que diz o arquivo, antes de embutir ou
apagar qualquer coisa. Arquivo ausente ou em branco continua registro vazio, e
quem so le (`status`, a reconstrucao pelo indice) continua recebendo `{}`. A
mesma regra do `ArmazemIlegivel` do tracker e do `RegistroIlegivel` dos grafos.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import delegation_core.config as config_mod
from delegation_core import ingest
from delegation_core.config import Config

#: Tres fontes registradas, como o registro de uma maquina em uso.
FONTES = {f"/fonte/{n}": {"indexed_count": 3, "files": {f"/fonte/{n}/a.txt": [1.0, 10]}} for n in "abc"}
INTEIRO = json.dumps(FONTES, indent=2)
QUEBRADO = INTEIRO[: len(INTEIRO) // 2]  # a escrita que parou no meio


class _Colecao:
    def __init__(self, rows=None):
        self.rows = dict(rows or {})

    def get(self, where=None, include=None, limit=None, offset=None):
        itens = [(i, m) for i, m in self.rows.items()
                 if not where or all(m.get(k) == v for k, v in where.items())]
        if offset is not None and limit is not None:
            itens = itens[offset:offset + limit]
        return {"ids": [i for i, _ in itens], "metadatas": [m for _, m in itens]}

    def delete(self, ids):
        for i in ids:
            self.rows.pop(i, None)

    def count(self):
        return len(self.rows)


class _Vault:
    def __init__(self, cfg, rows=None):
        self.cfg = cfg
        self.indexed = []
        self.collection = _Colecao(rows)

    def index_note(self, content, metadata, doc_id=""):
        self.indexed.append(metadata)
        self.collection.rows[doc_id or str(len(self.collection.rows))] = dict(metadata)

    def stamp_indexed(self, rel_paths):
        return len(rel_paths)

    def _ensure_ready(self):
        pass


@pytest.fixture
def registro(tmp_path, monkeypatch):
    alvo = tmp_path / "ingested_sources.json"
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(ingest, "_REGISTRY_FILE", alvo)
    return alvo


@pytest.fixture
def gerente(registro, tmp_path):
    (tmp_path / "vault").mkdir()
    return ingest.IngestManager(_Vault(Config(vault_path=str(tmp_path / "vault"))))


@pytest.fixture
def pasta(tmp_path):
    src = tmp_path / "documentos"
    src.mkdir()
    (src / "nota.txt").write_text("um texto para a ingestao", encoding="utf-8")
    return src


def _leitura_negada_uma_vez(monkeypatch, alvo: Path) -> list[int]:
    """A proxima leitura do registro levanta PermissionError; as seguintes leem de verdade."""
    ler = Path.read_text
    negadas: list[int] = []

    def ler_falso(self, *args, **kwargs):
        if self == alvo and not negadas:
            negadas.append(1)
            raise PermissionError(13, "Permission denied", str(alvo))
        return ler(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", ler_falso)
    return negadas


# ── quem grava ───────────────────────────────────────────────────────────────

def test_update_com_registro_quebrado_nao_grava_por_cima(registro):
    registro.write_text(QUEBRADO, encoding="utf-8")

    ingest._update_source_entry("/fonte/nova", {"indexed_count": 1})

    assert registro.read_text(encoding="utf-8") == QUEBRADO, "o registro quebrado foi trocado"


def test_update_com_uma_leitura_negada_nao_perde_as_outras_fontes(registro, monkeypatch):
    registro.write_text(INTEIRO, encoding="utf-8")
    negadas = _leitura_negada_uma_vez(monkeypatch, registro)

    ingest._update_source_entry("/fonte/nova", {"indexed_count": 1})

    assert negadas == [1], "o teste nao negou leitura nenhuma"
    assert set(json.loads(registro.read_text(encoding="utf-8"))) >= set(FONTES), "as fontes registradas sumiram"


def test_remove_com_registro_quebrado_nao_grava_por_cima(registro):
    registro.write_text(QUEBRADO, encoding="utf-8")

    assert ingest._remove_source_entry("/fonte/a") is False
    assert registro.read_text(encoding="utf-8") == QUEBRADO


def test_ler_para_gravar_levanta_dizendo_o_arquivo(registro):
    registro.write_text(QUEBRADO, encoding="utf-8")

    with pytest.raises(OSError) as e:
        ingest._load_registry(para_gravar=True)

    assert str(registro) in str(e.value) and e.value.transitorio is False


# ── as ferramentas ───────────────────────────────────────────────────────────

def test_ingest_com_registro_quebrado_responde_erro_e_nao_embute_nada(gerente, registro, pasta):
    registro.write_text(QUEBRADO, encoding="utf-8")

    r = gerente.ingest(str(pasta))

    assert r.get("error_type") == "failure" and str(registro) in r["error"], r
    assert gerente._vault.indexed == [], "a fonte foi reembutida em cima de um registro que nao se leu"
    assert registro.read_text(encoding="utf-8") == QUEBRADO


def test_ingest_com_leitura_negada_responde_que_da_para_tentar_de_novo(gerente, registro, pasta, monkeypatch):
    registro.write_text(INTEIRO, encoding="utf-8")
    _leitura_negada_uma_vez(monkeypatch, registro)

    r = gerente.ingest(str(pasta))

    assert r.get("error_type") == "unavailable" and r.get("retryable") is True, r
    assert gerente._vault.indexed == []
    assert registro.read_text(encoding="utf-8") == INTEIRO

    # A leitura seguinte da certo: a ingestao roda e as outras fontes continuam no registro.
    r = gerente.ingest(str(pasta))
    assert r["indexed"] == 1
    assert set(json.loads(registro.read_text(encoding="utf-8"))) == set(FONTES) | {str(pasta.resolve())}


def test_forget_com_registro_quebrado_responde_erro_e_nao_apaga_nada(gerente, registro, tmp_path):
    registro.write_text(QUEBRADO, encoding="utf-8")
    fonte = str(tmp_path.resolve() / "antiga")
    gerente._vault.collection.rows["x"] = {"is_external": "true", "path": fonte + "/a.txt", "source_folder": fonte}

    r = gerente.forget(fonte)

    assert r.get("error_type") == "failure" and str(registro) in r["error"], r
    assert "x" in gerente._vault.collection.rows, "os trechos sairam do indice com o registro ilegivel"
    assert registro.read_text(encoding="utf-8") == QUEBRADO, "o forget gravou por cima do registro"


# ── o que nao muda ───────────────────────────────────────────────────────────

def test_registro_ausente_continua_sendo_registro_vazio(gerente, registro, pasta):
    r = gerente.ingest(str(pasta))

    assert r["indexed"] == 1
    assert set(json.loads(registro.read_text(encoding="utf-8"))) == {str(pasta.resolve())}


def test_registro_em_branco_continua_sendo_registro_vazio(gerente, registro, pasta):
    registro.write_text("", encoding="utf-8")

    r = gerente.ingest(str(pasta))

    assert r["indexed"] == 1
    assert set(json.loads(registro.read_text(encoding="utf-8"))) == {str(pasta.resolve())}


def test_quem_so_le_continua_recebendo_registro_vazio(gerente, registro):
    registro.write_text(QUEBRADO, encoding="utf-8")

    assert ingest._load_registry() == {}
    assert gerente.status()["sources"] == {}
    assert registro.read_text(encoding="utf-8") == QUEBRADO
