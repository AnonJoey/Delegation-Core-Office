"""O vigia abre alerta quando a digestao para e quando a fila do modelo local nao anda.

Ate 22/12/2026 esses sinais iam so para o log do daemon: a digestao horaria roda numa thread propria e
o resultado dela virava uma linha `digestao em segundo plano: {...}`; a espera estourada na fila do
modelo (`FilaParada`) chegava a quem fez o pedido. No dia, a digestao ficou 54 minutos parada e quem
viu foi uma pessoa conferindo a fila a mao.

Um alerta aberto vai para `alerts()`, para o `attention` do `heartbeat` e para o resumo de inicio de
sessao da maquina em que o daemon roda (atencao.py grava o arquivo que o resumo le, e ele e local).
Nenhum teste mede tempo de parede: o relogio do estado de andamento e trocado.
"""
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import httpx
import pytest

from delegation_core import atencao, digestao_andamento, digestao_vault, vigia
from delegation_core import engine as E
from delegation_core.alertas import MotorDeAlertas
from delegation_core.config import Config
from delegation_core.engine import FilaParada
from delegation_core.locking import arquivo_travado
from tests._espera import PRAZO_S
from tests.test_digestao_andamento import _bruta, _resumos, modelo, relogio, vault  # noqa: F401 - fixtures

TETO = digestao_andamento.TETO_SEM_SINAL_S


def _ctx(v):
    return SimpleNamespace(cfg=v.cfg)


def _sujeitos(disparos):
    return [d.sujeito for d in disparos]


def _falha(system, prompt):
    raise RuntimeError("o modelo devolveu lixo")


def _sem_vaga(system, prompt):
    raise FilaParada("the local model queue did not move: no slot opened in 900s")


# ── digestao_parada ─────────────────────────────────────────────────────────

def test_digestao_que_anda_nao_abre_alerta(vault, relogio):
    _bruta(vault, "transcript-aaaa1111.md")
    r = digestao_vault.digerir(vault, perguntar=modelo())
    assert len(r["feitos"]) == 1
    assert vigia.regra_digestao_parada(_ctx(vault)) == []
    assert digestao_andamento.situacao() == {"dona": None, "ultima_tomada": None, "execucoes": {"sem_andar": 0}}


def test_tres_execucoes_sem_resumir_nada_com_pendente_abrem_alerta_com_o_motivo(vault, relogio):
    _bruta(vault, "transcript-aaaa1111.md")
    for n in (1, 2):
        r = digestao_vault.digerir(vault, perguntar=_sem_vaga)
        assert r["feitos"] == [] and "queue did not move" in r["servidor_travado"]
        assert vigia.regra_digestao_parada(_ctx(vault)) == []          # uma ou duas sao tropeco
        relogio.agora += 3600
    digestao_vault.digerir(vault, perguntar=_sem_vaga)
    d = vigia.regra_digestao_parada(_ctx(vault))
    assert _sujeitos(d) == ["fila_sem_andar"]
    assert "3 execucoes seguidas" in d[0].mensagem and "1 transcricoes pendentes" in d[0].mensagem
    assert "queue did not move" in d[0].mensagem                        # o motivo da ultima
    assert d[0].detalhe["desde"] == relogio.agora - 7200                # a primeira das tres


def test_uma_execucao_que_resume_fecha_o_alerta(vault, relogio):
    _bruta(vault, "transcript-aaaa1111.md")
    for _ in range(3):
        digestao_vault.digerir(vault, perguntar=_sem_vaga)
    assert _sujeitos(vigia.regra_digestao_parada(_ctx(vault))) == ["fila_sem_andar"]
    assert len(digestao_vault.digerir(vault, perguntar=modelo())["feitos"]) == 1
    assert vigia.regra_digestao_parada(_ctx(vault)) == []


def test_fila_vazia_nao_conta_como_execucao_sem_andar(vault, relogio):
    for _ in range(5):
        assert digestao_vault.digerir(vault, perguntar=_sem_vaga)["pendentes_antes"] == 0
    assert vigia.regra_digestao_parada(_ctx(vault)) == []


def test_quem_voltou_em_andamento_nao_conta(vault, relogio):
    """A execucao que nao teve a vez nao viu a fila: tres horarias durante uma noturna longa nao sao alerta."""
    _bruta(vault, "transcript-aaaa1111.md")
    preso, solta = threading.Event(), threading.Event()

    def devagar(system, prompt):
        preso.set()
        assert solta.wait(PRAZO_S)
        return modelo()(system, prompt)

    longa = threading.Thread(target=digestao_vault.digerir, args=(vault,), kwargs={"perguntar": devagar})
    longa.start()
    try:
        assert preso.wait(PRAZO_S)
        for _ in range(4):
            assert digestao_vault.digerir(vault, perguntar=modelo())["em_andamento"] is True
            relogio.agora += 60
        assert digestao_andamento.situacao()["execucoes"] == {"sem_andar": 0}
        assert vigia.regra_digestao_parada(_ctx(vault)) == []
    finally:
        solta.set()
        longa.join(PRAZO_S)


