"""A fila de resumos anda de hora em hora dentro do daemon, com lote pequeno e prazo."""
from __future__ import annotations

from types import SimpleNamespace

from delegation_core import digestao_vault
from delegation_core.vigia import TAREFAS_PADRAO


def _tarefa(nome):
    return next(t for t in TAREFAS_PADRAO if t["nome"] == nome)


def test_tarefa_continua_horaria_com_lote_pequeno_e_prazo():
    t = _tarefa("digestao-continua")
    minuto, _hora, dia, mes, semana = t["cron"].split()
    assert minuto.isdigit() and (dia, mes, semana) == ("*", "*", "*")
    assert t["acao"] == "digestao"
    assert 1 <= t["argumentos"]["maximo"] <= 10
    assert t["argumentos"]["prazo_s"] > 0


def test_continua_so_fora_do_expediente():
    """28/12/2026: a rodada de hora em hora ocupava o modelo local (cerca de 10 GB) em horario de trabalho."""
    from datetime import datetime

    from delegation_core.agenda.cron import Cron
    cron = Cron.ler(_tarefa("digestao-continua")["cron"])
    horas = {h for h in range(24) if cron.casa(datetime(2026, 12, 28, h, 27))}
    assert horas == set(range(0, 8)) | set(range(19, 24))
    assert not cron.casa(datetime(2026, 12, 28, 19, 26))   # so no minuto 27


def test_maquina_que_dormiu_a_noite_nao_roda_a_continua_ao_acordar_no_expediente(tmp_path):
    """Conferir so as horas do cron nao bastava: a regra do atraso rodava a rodada perdida as 09:00.

    Com a lista padrao e a agenda de verdade: daemon no ar ate as 23:40, a maquina dorme e acorda as
    09:00 do dia seguinte. As rotinas noturnas rodam uma vez ao acordar (e o que mantem o indice em
    dia num notebook); a digestao continua espera as 19:27.
    """
    from datetime import datetime, timedelta

    from delegation_core import vigia as V
    vault = tmp_path / "vault"
    vault.mkdir()
    v = V.Vigia(SimpleNamespace(vault=vault, agenda_tarefas=None), vault=None, tracker=None,
                config_dir=tmp_path / "cfg")
    rodou = []
    acoes = {t["acao"] for t in TAREFAS_PADRAO}
    v.acoes = lambda: {a: (lambda args, a=a: rodou.append(a) or {"ok": True}) for a in acoes}
    v.ciclo(agora=datetime(2026, 12, 28, 23, 40))
    nomes = v.ciclo(agora=datetime(2026, 12, 29, 9, 0, 10))
    assert "digestao-continua" not in nomes
    assert {"reindex-noturno", "digestao-noturna", "alertas"} <= set(nomes)
    t = datetime(2026, 12, 29, 9, 0, 40)
    while t < datetime(2026, 12, 29, 19, 27):
        assert "digestao-continua" not in v.ciclo(agora=t), t
        t += timedelta(minutes=7)
    assert "digestao-continua" in v.ciclo(agora=datetime(2026, 12, 29, 19, 27, 5))


def test_noturna_nao_mudou():
    t = _tarefa("digestao-noturna")
    assert t["cron"] == "37 2 * * *"
    assert t["argumentos"] == {"maximo": 5}


def _preparar(monkeypatch, tmp_path, n):
    fila = []
    for i in range(n):
        p = tmp_path / f"2026-12-0{i + 1}-sessao.md"
        p.write_text("texto", encoding="utf-8")
        fila.append(p)
    monkeypatch.setattr(digestao_vault, "pendentes", lambda cfg: list(fila))
    monkeypatch.setattr(digestao_vault, "_vazias_conhecidas", lambda cfg: {})
    monkeypatch.setattr(digestao_vault, "_falhas_conhecidas", lambda cfg: {})
    monkeypatch.setattr(digestao_vault, "_lembrar_falhas", lambda cfg, falhas: None)
    monkeypatch.setattr(digestao_vault, "_gravar", lambda vault, titulo, corpo, data: {"path": titulo})
    chamadas = []

    def resumir(texto, pergunta, *a, **k):
        chamadas.append(texto)
        return {"vazio": False, "resumo": "r", "partes": 1, "sem_lastro": []}

    import delegation_core.digestao as pacote
    monkeypatch.setattr(pacote, "resumir", resumir)
    return SimpleNamespace(cfg=SimpleNamespace(digestao_enabled=True)), chamadas


def test_prazo_esgotado_para_o_laco(monkeypatch, tmp_path):
    vault, chamadas = _preparar(monkeypatch, tmp_path, 5)
    relogio = iter([0.0, 10.0, 20.0, 31.0, 40.0, 50.0, 60.0])
    # So o relogio do digestao_vault: trocar o `time.monotonic` de todo mundo fazia cada trava de arquivo
    # pega no caminho gastar um valor da lista.
    monkeypatch.setattr(digestao_vault, "time", SimpleNamespace(monotonic=lambda: next(relogio)))
    r = digestao_vault.digerir(vault, maximo=6, perguntar=lambda s, p: "", prazo_s=30)
    # inicio em 0 (fim 30); as checagens em 10 e 20 passam, a de 31 para
    assert len(chamadas) == 2
    assert len(r["feitos"]) == 2
    assert r["restam"] == 3


def test_sem_prazo_segue_ate_o_maximo(monkeypatch, tmp_path):
    vault, chamadas = _preparar(monkeypatch, tmp_path, 5)
    r = digestao_vault.digerir(vault, maximo=3, perguntar=lambda s, p: "")
    assert len(chamadas) == 3 and len(r["feitos"]) == 3
