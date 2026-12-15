"""Na CPU do Mac o reordenador faz uma pausa e volta, e duas buscas simultaneas nao disputam a CPU.

Relatorio de um Mac de 15/12/2026: depois de duas buscas lentas (6,9 s em 12/12; 9,0 e 9,1 s em 14/12, com o
limite em 5 s) o reordenador ficava desligado ate o daemon reiniciar, e so funcionava nas horas seguintes a cada
reinicio. As duas de 14/12 sairam no mesmo minuto, o que sugere buscas simultaneas, mas isso nao foi confirmado no
Mac. Num Ryzen 7 7700X, duas juntas levam 5,7 a 5,9 s cada, contra 3,0 s de uma sozinha: bastam para desligar.
"""

import threading

import pytest

from delegation_core import busca_hibrida
from delegation_core.busca_hibrida import reordenador as REORDENADOR_REAL
from tests.test_busca_hibrida import _buscar_com, _DubleNaCpu, _RelogioFalso, cfg  # noqa: F401


@pytest.fixture
def relogio(monkeypatch):
    r = _RelogioFalso()
    monkeypatch.setattr(busca_hibrida, "time", r)
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    return r


def _lento():
    return _DubleNaCpu(espera=9.0, profundidade_max=10)


def _rapido():
    return _DubleNaCpu(espera=1.0, profundidade_max=10)


def _pausar(cfg, monkeypatch):  # noqa: F811
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _lento())
    assert busca_hibrida._estado["reordenador_desligado"]


# ── a pausa acaba sozinha ────────────────────────────────────────────────────

def test_depois_da_pausa_o_reordenador_volta_sem_reiniciar(cfg, monkeypatch, relogio):  # noqa: F811
    cfg.busca_reordenador_dispositivo = "mps"
    _pausar(cfg, monkeypatch)
    relogio.avancar(busca_hibrida.PAUSA_S - 1)
    assert REORDENADOR_REAL(cfg) is None
    assert "15 min" in busca_hibrida._estado["motivo_sem_reordenador"]
    relogio.avancar(2)
    r = REORDENADOR_REAL(cfg)
    assert r is not None and r.dispositivo == "cpu" and r.profundidade_max == busca_hibrida.PROFUNDIDADE_CPU
    assert busca_hibrida._estado["motivo_sem_reordenador"] == ""


def test_maquina_sempre_lenta_tenta_cada_vez_menos(cfg, monkeypatch, relogio):  # noqa: F811
    """Sem isto, uma maquina que nunca cumpre o prazo pagaria buscas lentas a cada 15 minutos, o dia todo."""
    cfg.busca_reordenador_dispositivo = "mps"
    pausas = []
    for _ in range(7):
        _pausar(cfg, monkeypatch)
        pausas.append(busca_hibrida._estado["reordenador_volta_em"] - relogio.agora)
        relogio.avancar(pausas[-1] + 1)
        assert REORDENADOR_REAL(cfg) is not None
    assert pausas == [900, 1800, 3600, 7200, 14400, 14400, 14400]


def test_uma_busca_no_prazo_devolve_a_pausa_curta(cfg, monkeypatch, relogio):  # noqa: F811
    cfg.busca_reordenador_dispositivo = "mps"
    for _ in range(2):
        _pausar(cfg, monkeypatch)
        relogio.avancar(busca_hibrida.PAUSA_MAX_S + 1)
        REORDENADOR_REAL(cfg)
    _buscar_com(cfg, monkeypatch, _rapido())
    _pausar(cfg, monkeypatch)
    assert busca_hibrida._estado["reordenador_volta_em"] - relogio.agora == busca_hibrida.PAUSA_S


@pytest.mark.parametrize("outra", [{"carregado": False, "profundidade_max": 10}, {"profundidade_max": None}])
def test_busca_que_nao_prova_nada_nao_devolve_a_pausa_curta(cfg, monkeypatch, relogio, outra):  # noqa: F811
    """A primeira busca depois da pausa carrega o modelo de novo, e nunca conta como lenta. Se ela valesse como
    busca no prazo, a pausa nunca dobraria. O mesmo vale para uma busca fora do perfil reduzido."""
    cfg.busca_reordenador_dispositivo = "mps"
    _pausar(cfg, monkeypatch)
    relogio.avancar(busca_hibrida.PAUSA_S + 1)
    REORDENADOR_REAL(cfg)
    _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=9.0, **outra))
    _pausar(cfg, monkeypatch)
    assert busca_hibrida._estado["reordenador_volta_em"] - relogio.agora == 2 * busca_hibrida.PAUSA_S


def test_busca_que_ja_corria_quando_a_pausa_comecou_nao_a_estica(cfg, monkeypatch, relogio):  # noqa: F811
    _pausar(cfg, monkeypatch)
    volta = busca_hibrida._estado["reordenador_volta_em"]
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _lento())
    assert busca_hibrida._estado["reordenador_volta_em"] == volta


def test_a_situacao_para_de_dizer_que_esta_em_pausa_quando_ela_acaba(cfg, monkeypatch, relogio):  # noqa: F811
    """O doctor le isto do daemon, e entre a pausa acabar e a proxima busca ninguem chama reordenador()."""
    _pausar(cfg, monkeypatch)
    assert "duas buscas seguidas" in busca_hibrida.situacao(cfg)["motivo_sem_reordenador"]
    relogio.avancar(busca_hibrida.PAUSA_S + 1)
    assert busca_hibrida.situacao(cfg)["motivo_sem_reordenador"] == ""


# ── buscas simultaneas ───────────────────────────────────────────────────────

class _Encontro(_DubleNaCpu):
    """Duble que percebe se duas pontuacoes estao acontecendo ao mesmo tempo."""

    def __init__(self, dispositivo, espera_s):
        super().__init__(profundidade_max=10)
        self.dispositivo = dispositivo
        self.barreira = threading.Barrier(2, timeout=espera_s)
        self.juntas = 0

    def pontuar(self, consulta, textos):
        try:
            self.barreira.wait()  # so passa se a outra thread estiver aqui dentro tambem
            self.juntas += 1
        except threading.BrokenBarrierError:
            pass
        return super().pontuar(consulta, textos)


def _duas_ao_mesmo_tempo(cfg, monkeypatch, duble):  # noqa: F811
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: duble)
    ts = [threading.Thread(target=_buscar_com, args=(cfg, monkeypatch, duble)) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in ts)
    return duble.juntas


def test_na_cpu_uma_pontuacao_por_vez(cfg, monkeypatch, relogio):  # noqa: F811
    busca_hibrida._indice(cfg)
    assert _duas_ao_mesmo_tempo(cfg, monkeypatch, _Encontro("cpu", espera_s=1)) == 0


def test_na_gpu_as_buscas_continuam_juntas(cfg, monkeypatch, relogio):  # noqa: F811
    """Controle do teste de cima: o duble enxerga o encontro quando ele acontece. O prazo largo so se gasta se
    as duas nunca se encontrarem, para a carga do CI nao derrubar o teste."""
    busca_hibrida._indice(cfg)
    assert _duas_ao_mesmo_tempo(cfg, monkeypatch, _Encontro("cuda", espera_s=60)) == 2


def test_esperar_a_vez_nao_conta_como_busca_lenta(cfg, monkeypatch, relogio):  # noqa: F811
    class _TravaOcupada:
        def __enter__(self):
            relogio.avancar(60)

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(busca_hibrida, "_vez_na_cpu", _TravaOcupada())
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _rapido())
    assert not busca_hibrida._estado.get("reordenador_desligado")
