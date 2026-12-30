"""A trava de thread nao pode ficar presa quando a trava de arquivo falha.

`ProcessTracker._travado` e `perguntas._travado` pegavam a trava de thread e so
depois a de arquivo, as duas numa `ExitStack` devolvida a quem chamou. Quando a
segunda falhava (o `.lock` nao abre, ou outro processo segura o flock alem do
prazo), a pilha era descartada sem fechar e a trava de thread ficava presa para
sempre: a escrita seguinte pendurava, e no daemon ela pendura segurando a trava
global das ferramentas de escrita. Medido em 29/12/2026: 1a escrita com o
`.lock` sem permissao, PermissionError em 0,00 s; 2a escrita, com o `.lock` ja
bom, sem resposta em 4 s.

Cada escrita "seguinte" roda numa thread com prazo: com o defeito de volta o
teste falha em segundos em vez de pendurar a suite.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

import pytest

from delegation_core import locking, perguntas
from delegation_core.locking import TravaIndisponivel, arquivo_travado
from delegation_core.tracker import ProcessTracker

PRAZO = 3.0


def _com_prazo(fn, prazo: float = PRAZO):
    """Roda `fn` noutra thread: (terminou dentro do prazo, o que devolveu ou levantou)."""
    saida = {}

    def roda():
        try:
            saida["r"] = fn()
        except BaseException as e:  # noqa: BLE001 - o teste quer ver qualquer falha
            saida["e"] = e

    t = threading.Thread(target=roda, daemon=True)
    t.start()
    t.join(prazo)
    return (not t.is_alive()), saida


@contextmanager
def _trava_que_nao_abre(caminho, espera: float = 0.0):
    raise PermissionError(13, "Permission denied", str(caminho))
    yield  # pragma: no cover


def _trava_de_prazo_curto(caminho, espera: float = 0.0):
    return arquivo_travado(caminho, espera=0.1)


@pytest.fixture
def com_um(tmp_path):
    loja = tmp_path / "processes.json"
    t = ProcessTracker(loja)
    return t, loja, t.create("ja gravado", steps=["a"])["id"]


def test_tracker_solta_a_trava_quando_o_lock_nao_abre(com_um, monkeypatch):
    t, _, pid = com_um
    with monkeypatch.context() as m:
        m.setattr(locking, "arquivo_travado", _trava_que_nao_abre)
        with pytest.raises(PermissionError):
            t.update(pid, note="n1")

    terminou, saida = _com_prazo(lambda: t.update(pid, note="n2"))
    assert terminou, f"a escrita seguinte nao respondeu em {PRAZO:.0f} s"
    assert "e" not in saida, saida
    assert [n["text"] for n in t.get(pid)["notes"]] == ["n2"]
    assert not t._lock.locked()


def test_tracker_solta_a_trava_quando_o_flock_esta_ocupado(com_um, monkeypatch):
    t, loja, pid = com_um
    monkeypatch.setattr(locking, "arquivo_travado", _trava_de_prazo_curto)
    with arquivo_travado(loja):          # outro dono do flock (outro descritor)
        with pytest.raises(TravaIndisponivel):
            t.create("nao entra")

    for chamada in (lambda: t.create("entra"), lambda: t.claim(pid, "agente"),
                    lambda: t.release(pid, "agente")):
        terminou, saida = _com_prazo(chamada)
        assert terminou, f"a escrita seguinte nao respondeu em {PRAZO:.0f} s"
        assert "e" not in saida, saida
    assert sorted(p["name"] for p in t.list_processes("all")) == ["entra", "ja gravado"]
    assert not t._lock.locked()


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "vault"
    r.mkdir()
    return r


@pytest.mark.parametrize("trava_ruim, erro", [
    (_trava_que_nao_abre, PermissionError),
    (_trava_de_prazo_curto, TravaIndisponivel),
])
def test_perguntas_solta_a_trava_quando_a_de_arquivo_falha(raiz, monkeypatch, trava_ruim, erro):
    # Trava nova so para este teste: com o defeito de volta, a presa nao pendura o resto da suite.
    trava = threading.Lock()
    monkeypatch.setattr(perguntas, "_TRAVA", trava)
    with monkeypatch.context() as m:
        m.setattr(locking, "arquivo_travado", trava_ruim)
        with arquivo_travado(perguntas._arquivo()):
            with pytest.raises(erro):
                perguntas.registrar(raiz, "primeira")

    terminou, saida = _com_prazo(lambda: perguntas.registrar(raiz, "segunda"))
    assert terminou, f"a escrita seguinte nao respondeu em {PRAZO:.0f} s"
    assert "e" not in saida, saida
    assert [q["question"] for q in perguntas.listar("open")] == ["segunda"]
    assert not trava.locked()
