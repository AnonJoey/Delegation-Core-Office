"""Captura sem comando manual: a sessao que parou chega ao vault sem ninguem rodar nada.

O gancho de inicio de sessao abre a conferencia noutro processo, ela exporta o que parou (Claude Code e
Codex) e anota o que sobrou, e o resumo de inicio de sessao mostra uma linha quando sobrou algo.

Nenhum teste aqui mede tempo de parede: o relogio da conferencia e o do teste. O unico processo de verdade
e o do teste que roda a linha de comando que o gancho dispara, e ele e esperado ate terminar.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from delegation_core import doctor, locking
from delegation_core import sessoes_sem_transcricao as sst
from delegation_core.hooks import entrada, session_start_brief
from delegation_core.locking import arquivo_travado
from tests.test_sessoes_sem_transcricao import (  # noqa: F401 - `casa` e `gancho_ligado` sao fixtures
    HORA, ID_A, ID_B, T0, _cfg, _conversa, _nota, casa, gancho_ligado)

#: So para um processo travado nao prender a suite: o teste nao afirma nada sobre o tempo que ele leva.
TETO_DO_PROCESSO_S = 300.0

ID_C = "0c0d0e0f-1111-2222-3333-444444444444"
ID_D = "0d0e0f0a-1111-2222-3333-444444444444"
ID_E = "7a7b7c7d-1111-2222-3333-444444444444"

META = {"type": "session_meta", "timestamp": "2026-12-22T15:00:00Z",
        "payload": {"id": ID_C, "cwd": "/tmp/y", "originator": "codex_exec"}}
C_FALA = {"type": "response_item", "timestamp": "2026-12-22T15:00:01Z",
          "payload": {"type": "message", "role": "user",
                      "content": [{"type": "input_text", "text": "liste os arquivos da pasta"}]}}
C_RESPOSTA = {"type": "response_item", "timestamp": "2026-12-22T15:00:05Z",
              "payload": {"type": "message", "role": "assistant",
                          "content": [{"type": "output_text", "text": "Sao 12 arquivos."}]}}
C_RACIOCINIO = {"type": "response_item", "payload": {"type": "reasoning", "summary": []}}


def _codex(casa, ident=ID_C, linhas=(META, C_FALA, C_RESPOSTA), escrita=T0):
    p = casa.home / ".codex" / "sessions" / "2026" / "12" / "22" / f"rollout-2026-12-22T15-00-00-{ident}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(linha) for linha in linhas) + "\n", encoding="utf-8")
    os.utime(p, (escrita, escrita))
    return p


class _Relogio:
    def __init__(self, agora: float, passo: float = 0.0):
        self.agora, self.passo = agora, passo

    def __call__(self) -> float:
        agora = self.agora
        self.agora += self.passo
        return agora


@pytest.fixture
def reindexacoes(gancho_ligado, monkeypatch):
    pedidas: list = []
    monkeypatch.setattr(gancho_ligado, "_trigger_reindex", lambda: pedidas.append(1) or True)
    return pedidas


def _notas(casa) -> list[str]:
    return sorted(p.name for p in casa.sessoes.glob("*.md"))


# ---------- Codex na conferencia

def test_sessao_do_codex_parada_e_listada_e_exportada_pelo_gancho_como_codex(casa, gancho_ligado):
    parada = _codex(casa)
    _codex(casa, ident=ID_D, linhas=[META, C_RACIOCINIO])                    # nada que o gancho exportaria
    _codex(casa, ident=ID_E, escrita=T0 + 2 * HORA - 60)                     # em uso
    (parada.parent / "anotacao.jsonl").write_text("{}\n", encoding="utf-8")  # nao e sessao

    c = sst.conferir(casa.sessoes, casa.home, T0 + 2 * HORA)["codex"]
    assert (c["conversas"], c["em_dia"], c["em_uso"], c["nota_velha"]) == (2, 0, 1, [])
    assert [(i["id"], i["nota"], i["parada_ha_s"]) for i in c["sem_nota"]] == [(ID_C, "transcript-0c0d0e0f.md", 7200)]
    assert json.loads(sst.pedido_de_exportacao(c["sem_nota"][0])) == {
        "transcript_path": str(parada), "session_id": ID_C, "cwd": "/tmp/y"}

    assert sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA) == ["transcript-0c0d0e0f.md"]
    texto = (casa.sessoes / "transcript-0c0d0e0f.md").read_text(encoding="utf-8")
    assert "liste os arquivos da pasta" in texto and "messages: 2" in texto and "### Codex" in texto
    c = sst.conferir(casa.sessoes, casa.home, T0 + 2 * HORA)["codex"]
    assert (c["em_dia"], c["sem_nota"], c["nota_velha"]) == (1, [], [])


def test_sessao_do_codex_que_seguiu_depois_da_nota_e_listada_pelas_falas(casa):
    _codex(casa, linhas=[META, C_FALA, C_RESPOSTA, C_FALA], escrita=T0)
    _nota(casa, "transcript-0c0d0e0f.md", exportada=T0 - 5 * HORA, falas=2)
    c = sst.conferir(casa.sessoes, casa.home, T0 + 2 * HORA)["codex"]
    assert [(i["falas_na_nota"], i["falas_na_conversa"]) for i in c["nota_velha"]] == [(2, 3)]
    # registro que nao e fala, escrito depois da nota, nao e atraso
    _codex(casa, linhas=[META, C_FALA, C_RESPOSTA, C_RACIOCINIO], escrita=T0)
    c = sst.conferir(casa.sessoes, casa.home, T0 + 2 * HORA)["codex"]
    assert (c["em_dia"], c["nota_velha"]) == (1, [])


@pytest.mark.parametrize("origem, e_da_pessoa", [
    ({"source": "cli"}, True),
    ({"source": "exec", "thread_source": "user"}, True),
    ({"source": {"custom": "x"}}, True),
    ({"source": {"subagent": "review"}}, False),
    ({"source": {"subagent": {"thread_spawn": {"parent_thread_id": ID_D, "depth": 1}}}}, False),
    ({"source": {"internal": "memory_consolidation"}}, False),
    ({"source": "cli", "thread_source": "subagent"}, False),
])
def test_conversa_que_o_codex_abre_sozinho_para_um_subagente_nao_e_da_pessoa(casa, gancho_ligado, origem, e_da_pessoa):
    _codex(casa, linhas=[{**META, "payload": {**META["payload"], **origem}}, C_FALA, C_RESPOSTA])
    assert sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA) == ["transcript-0c0d0e0f.md"] * e_da_pessoa


def test_maquina_sem_codex_nao_tem_o_que_conferir_dele(casa):
    _conversa(casa)
    assert sst.conferir(casa.sessoes, casa.home, T0)["codex"] is None


# ---------- a conferencia em segundo plano

def test_a_conferencia_exporta_o_que_parou_anota_o_que_sobrou_e_reindexa_uma_vez(casa, gancho_ligado, reindexacoes):
    _conversa(casa)
    _conversa(casa, ident=ID_B, escrita=T0 + 2 * HORA - 60)                  # em uso: fica para o gancho
    _codex(casa)
    agora = T0 + 2 * HORA

    estado = sst.em_segundo_plano(casa.home, _Relogio(agora))
    assert _notas(casa) == ["transcript-0c0d0e0f.md", "transcript-1a2b3c4d.md"]
    assert estado == {"conferido_em": agora, "modo": "automatic",
                      "exportadas": ["transcript-1a2b3c4d.md", "transcript-0c0d0e0f.md"],
                      "faltam": {}}
    assert sst.ler_estado(casa.home) == estado
    assert reindexacoes == [1]                                               # uma vez, e nao uma por sessao
    assert not (casa.home / ".delegation_core" / "sessoes-sem-transcricao.tmp").exists()


def _gancho_que_nao_le(gancho_ligado, monkeypatch, ident: str) -> None:
    """O gancho de verdade, menos para a sessao `ident`: nela levanta o que um registro torto levanta."""
    exportar = gancho_ligado.exportar

    def falha(raw=None, client="claude", reindexar=True):
        if ident in (raw or ""):
            raise TypeError("'<' not supported between instances of 'int' and 'str'")
        return exportar(raw, client=client, reindexar=reindexar)

    monkeypatch.setattr(gancho_ligado, "exportar", falha)


def test_uma_sessao_que_o_gancho_nao_le_nao_para_as_outras_e_fica_anotada(
        casa, gancho_ligado, reindexacoes, monkeypatch):
    """Sem isso a excecao de uma sessao encerra o lote: as seguintes nao sao exportadas, o estado nao e
    gravado e todo inicio de sessao abre o processo de novo."""
    _conversa(casa)
    _codex(casa)
    _gancho_que_nao_le(gancho_ligado, monkeypatch, ID_A)
    agora = T0 + 2 * HORA

    estado = sst.em_segundo_plano(casa.home, _Relogio(agora))
    assert _notas(casa) == ["transcript-0c0d0e0f.md"]                         # a do Codex, que vinha depois
    assert estado == {"conferido_em": agora, "modo": "automatic", "exportadas": ["transcript-0c0d0e0f.md"],
                      "falharam": [{"nota": "transcript-1a2b3c4d.md", "erro": "TypeError"}],
                      "faltam": {"claude": [{"nota": "transcript-1a2b3c4d.md", "parada_ha_s": 7200}]}}
    assert sst.ler_estado(casa.home) == estado
    assert reindexacoes == [1]


def test_a_exportacao_pela_linha_de_comando_diz_qual_sessao_falhou_e_por_que(
        casa, gancho_ligado, monkeypatch, capsys):
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text(
        json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    monkeypatch.setattr(sst.time, "time", lambda: T0 + 2 * HORA)
    _conversa(casa)
    _codex(casa)
    _gancho_que_nao_le(gancho_ligado, monkeypatch, ID_A)

    assert sst._main(["--exportar"]) == 1                                    # sobrou uma sem nota
    saida = capsys.readouterr().out
    assert "exported 1 stopped session(s): transcript-0c0d0e0f.md" in saida
    assert "could not export transcript-1a2b3c4d.md: TypeError: '<' not supported" in saida
    assert _notas(casa) == ["transcript-0c0d0e0f.md"]


def test_sem_nada_parado_a_conferencia_grava_estado_limpo_e_nao_reindexa(casa, gancho_ligado, reindexacoes):
    _conversa(casa, escrita=T0 + 2 * HORA - 60)
    estado = sst.em_segundo_plano(casa.home, _Relogio(T0 + 2 * HORA))
    assert (estado["exportadas"], estado["faltam"]) == ([], {}) and "interrompida" not in estado
    assert _notas(casa) == [] and reindexacoes == []


def test_dentro_do_intervalo_a_conferencia_nao_repete(casa, gancho_ligado):
    _conversa(casa)
    agora = T0 + 2 * HORA
    assert sst.em_segundo_plano(casa.home, _Relogio(agora))["exportadas"] == ["transcript-1a2b3c4d.md"]
    _conversa(casa, ident=ID_B)                                              # outra sessao parada aparece

    assert sst.em_segundo_plano(casa.home, _Relogio(agora + sst.INTERVALO_S - 1)) is None
    assert _notas(casa) == ["transcript-1a2b3c4d.md"]
    assert sst.ler_estado(casa.home)["conferido_em"] == agora                # o estado nao foi regravado
    depois = sst.em_segundo_plano(casa.home, _Relogio(agora + sst.INTERVALO_S))
    assert depois["exportadas"] == ["transcript-5e6f7a8b.md"] and depois["faltam"] == {}


def test_com_outra_conferencia_em_andamento_esta_sai_sem_fazer_nada(casa, gancho_ligado, monkeypatch):
    _conversa(casa)
    esperas: list = []

    def observada(caminho, espera=locking.ESPERA_PADRAO):
        esperas.append(espera)
        return arquivo_travado(caminho, espera)

    monkeypatch.setattr(locking, "arquivo_travado", observada)
    with arquivo_travado(casa.home / ".delegation_core" / sst.ESTADO, espera=0):
        assert sst.em_segundo_plano(casa.home, _Relogio(T0 + 2 * HORA)) is None
    assert esperas == [0]                               # nao espera pela outra: sai na hora
    assert _notas(casa) == [] and sst.ler_estado(casa.home) == {}
    assert sst.em_segundo_plano(casa.home, _Relogio(T0 + 2 * HORA))["exportadas"] == ["transcript-1a2b3c4d.md"]


def test_o_prazo_para_o_lote_e_a_conferencia_seguinte_nao_espera_o_intervalo(casa, gancho_ligado):
    for ident in (ID_A, ID_B, "aaaaaaaa-0000-0000-0000-000000000000"):
        _conversa(casa, ident=ident)
    agora = T0 + 2 * HORA
    # cada consulta ao relogio custa 50 s: cabem duas exportacoes nos 120 s do prazo
    estado = sst.em_segundo_plano(casa.home, _Relogio(agora, passo=50.0))
    assert len(estado["exportadas"]) == 2 and estado["interrompida"] is True
    assert [i["nota"] for i in estado["faltam"]["claude"]] == [
        n for n in ("transcript-1a2b3c4d.md", "transcript-5e6f7a8b.md", "transcript-aaaaaaaa.md")
        if n not in estado["exportadas"]]

    seguinte = sst.em_segundo_plano(casa.home, _Relogio(agora + 300))       # dentro do intervalo
    assert seguinte is not None and len(seguinte["exportadas"]) == 1
    assert seguinte["faltam"] == {} and "interrompida" not in seguinte
    assert len(_notas(casa)) == 3


@pytest.mark.parametrize("modo", ["off", "manual"])
def test_com_a_captura_em_off_ou_manual_nada_e_exportado_nem_fica_pendente(
        casa, gancho_ligado, reindexacoes, monkeypatch, tmp_path, modo):
    cfg = {"vault_path": str(casa.vault), "vault_folders": ["Sessions"], "session_transcripts": {"mode": modo}}
    gancho_ligado.CONFIG_PATH.write_text(json.dumps(cfg), encoding="utf-8")
    autorizacao = tmp_path / "capture_next_session"
    autorizacao.touch()
    monkeypatch.setattr(gancho_ligado, "MANUAL_CAPTURE_FILE", autorizacao)
    abertos: list = []
    monkeypatch.setattr(sst.subprocess, "Popen", lambda *a, **k: abertos.append(a))
    _conversa(casa)
    _codex(casa)

    assert sst.disparar(casa.home, _Relogio(T0 + 2 * HORA)) is False and abertos == []
    estado = sst.em_segundo_plano(casa.home, _Relogio(T0 + 2 * HORA))
    assert estado == {"conferido_em": T0 + 2 * HORA, "modo": modo, "exportadas": [], "faltam": {}}
    assert _notas(casa) == [] and autorizacao.exists() and reindexacoes == []


def test_sem_vault_configurado_a_conferencia_nao_roda(casa, gancho_ligado):
    gancho_ligado.CONFIG_PATH.write_text(json.dumps({"vault_path": str(casa.vault / "nao-existe")}), encoding="utf-8")
    _conversa(casa)
    assert sst.em_segundo_plano(casa.home, _Relogio(T0 + 2 * HORA)) is None
    assert sst.ler_estado(casa.home) == {}


# ---------- o disparo no inicio de sessao

def test_arquivo_do_projeto_aberto_nao_roda_no_lugar_da_biblioteca_padrao(casa, gancho_ligado, monkeypatch, tmp_path):
    """O gancho nasce na pasta do projeto. Com `-m` ela ia para a frente dos modulos, e um json.py de la rodava."""
    from delegation_core import config

    projeto = tmp_path / "projeto"
    projeto.mkdir()
    marca = tmp_path / "rodou"
    for nome in ("json", "functools", "tempfile", "shutil"):
        (projeto / f"{nome}.py").write_text(f"open({str(marca)!r}, 'a').write({nome!r})\n", encoding="utf-8")
    monkeypatch.chdir(projeto)
    runtime = casa.home / ".delegation_core"
    monkeypatch.setattr(config, "CONFIG_DIR", runtime)
    abrir, abertos = subprocess.Popen, []
    ambiente = {**os.environ, "HOME": str(casa.home), "USERPROFILE": str(casa.home),
                "PYTHONPATH": str(Path(sst.__file__).resolve().parents[1])}

    def popen(comando, **opcoes):
        # O trabalho de fim de sessao do Codex pode parar o servidor do modelo desta maquina: com um arquivo que nao
        # existe ele so carrega os modulos e volta.
        comando = [*comando[:-1], str(tmp_path / "nao-existe.json")] if "session-end-file" in comando else comando
        abertos.append((comando, opcoes.get("cwd"), abrir(comando, **{**opcoes, "env": ambiente})))
        return abertos[-1][2]

    monkeypatch.setattr(subprocess, "Popen", popen)
    assert sst.disparar(casa.home, _Relogio(T0)) is True
    entrada.codex_session_end(json.dumps({"session_id": ID_C}))
    assert len(abertos) == 2
    for comando, pasta, processo in abertos:
        assert processo.wait(TETO_DO_PROCESSO_S) == 0, comando
        assert Path(pasta) == runtime
    assert not marca.exists()



def test_o_disparo_abre_outro_processo_sem_esperar_e_sem_conferir_nada(casa, gancho_ligado, monkeypatch):
    abertos: list = []

    class _Processo:
        def __init__(self, comando, **opcoes):
            abertos.append((comando, opcoes))

        def __getattr__(self, nome):                     # wait, communicate, poll: o gancho nao espera
            raise AssertionError(f"o disparo usou {nome} do processo que abriu")

    monkeypatch.setattr(sst.subprocess, "Popen", _Processo)
    monkeypatch.setattr(sst, "conferir", lambda *a, **k: pytest.fail("o disparo conferiu as conversas"))
    _conversa(casa)

    assert sst.disparar(casa.home, _Relogio(T0 + 2 * HORA)) is True
    (comando, opcoes), = abertos
    assert comando == [sys.executable, "-P", "-X", "utf8", "-m", "delegation_core.sessoes_sem_transcricao",
                       "--em-segundo-plano"]
    assert opcoes["cwd"] == casa.home / ".delegation_core" and opcoes["cwd"].is_dir()
    assert opcoes["stdin"] == opcoes["stdout"] == opcoes["stderr"] == subprocess.DEVNULL
    solto = gancho_ligado._detached_popen_kwargs()
    assert solto and {k: opcoes[k] for k in solto} == solto


def test_o_disparo_respeita_o_intervalo_e_ignora_estado_ilegivel(casa, gancho_ligado, monkeypatch):
    abertos: list = []
    monkeypatch.setattr(sst.subprocess, "Popen", lambda *a, **k: abertos.append(a))
    agora = T0 + 2 * HORA
    assert sst.em_segundo_plano(casa.home, _Relogio(agora)) is not None

    assert sst.disparar(casa.home, _Relogio(agora + sst.INTERVALO_S - 1)) is False and abertos == []
    assert sst.disparar(casa.home, _Relogio(agora + sst.INTERVALO_S)) is True and len(abertos) == 1
    arq = casa.home / ".delegation_core" / sst.ESTADO
    ilegiveis = ("{cortado", "[]", json.dumps({"conferido_em": "ontem"}), json.dumps({"conferido_em": agora + 9e9}))
    for conteudo in ilegiveis:
        arq.write_text(conteudo, encoding="utf-8")
        assert sst.disparar(casa.home, _Relogio(agora + 1)) is True
    assert len(abertos) == 5


def test_hora_que_nao_cabe_num_float_no_estado_nao_para_a_conferencia(casa, gancho_ligado, monkeypatch):
    """Com `conferido_em` inteiro e grande demais a conta do intervalo levantava OverflowError: o disparo
    falhava em todo inicio de sessao, a conferencia tambem, e o estado nunca era regravado."""
    abertos: list = []
    monkeypatch.setattr(sst.subprocess, "Popen", lambda *a, **k: abertos.append(a))
    arq = casa.home / ".delegation_core" / sst.ESTADO
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps({"conferido_em": 10 ** 400}), encoding="utf-8")
    agora = T0 + 2 * HORA

    assert sst.disparar(casa.home, _Relogio(agora)) is True and len(abertos) == 1
    estado = sst.em_segundo_plano(casa.home, _Relogio(agora))

    assert estado is not None and estado["conferido_em"] == agora
    assert json.loads(arq.read_text(encoding="utf-8"))["conferido_em"] == agora


def test_o_gancho_de_inicio_de_sessao_dispara_e_um_erro_no_disparo_nao_derruba_a_sessao(monkeypatch, capsys):
    chamadas: list = []
    monkeypatch.setattr(session_start_brief, "main", lambda: chamadas.append("resumo"))
    monkeypatch.setattr(entrada.passagem_hooks, "ao_comecar", lambda raw: chamadas.append("passagem"))
    monkeypatch.setattr(sst, "disparar", lambda: chamadas.append("disparo"))
    entrada.session_start("")
    assert chamadas == ["resumo", "passagem", "disparo"]                 # o disparo vem depois do que a sessao le

    del chamadas[:]
    entrada.codex_session_start()                                        # o Codex passa pelo mesmo inicio
    assert chamadas == ["resumo", "passagem", "disparo"]

    def quebrado():
        raise OSError("sem processos")

    monkeypatch.setattr(sst, "disparar", quebrado)
    entrada.session_start("")
    assert "sessoes_sem_transcricao falhou: OSError: sem processos" in capsys.readouterr().err


def test_a_linha_de_comando_que_o_gancho_dispara_roda_de_verdade(casa):
    """O mesmo comando do `disparar`, num processo de verdade com a home do teste: exporta e grava o estado."""
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text(
        json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    parada = time.time() - 2 * HORA
    _conversa(casa, escrita=parada)
    _codex(casa, escrita=parada)
    src = str(Path(sst.__file__).resolve().parents[1])
    env = {**os.environ, "HOME": str(casa.home), "USERPROFILE": str(casa.home),
           "PYTHONPATH": os.pathsep.join([src] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p])}
    feito = subprocess.run(
        [sys.executable, "-P", "-X", "utf8", "-m", "delegation_core.sessoes_sem_transcricao", "--em-segundo-plano"],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TETO_DO_PROCESSO_S)
    assert feito.returncode == 0, feito.stderr[-2000:]
    assert feito.stdout == ""                                             # quem dispara nao le a saida
    assert _notas(casa) == ["transcript-0c0d0e0f.md", "transcript-1a2b3c4d.md"]
    estado = sst.ler_estado(casa.home)
    assert sorted(estado["exportadas"]) == ["transcript-0c0d0e0f.md", "transcript-1a2b3c4d.md"]
    assert estado["faltam"] == {}


# ---------- doctor e listagem

def test_doctor_conta_o_codex(casa):
    _conversa(casa)
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0 + 5, falas=2)
    _codex(casa)
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 2 * HORA)
    assert r["status"] == "warn"
    assert "Codex: 1 conversations, 1 without a transcript, 0 newer than their transcript, 0 in use" in r["detail"]
    assert "transcript-0c0d0e0f.md (idle 2 h)" in r["detail"]
    assert "session-start hook exports stopped sessions on its own" in r["fix"] and "--exportar" in r["fix"]

    _nota(casa, "transcript-0c0d0e0f.md", exportada=T0 + 5, falas=2)
    assert doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 2 * HORA)["status"] == "ok"


def test_a_listagem_traz_o_codex(casa, monkeypatch, capsys):
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text(
        json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    monkeypatch.setattr(sst.time, "time", lambda: T0 + 2 * HORA)
    _codex(casa)

    assert sst._main([]) == 1
    saida = capsys.readouterr().out
    assert "Claude Code: no conversations on this machine" in saida
    assert "Codex: 1 conversations, 0 with a current transcript, 0 in use, 1 without a transcript" in saida
    assert "transcript-0c0d0e0f.md: idle for 120 min, no transcript" in saida
    assert sst._main(["--outra"]) == 2


def test_a_listagem_com_config_que_nao_e_objeto_diz_que_nao_leu(casa, monkeypatch, capsys):
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text("[]", encoding="utf-8")
    assert sst._main([]) == 2
    assert "not a JSON object" in capsys.readouterr().out