@pytest.mark.parametrize("resultado", [
    {"em_andamento": True, "feitos": [], "falhas": [], "vazias": []},   # nao viu a fila
    {"superada": True, "parou_em": "transcript-aaaa1111.md", "pendentes_antes": 1, "feitos": [], "falhas": []},
    {"desligado": True},
    {"skipped": "agent_mode", "pending": 4},
])
def test_resultado_de_quem_nao_digeriu_nao_zera_nem_soma(vault, relogio, resultado):
    """Sem `pendentes_antes`, um desses resultados passaria por fila vazia e fecharia o alerta aberto."""
    _bruta(vault, "transcript-aaaa1111.md")
    for _ in range(3):
        digestao_vault.digerir(vault, perguntar=_sem_vaga)
    antes = digestao_andamento.situacao()["execucoes"]
    digestao_andamento.registrar_execucao(resultado)
    assert digestao_andamento.situacao()["execucoes"] == antes and antes["sem_andar"] == 3


def test_dona_sem_sinal_alem_do_teto_abre_alerta_e_a_vez_tomada_fica_visivel_24_h(vault, relogio):
    _bruta(vault, "transcript-aaaa1111.md")
    preso, solta = threading.Event(), threading.Event()

    def presa(system, prompt):
        preso.set()
        assert solta.wait(PRAZO_S)
        return modelo("PRESA")(system, prompt)

    parada = threading.Thread(target=digestao_vault.digerir, args=(vault,), kwargs={"perguntar": presa})
    parada.start()
    try:
        assert preso.wait(PRAZO_S)
        relogio.agora += TETO - 1
        assert vigia.regra_digestao_parada(_ctx(vault)) == []           # dentro do teto, esta trabalhando
        relogio.agora += 61
        d = vigia.regra_digestao_parada(_ctx(vault))
        assert _sujeitos(d) == ["sem_sinal"]
        assert "sem sinal ha 31 min" in d[0].mensagem and "transcript-aaaa1111.md" in d[0].mensagem

        r = digestao_vault.digerir(vault, perguntar=modelo())           # a proxima assume a vez
        assert r["assumiu_a_vez_de"]["transcricao"] == "transcript-aaaa1111.md" and len(r["feitos"]) == 1
        d = vigia.regra_digestao_parada(_ctx(vault))
        assert _sujeitos(d) == ["vez_tomada"]
        assert "31 min sem sinal em transcript-aaaa1111.md" in d[0].mensagem
        relogio.agora += digestao_andamento.TOMADA_VISIVEL_S - 1
        assert _sujeitos(vigia.regra_digestao_parada(_ctx(vault))) == ["vez_tomada"]
        relogio.agora += 2
        assert vigia.regra_digestao_parada(_ctx(vault)) == []
    finally:
        solta.set()
        parada.join(PRAZO_S)


def test_a_execucao_superada_nao_mexe_na_contagem(vault, relogio):
    """A que perdeu a vez acorda depois e para sem gravar: a contagem e de quem assumiu."""
    _bruta(vault, "transcript-aaaa1111.md")
    preso, solta = threading.Event(), threading.Event()
    saida = {}

    def presa(system, prompt):
        preso.set()
        assert solta.wait(PRAZO_S)
        return "- DONE: tarde demais"

    parada = threading.Thread(target=lambda: saida.update(digestao_vault.digerir(vault, perguntar=presa)))
    parada.start()
    assert preso.wait(PRAZO_S)
    relogio.agora += TETO + 1
    for _ in range(3):
        digestao_vault.digerir(vault, perguntar=_sem_vaga)              # a que assumiu nao consegue vaga
    antes = digestao_andamento.situacao()["execucoes"]
    assert antes["sem_andar"] == 3
    solta.set()
    parada.join(PRAZO_S)
    assert saida.get("superada") is True
    assert digestao_andamento.situacao()["execucoes"] == antes


def test_transcricao_de_que_a_digestao_desistiu_abre_alerta(vault, relogio):
    """Depois de LIMITE_FALHAS falhas seguidas a transcricao sai da fila, e so o resultado da ferramenta dizia."""
    _bruta(vault, "transcript-aaaa1111.md")
    _bruta(vault, "transcript-bbbb2222.md", falas=("outra conversa", "Feito."))

    def so_a_segunda(system, prompt):
        if "organize a pasta" in prompt:
            raise RuntimeError("o modelo devolveu lixo")
        return modelo()(system, prompt)

    for _ in range(digestao_vault.LIMITE_FALHAS):
        digestao_vault.digerir(vault, perguntar=so_a_segunda)
    assert digestao_vault.travadas(vault.cfg) == ["transcript-aaaa1111.md"]
    d = vigia.regra_digestao_parada(_ctx(vault))
    assert _sujeitos(d) == ["desistencias"]
    assert "1 transcricoes sairam da fila" in d[0].mensagem and "transcript-aaaa1111.md" in d[0].mensagem
    assert d[0].detalhe == {"transcricoes": ["transcript-aaaa1111.md"]}
    # apagada do vault, ela nao volta por mudanca nenhuma: o alerta fecha
    (vault.cfg.vault / "Sessions" / "transcript-aaaa1111.md").unlink()
    assert vigia.regra_digestao_parada(_ctx(vault)) == []


