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
    # o resgate automatico so roda com o vault numa pasta sincronizada
    vault = tmp_path / "OneDrive" / "vault"
    vault.mkdir(parents=True)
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
    destino = base  # uma pasta so, sem data
    assert (destino / "LEIA-ME.txt").exists()
    gravadas = list((destino / "_sem_caminho").glob("*.md"))
    assert len(gravadas) == 1
    assert "conteudo antigo" in gravadas[0].read_text(encoding="utf-8")
    assert resgate_automatico.ler_marcador()["gravadas"] == 1
    assert sorted(p.name for p in (tmp_path / "OneDrive" / "vault").iterdir()) == ["viva.md"]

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


def test_rodada_seguinte_so_acrescenta_o_que_e_novo(tmp_path):
    """O historico grava blobs de hora em hora; cada update rodava de novo e, com uma
    pasta por dia, copiava outra vez as mesmas notas."""
    cfg, historico = _cena(tmp_path)
    _blob(historico, "# Nota perdida\n\nconteudo antigo\n")
    base = tmp_path / "recuperadas"
    assert resgate_automatico.rodar(cfg, destino_base=base)["gravadas"] == 1
    _blob(historico, "# Outra perdida\n\noutro conteudo\n")
    r = resgate_automatico.rodar(cfg, destino_base=base)
    assert r["gravadas"] == 1 and r["ja_na_pasta"] == 1
    assert len(list((base / "_sem_caminho").glob("*.md"))) == 2
    assert [p.name for p in base.iterdir() if p.is_dir()] == ["_sem_caminho"]


def test_alerta_das_notas_recuperadas_vale_uma_semana(tmp_path, monkeypatch):
    from datetime import date, timedelta
    from delegation_core import vigia
    marcador = {"data": date.today().isoformat(), "gravadas": 3, "destino": str(tmp_path)}
    monkeypatch.setattr(resgate_automatico, "ler_marcador", lambda: marcador)
    assert len(vigia.regra_notas_recuperadas(None)) == 1
    marcador["data"] = (date.today() - timedelta(days=8)).isoformat()
    assert vigia.regra_notas_recuperadas(None) == []


def test_update_lanca_o_resgate_destacado(monkeypatch):
    import subprocess
    from delegation_core import cli, config
    lancados = []
    monkeypatch.setattr(config.Config, "load", classmethod(lambda cls: SimpleNamespace(is_configured=lambda: True)))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: lancados.append((a, k)))
    r = cli._resgate_no_update()
    assert r == {"step": "resgate_automatico", "ok": True, "result": "em segundo plano"}
    assert len(lancados) == 1 and lancados[0][1]["start_new_session"] is True
    assert "resgate_automatico.rodar" in lancados[0][0][0][2]


def test_blob_ilegivel_na_primeira_rodada_e_tentado_de_novo(tmp_path):
    cfg, historico = _cena(tmp_path)
    sha = _blob(historico, "# Nota perdida\n\nconteudo antigo\n")
    arq = historico / "objetos" / sha[:2] / sha[2:]
    inteiro = arq.read_bytes()
    arq.write_bytes(b"")
    base = tmp_path / "recuperadas"
    assert resgate_automatico.rodar(cfg, destino_base=base)["gravadas"] == 0
    arq.write_bytes(inteiro)
    assert resgate_automatico.rodar(cfg, destino_base=base)["gravadas"] == 1
    assert resgate_automatico.rodar(cfg, destino_base=base) is None


def test_nova_tentativa_dos_ilegiveis_mantem_o_aviso_do_que_ja_voltou(tmp_path):
    cfg, historico = _cena(tmp_path)
    _blob(historico, "# Nota perdida\n\nconteudo antigo\n")
    sha = _blob(historico, "# Outra\n\nx\n")
    (historico / "objetos" / sha[:2] / sha[2:]).write_bytes(b"")
    base = tmp_path / "recuperadas"
    assert resgate_automatico.rodar(cfg, destino_base=base)["gravadas"] == 1
    assert resgate_automatico.rodar(cfg, destino_base=base)["gravadas"] == 1
    assert resgate_automatico.ler_marcador()["destino"]
