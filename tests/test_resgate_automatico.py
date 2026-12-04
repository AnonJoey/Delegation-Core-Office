from __future__ import annotations

import hashlib
import zlib
from types import SimpleNamespace

from delegation_core import resgate_automatico


def _blob(historico, texto):
    sha = hashlib.sha256(texto.encode()).hexdigest()
    arq = historico / "objetos" / sha[:2] / sha[2:]
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_bytes(zlib.compress(texto.encode()))
    return sha


def _cena(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "viva.md").write_text("# Viva\n\nainda aqui\n", encoding="utf-8")
    historico = tmp_path / "historico"
    historico.mkdir()
    return SimpleNamespace(vault=str(vault), historico_path=str(historico)), historico


def test_grava_a_nota_perdida_uma_vez(tmp_path):
    cfg, historico = _cena(tmp_path)
    _blob(historico, "# Nota perdida\n\nconteudo antigo\n")
    base = tmp_path / "recuperadas"

    r = resgate_automatico.rodar(cfg, destino_base=base)

    assert r is not None and r["gravadas"] == 1
    destino = base / r["data"]
    assert (destino / "LEIA-ME.txt").exists()
    gravadas = list((destino / "_sem_caminho").glob("*.md"))
    assert len(gravadas) == 1
    assert "conteudo antigo" in gravadas[0].read_text(encoding="utf-8")
    assert resgate_automatico.ler_marcador()["gravadas"] == 1
    assert sorted(p.name for p in (tmp_path / "vault").iterdir()) == ["viva.md"]

    gravadas[0].unlink()
    assert resgate_automatico.rodar(cfg, destino_base=base) is None
    assert not list((destino / "_sem_caminho").glob("*.md"))


def test_nada_a_recuperar_nao_cria_pasta(tmp_path):
    cfg, historico = _cena(tmp_path)
    _blob(historico, "# Viva\n\nainda aqui\n")
    base = tmp_path / "recuperadas"

    r = resgate_automatico.rodar(cfg, destino_base=base)

    assert r is not None and r["gravadas"] == 0
    assert not base.exists()
    assert resgate_automatico.ler_marcador() is not None


def test_excecao_interna_devolve_none(tmp_path, monkeypatch):
    cfg, historico = _cena(tmp_path)
    _blob(historico, "# Nota perdida\n\nconteudo\n")

    def explode(*a, **k):
        raise RuntimeError("falha de proposito")

    monkeypatch.setattr(resgate_automatico, "resgatar", explode)
    assert resgate_automatico.rodar(cfg, destino_base=tmp_path / "recuperadas") is None
    assert not (tmp_path / "recuperadas").exists()