def test_digestao_desligada_nao_vigia(vault, relogio):
    _bruta(vault, "transcript-aaaa1111.md")
    for _ in range(3):
        digestao_vault.digerir(vault, perguntar=_sem_vaga)
    vault.cfg.digestao_enabled = False
    assert vigia.regra_digestao_parada(_ctx(vault)) == []


def test_estado_ocupado_nao_derruba_a_digestao_nem_perde_o_resultado(vault, relogio, monkeypatch):
    """Com a trava curta do estado presa por outro, a digestao segue e devolve o que fez."""
    _bruta(vault, "transcript-aaaa1111.md")
    monkeypatch.setattr(digestao_andamento, "_ESPERA_DO_ESTADO_S", 0.05)
    with arquivo_travado(digestao_andamento._arquivo(), 5):
        r = digestao_vault.digerir(vault, perguntar=modelo())
    assert len(r["feitos"]) == 1 and len(_resumos(vault)) == 1


# ── fila_do_modelo_parada ───────────────────────────────────────────────────

@pytest.fixture
def motor_local(monkeypatch):
    E._reset_queue_for_tests()

    class _Resposta:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    async def post(self, url, **kw):
        return _Resposta()

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(E.DelegationEngine, "ensure_running", lambda self, force=False: asyncio.sleep(0, result=True))
    yield E.DelegationEngine(Config(vault_path="/tmp", llama_binary="x", llama_model="y", engine_mode="local",
                                    llama_queue_concurrency=1, llama_queue_wait_sec=1))
    E._reset_queue_for_tests()


def test_fila_que_anda_nao_abre_alerta(motor_local):
    assert asyncio.run(motor_local.invoke("p", task="digestao")) == "ok"
    assert E.fila_parada() == {"vezes": 0}
    assert vigia.regra_fila_do_modelo_parada(None) == []


def test_espera_estourada_abre_alerta_por_uma_hora(motor_local):
    vaga = E._gate(1)
    assert vaga.acquire(blocking=False)                                 # um pedido que nunca devolve a vaga
    try:
        for _ in range(2):
            with pytest.raises(FilaParada):
                asyncio.run(motor_local.invoke("p", task="fatos"))
    finally:
        vaga.release()
    f = E.fila_parada()
    assert f["vezes"] == 2 and f["tarefa"] == "fatos" and f["prazo_s"] == 1.0
    assert (f["rodando"], f["esperando"]) == (0, 0)                      # a vaga foi pega por fora do motor
    d = vigia.regra_fila_do_modelo_parada(None, agora=f["ultima"] + 60)
    assert _sujeitos(d) == ["fila"]
    assert "um pedido de fatos esperou 1 s" in d[0].mensagem and "2 vezes desde que o daemon subiu" in d[0].mensagem
    assert d[0].detalhe["vezes"] == 2
    assert vigia.regra_fila_do_modelo_parada(None, agora=f["ultima"] + vigia.FILA_PARADA_VISIVEL_S - 1) != []
    assert vigia.regra_fila_do_modelo_parada(None, agora=f["ultima"] + vigia.FILA_PARADA_VISIVEL_S) == []


# ── ate onde o agente ve ────────────────────────────────────────────────────

def test_as_duas_regras_estao_nas_regras_padrao_e_chegam_ao_attention(vault, relogio, tmp_path, monkeypatch):
    regras = {r.nome: r for r in vigia.regras_padrao()}
    assert regras["digestao_parada"].avaliar is vigia.regra_digestao_parada
    assert regras["fila_do_modelo_parada"].avaliar is vigia.regra_fila_do_modelo_parada
    assert regras["digestao_parada"].para_s == 0 and regras["fila_do_modelo_parada"].para_s == 0

    _bruta(vault, "transcript-aaaa1111.md")
    for _ in range(3):
        digestao_vault.digerir(vault, perguntar=_sem_vaga)
    motor = MotorDeAlertas(tmp_path / "alertas.json", [regras["digestao_parada"]])
    r = motor.avaliar(_ctx(vault))
    assert [(e["tipo"], e["regra"], e["sujeito"]) for e in r["eventos"]] == [("aberto", "digestao_parada", "fila_sem_andar")]
    itens = atencao._alertas(motor.abertos())
    assert len(itens) == 1 and itens[0]["tipo"] == "alert"
    assert itens[0]["texto"].startswith("[aviso] digestao_parada: 3 execucoes seguidas")
    assert itens[0]["dica"] == "alerts()"
