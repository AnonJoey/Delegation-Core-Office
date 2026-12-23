"""processes.json que existe e nao da para ler nao pode ser gravado por cima.

`ProcessTracker._read` devolvia lista vazia para qualquer falha: JSON quebrado, ou
uma leitura negada uma unica vez (no Windows, outro processo ou o antivirus com o
arquivo aberto). Quem le para mostrar pode viver com isso. Quem le para GRAVAR
nao: o `create` seguinte montava a lista nova em cima do vazio e a gravava, e 25
processos viravam 1.

O `localqueue.py` ja resolveu a mesma classe (`LeituraNegada`, PR 314): arquivo
ausente e lista vazia; arquivo que existe e nao da para ler e erro tipado para
quem ia gravar, e nada e gravado.

Os testes pedem `OSError` (a classe nova e uma), para falhar pelo motivo certo no
codigo de antes: ele nao levantava nada e gravava.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import delegation_core.server as server
from delegation_core import tracker as tracker_mod
from delegation_core.tracker import ProcessTracker


@pytest.fixture
def com_25(tmp_path):
    loja = tmp_path / "processes.json"
    t = ProcessTracker(loja)
    ids = [t.create(f"processo {i}", steps=["a", "b"])["id"] for i in range(25)]
    return t, loja, ids


def _quebrar(loja: Path) -> bytes:
    """Corta o fim do JSON, como uma copia pela metade."""
    quebrado = loja.read_bytes()[:-40]
    loja.write_bytes(quebrado)
    return quebrado


def _negar_uma_leitura(monkeypatch, loja: Path) -> list:
    real = Path.read_text
    negadas = []

    def read_text(self, *a, **k):
        if self == loja and not negadas:
            negadas.append(1)
            raise PermissionError(13, "Acesso negado", str(loja))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    return negadas


def test_create_sobre_json_quebrado_nao_grava_por_cima(com_25):
    t, loja, _ = com_25
    quebrado = _quebrar(loja)

    with pytest.raises(OSError) as e:
        t.create("o que apagaria os outros")

    assert loja.read_bytes() == quebrado, "o arquivo quebrado fica como estava, para alguem consertar"
    assert isinstance(e.value, tracker_mod.ArmazemIlegivel) and not e.value.transitorio
    assert str(loja) in str(e.value) and "nothing was written" in str(e.value)


def test_update_claim_e_release_tambem_nao_gravam_sobre_json_quebrado(com_25):
    t, loja, ids = com_25
    quebrado = _quebrar(loja)

    for chamada in (lambda: t.update(ids[0], note="nota"),
                    lambda: t.claim(ids[0], "agente"),
                    lambda: t.release(ids[0], "agente")):
        with pytest.raises(OSError):
            chamada()
        assert loja.read_bytes() == quebrado


def test_leitura_negada_uma_vez_nao_esvazia_o_armazem(com_25, monkeypatch):
    t, loja, _ = com_25
    antes = loja.read_bytes()
    negadas = _negar_uma_leitura(monkeypatch, loja)

    with pytest.raises(OSError) as e:
        t.create("chegou na hora errada")

    assert negadas == [1] and loja.read_bytes() == antes
    assert isinstance(e.value, tracker_mod.ArmazemIlegivel) and e.value.transitorio
    # A leitura seguinte passa: o pedido refeito entra e os 25 continuam la.
    t.create("refeito")
    assert len(t.list_processes(status="all")) == 26


def test_quem_so_le_continua_recebendo_lista_vazia(com_25):
    """A metade que ja era assim e fica: listar, buscar e resumir nao levantam."""
    t, loja, ids = com_25
    _quebrar(loja)

    assert t.list_processes(status="all") == [] and t.get(ids[0]) is None
    assert t.summary()["active_count"] == 0 and t.watchdog()["count"] == 0


def test_arquivo_ausente_ou_em_branco_e_lista_vazia_e_aceita_gravacao(tmp_path):
    loja = tmp_path / "processes.json"
    t = ProcessTracker(loja)
    loja.unlink()
    assert t.create("primeiro")["id"].startswith("proc_")
    loja.write_text("  \n", encoding="utf-8")  # em branco nao guarda processo nenhum
    assert t.create("segundo")["id"].startswith("proc_")
    assert [p["name"] for p in t.list_processes(status="all")] == ["segundo"]


def test_a_ferramenta_devolve_erro_visivel_e_nao_um_id(com_25, monkeypatch):
    t, loja, ids = com_25
    quebrado = _quebrar(loja)
    monkeypatch.setattr(server, "_tracker", t)

    for texto in (server.process_create("novo"),
                  server.process_update(ids[0], note="nota"),
                  server.process_update_full(ids[0], status="done"),
                  server.process_claim(ids[0])):
        r = json.loads(texto)
        assert r.get("error_type") == "failure" and "id" not in r and "process" not in r, r
        assert "could not be read" in r["error"]
    assert loja.read_bytes() == quebrado


def test_a_ferramenta_diz_que_a_leitura_negada_pode_ser_tentada_de_novo(com_25, monkeypatch):
    t, loja, _ = com_25
    monkeypatch.setattr(server, "_tracker", t)
    _negar_uma_leitura(monkeypatch, loja)

    r = json.loads(server.process_create("novo"))

    assert r.get("error_type") == "unavailable" and r.get("retryable") is True and "id" not in r
