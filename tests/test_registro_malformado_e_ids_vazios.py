"""Registro de processos editado a mao ou criado por varios ao mesmo tempo, e o id vazio nos outros registros.

Achados da revisao de 29/12/2026.
"""
import json
import multiprocessing as mp

import pytest

from delegation_core import perguntas
from delegation_core.memoria import Propostas
from delegation_core.tracker import ProcessTracker, recibo

BOM = {"id": "proc_aaaaaa", "name": "bom", "description": "", "status": "active",
       "created": "2026-12-29T10:00:00", "updated": "2026-12-29T10:00:00",
       "steps": [{"index": 0, "description": "x", "done": True, "completed_at": None}], "notes": []}


@pytest.mark.parametrize("ruim", [
    None, "texto solto", 7, {}, {"id": "proc_b"}, {**BOM, "id": "proc_b", "steps": 5},
    {**BOM, "id": "proc_b", "steps": ["um passo", {"description": "sem done"}], "notes": ["nota solta"]},
    {**BOM, "id": "proc_b", "updated": None}, {**BOM, "id": 12, "name": None}])
def test_uma_entrada_ruim_nao_derruba_o_registro(tmp_path, ruim):
    arq = tmp_path / "processes.json"
    arq.write_text(json.dumps([ruim, BOM]), encoding="utf-8")
    t = ProcessTracker(arq)
    assert t.summary()["active_count"] >= 1
    assert "proc_aaaaaa" in [p["id"] for p in t.list_processes("all", query="b") + t.list_processes("active")]
    assert t.update("proc_aaaaaa", note="segue")["notes"][-1]["text"] == "segue"
    assert t.get("proc_aaaaaa")["steps"] == BOM["steps"]


def _criar(caminho, barreira, i):
    barreira.wait()
    ProcessTracker(caminho).create(f"p{i}")


def test_varios_processos_criam_com_o_arquivo_ausente(tmp_path):
    """Garante a propriedade; a janela e curta e o defeito de antes nem sempre aparece em duas rodadas.
    Quem o segura e o teste seguinte."""
    ctx = mp.get_context("spawn")
    with ctx.Pool(1) as aquecer:  # importa o pacote uma vez, para a falha de import nao parecer corrida
        aquecer.apply(len, ((),))
    for rodada in range(2):
        arq = tmp_path / str(rodada) / "processes.json"
        b = ctx.Barrier(6)
        ps = [ctx.Process(target=_criar, args=(arq, b, i)) for i in range(6)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(60)
        assert [p.exitcode for p in ps] == [0] * 6
        assert len(json.loads(arq.read_text(encoding="utf-8"))) == 6


def test_o_arquivo_inicial_nao_apaga_o_que_outro_criou_no_meio(tmp_path, monkeypatch):
    """A mesma corrida, forcada: o outro processo cria entre o `exists()` e a gravacao."""
    from contextlib import contextmanager
    arq = tmp_path / "processes.json"
    original = ProcessTracker._travado

    @contextmanager
    def outro_chega_antes(self):
        with original(self):
            if not arq.exists():
                arq.write_text(json.dumps([BOM]), encoding="utf-8")
            yield

    monkeypatch.setattr(ProcessTracker, "_travado", outro_chega_antes)
    assert [p["id"] for p in ProcessTracker(arq).list_processes()] == ["proc_aaaaaa"]


def test_recibo_avisa_passo_negativo():
    assert "warning" in recibo(BOM, -7) and "warning" not in recibo(BOM, -1)


# ── id vazio ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("vazio", ["", "  "])
def test_id_vazio_nao_escolhe_a_unica_pergunta(vazio):
    with pytest.raises(perguntas.ErroDePergunta):
        perguntas._achar([{"id": "q_1"}], vazio)
    assert perguntas._achar([{"id": "q_1"}], "q_")["id"] == "q_1"


@pytest.mark.parametrize("vazio", ["", "  "])
def test_id_vazio_nao_escolhe_a_unica_proposta(tmp_path, vazio):
    p = Propostas(tmp_path / "p.json")
    assert p._achar([{"id": "prop_1"}], vazio) is None
    assert p._achar([{"id": "prop_1"}], "prop")["id"] == "prop_1"


def test_id_vazio_nao_aprova_o_unico_pedido(tmp_path):
    from delegation_core.governanca.aprovacoes import Aprovacoes
    a = Aprovacoes(tmp_path / "a.json")
    a._gravar([{"id": "apr_1", "status": "pending", "created": a._relogio().isoformat(),
                "expires": "2999-01-01T00:00:00+00:00"}])
    assert a.decidir("", True) is None and a.decidir(" ", True) is None
    assert a._ler()[0]["status"] == "pending"
