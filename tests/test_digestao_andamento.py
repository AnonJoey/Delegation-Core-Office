""""Em andamento" tem teto: a digestao que parou de dar sinal perde a vez.

Em 22/12/2026 uma digestao parou num pedido ao modelo local as 16:59. A trava de arquivo
continuou com ela, a tarefa horaria das 17:27 voltou `em_andamento`, e nada mais foi resumido ate o
daemon ser reiniciado as 17:54.

Nenhum teste aqui mede tempo de parede: o relogio do estado de andamento e trocado por um que o teste
adianta, e a digestao presa fica presa num evento ate o teste solta-la.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from delegation_core import config, digestao_andamento, digestao_vault, historico_vault
from delegation_core.config import Config
from delegation_core.digestao.resumo import REDUZIR
from delegation_core.engine import FilaParada
from delegation_core.locking import arquivo_travado
from tests._espera import PRAZO_S

TETO = digestao_andamento.TETO_SEM_SINAL_S


def transcricao(falas: list[str]) -> str:
    linhas = ["---", 'title: "Raw transcript - teste"', "date: 2026-12-22", "exported_at: 2026-12-22T12:53:00",
              f"messages: {len(falas)}", "type: session-transcript", "---", "", "# Session transcript", "", "---", ""]
    for i, fala in enumerate(falas):
        linhas += [f"### {'You' if i % 2 == 0 else 'Claude'} *(2026-12-22 12:{i:02d})*", "", fala, "", "---", ""]
    return "\n".join(linhas)


def modelo(marca: str = ""):
    def perguntar(system, prompt):
        if system == REDUZIR:
            return f"## Resumo {marca}\n" + prompt.strip()
        return f"- DONE: {len(re.findall(r'^### ', prompt, re.M))} falas lidas {marca}"
    return perguntar


class _Vault:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, texto, meta):
        return True

    def stamp_indexed(self, rel):
        pass


class _Relogio:
    def __init__(self):
        self.agora = 1_800_000_000.0

    def __call__(self):
        return self.agora


@pytest.fixture
def relogio(monkeypatch):
    r = _Relogio()
    monkeypatch.setattr(digestao_andamento, "_agora", r)
    return r


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    monkeypatch.setattr(digestao_vault, "_CONTEUDO_VISTO", {})
    (tmp_path / "Sessions").mkdir()
    v = _Vault(Config(vault_path=str(tmp_path), vault_folders=["Sessions"], engine_mode="local"))
    yield v
    h = historico_vault.abrir(v.cfg)
    if h is not None:
        h.fechar()


def _bruta(vault, nome: str, falas=("organize a pasta", "Movi 40 arquivos.")):
    p = vault.cfg.vault / "Sessions" / nome
    p.write_text(transcricao(list(falas)), encoding="utf-8")
    return p


def _resumos(vault):
    return sorted(vault.cfg.vault.glob("Sessions/*Resumo da sessao*"))


def _estado() -> dict:
    return json.loads((Path(config.CONFIG_DIR) / "digestao-andamento.json").read_text(encoding="utf-8"))


class _Presa:
    """Uma digestao numa thread, parada dentro de um pedido ao modelo ate `soltar()`.

    Para no primeiro pedido (o map do primeiro pedaco) ou, com `no_reduce`, no pedido que junta os pedacos.
    """

    def __init__(self, vault, no_reduce: bool = False):
        self.dentro, self._solta = threading.Event(), threading.Event()
        self.resultado: dict = {}

        def perguntar(system, prompt):
            if (system == REDUZIR) == no_reduce:
                self.dentro.set()
                assert self._solta.wait(PRAZO_S), "o teste nao soltou a digestao presa"
            return modelo("PRESA")(system, prompt)

        self.thread = threading.Thread(
            target=lambda: self.resultado.update(digestao_vault.digerir(vault, perguntar=perguntar)), daemon=True)

    def __enter__(self):
        self.thread.start()
        assert self.dentro.wait(PRAZO_S)
        return self

    def soltar(self) -> dict:
        self._solta.set()
        self.thread.join(PRAZO_S)
        assert not self.thread.is_alive()
        return self.resultado

    def __exit__(self, *exc):
        self.soltar()


def test_outra_em_andamento_diz_onde_ela_esta_e_ha_quanto_tempo_sem_sinal(vault, relogio):
    _bruta(vault, "transcript-aaaaaaaa.md")
    with _Presa(vault):
        relogio.agora += 100
        r = digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA"))
        assert r["em_andamento"] is True and r["feitos"] == []
        assert r["andamento"]["transcricao"] == "transcript-aaaaaaaa.md"
        assert r["andamento"]["sem_sinal_ha_s"] == 100.0
        assert r["andamento"]["teto_sem_sinal_s"] == TETO
        relogio.agora += TETO - 101          # um segundo antes do teto ainda vale como em andamento
        assert digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA")).get("em_andamento") is True
    assert _resumos(vault) and "PRESA" in _resumos(vault)[0].read_text(encoding="utf-8")


def test_digestao_sem_sinal_alem_do_teto_perde_a_vez_e_nao_grava_ao_acordar(vault, relogio):
    bruta = _bruta(vault, "transcript-aaaaaaaa.md")
    with _Presa(vault) as presa:
        relogio.agora += TETO
        r = digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA"))
        assert "em_andamento" not in r
        assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]
        assert r["assumiu_a_vez_de"]["transcricao"] == "transcript-aaaaaaaa.md"
        assert r["assumiu_a_vez_de"]["sem_sinal_ha_s"] == TETO

        # A trava de arquivo segue com a que parou. Ela nao segura as proximas execucoes.
        _bruta(vault, "transcript-bbbbbbbb.md")
        r = digestao_vault.digerir(vault, perguntar=modelo("TERCEIRA"))
        assert [f["transcricao"] for f in r["feitos"]] == ["transcript-bbbbbbbb.md"]
        assert "assumiu_a_vez_de" not in r

        acordou = presa.soltar()
    assert acordou["superada"] is True and acordou["parou_em"] == "transcript-aaaaaaaa.md"
    assert acordou["feitos"] == []
    textos = [p.read_text(encoding="utf-8") for p in _resumos(vault)]
    assert len(textos) == 2 and not any("PRESA" in t for t in textos)
    assert not digestao_vault._arquivo_de_progresso(bruta).exists()   # nem o pedaco que ela recebeu ao acordar

    # Com a trava solta, a proxima execucao volta a entrar por ela.
    _bruta(vault, "transcript-cccccccc.md")
    r = digestao_vault.digerir(vault, perguntar=modelo("QUARTA"))
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-cccccccc.md"]
    assert "trava_presa" not in _estado() and "dona" not in _estado()


def test_presa_no_pedido_que_junta_os_pedacos_tambem_nao_grava_ao_acordar(vault, relogio):
    """Depois do ultimo pedaco nao ha mais `guardar`: quem confere a vez e o sinal de resumo pronto (ou o
    do pedido seguinte do reduce, quando ele tem mais de um)."""
    _bruta(vault, "transcript-aaaaaaaa.md", [f"fala {i} " + "x" * 2_500 for i in range(12)])
    with _Presa(vault, no_reduce=True) as presa:
        relogio.agora += TETO
        r = digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA"))
        assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]
        partes = r["feitos"][0]["partes"]
        assert r["assumiu_a_vez_de"]["passo"] == "reduce, pedido 1"
        # os pedacos que a presa ja tinha recebido estao guardados e nao voltam ao modelo
        assert r["feitos"][0]["pedacos_de_execucao_anterior"] == partes
        acordou = presa.soltar()
    assert acordou["superada"] is True and acordou["feitos"] == []
    textos = [p.read_text(encoding="utf-8") for p in _resumos(vault)]
    assert len(textos) == 1 and "## Resumo SEGUNDA" in textos[0] and "## Resumo PRESA" not in textos[0]
    # o resumo de quem assumiu nao foi trocado: nenhuma versao dele entrou no historico das notas
    rel = _resumos(vault)[0].relative_to(vault.cfg.vault).as_posix()
    assert historico_vault.abrir(vault.cfg).versoes(rel) == []


@pytest.mark.parametrize("acorda_com", [FilaParada("a fila do modelo nao andou"), RuntimeError("resposta ilegivel")],
                         ids=["servidor_travado", "erro_na_ultima_da_fila"])
def test_quem_perdeu_a_vez_e_acorda_com_erro_nao_grava_registro_nem_faz_o_pedido_de_prova(
        vault, relogio, acorda_com):
    """O erro do pedido tira a execucao do laco sem passar por sinal. Sem conferir a vez ali, ela gravava
    como vazia uma transcricao que quem assumiu a vez tinha resumido, e contava falha contra a outra."""
    _bruta(vault, "transcript-aaaaaaaa.md", ("limpe a tela", "Feito."))
    presa_em = _bruta(vault, "transcript-bbbbbbbb.md")
    # a fila sai da mais nova para a mais antiga: a que nao tem o que resumir vem antes da que prende
    os.utime(presa_em, (presa_em.stat().st_mtime - 3600,) * 2)
    dentro, solta, resultado, de_prova = threading.Event(), threading.Event(), {}, []

    def perguntar(system, prompt):
        if "limpe a tela" in prompt:
            return ""                                   # nada para resumir: fica lembrada como vazia
        if "organize a pasta" in prompt:
            dentro.set()
            assert solta.wait(PRAZO_S), "o teste nao soltou a digestao presa"
            raise acorda_com
        de_prova.append(prompt)
        return "- DONE: o modelo responde"

    primeira = threading.Thread(
        target=lambda: resultado.update(digestao_vault.digerir(vault, perguntar=perguntar)), daemon=True)
    primeira.start()
    assert dentro.wait(PRAZO_S)
    relogio.agora += TETO
    r = digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA"))
    assert sorted(f["transcricao"] for f in r["feitos"]) == ["transcript-aaaaaaaa.md", "transcript-bbbbbbbb.md"]
    solta.set()
    primeira.join(PRAZO_S)
    assert not primeira.is_alive()

    assert resultado["superada"] is True and resultado["parou_em"] == "transcript-bbbbbbbb.md"
    assert resultado["feitos"] == []
    assert not digestao_vault._arquivo_de_vazias(vault.cfg).exists()
    assert not digestao_vault._arquivo_de_falhas(vault.cfg).exists()
    assert de_prova == []
    assert len(_resumos(vault)) == 2


def test_quem_perde_a_vez_presa_no_pedido_de_prova_nao_conta_falha(vault, relogio):
    """O pedido de prova e um pedido ao modelo como os outros e pode ficar preso igual. A vez era conferida
    antes dele e nao depois: quem acordava da prova sem a vez contava falha contra a transcricao que a
    outra execucao ja tinha resumido."""
    _bruta(vault, "transcript-bbbbbbbb.md")
    dentro, solta, resultado = threading.Event(), threading.Event(), {}

    def perguntar(system, prompt):
        if "organize a pasta" in prompt:
            raise RuntimeError("resposta ilegivel")
        dentro.set()                                    # o pedido de prova
        assert solta.wait(PRAZO_S), "o teste nao soltou a digestao presa"
        return "- DONE: o modelo responde"

    primeira = threading.Thread(
        target=lambda: resultado.update(digestao_vault.digerir(vault, perguntar=perguntar)), daemon=True)
    primeira.start()
    assert dentro.wait(PRAZO_S)
    assert digestao_andamento.quadro()["passo"] == "fechando"
    relogio.agora += TETO
    r = digestao_vault.digerir(vault, perguntar=modelo("SEGUNDA"))
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-bbbbbbbb.md"]
    solta.set()
    primeira.join(PRAZO_S)
    assert not primeira.is_alive()

    assert not digestao_vault._arquivo_de_falhas(vault.cfg).exists()
    assert resultado["superada"] is True and resultado["feitos"] == []
    assert resultado["parou_em"] == "transcript-bbbbbbbb.md"
    assert len(_resumos(vault)) == 1


def test_quem_tem_a_vez_e_para_por_erro_segue_gravando_os_registros(vault, relogio):
    """A conferencia da vez no fim nao muda nada para quem nao a perdeu."""
    _bruta(vault, "transcript-aaaaaaaa.md", ("limpe a tela", "Feito."))
    ruim = _bruta(vault, "transcript-bbbbbbbb.md")
    os.utime(ruim, (ruim.stat().st_mtime - 3600,) * 2)

    def perguntar(system, prompt):
        if "limpe a tela" in prompt:
            return ""
        if "organize a pasta" in prompt:
            raise RuntimeError("resposta ilegivel")
        return "- DONE: o modelo responde"

    r = digestao_vault.digerir(vault, perguntar=perguntar)
    assert "superada" not in r and r["vazias"] == ["transcript-aaaaaaaa.md"]
    assert list(json.loads(digestao_vault._arquivo_de_vazias(vault.cfg).read_text(encoding="utf-8"))) == [
        "transcript-aaaaaaaa.md"]
    falhas = json.loads(digestao_vault._arquivo_de_falhas(vault.cfg).read_text(encoding="utf-8"))
    assert falhas["transcript-bbbbbbbb.md"]["n"] == 1
    assert digestao_andamento.quadro() is None


def test_estado_de_andamento_perdido_no_meio_nao_derruba_a_digestao(vault, relogio):
    _bruta(vault, "transcript-aaaaaaaa.md", [f"fala {i} " + "x" * 2_500 for i in range(12)])
    arquivo = Path(config.CONFIG_DIR) / "digestao-andamento.json"
    pedidos = []

    def perguntar(system, prompt):
        pedidos.append(system)
        if len(pedidos) == 1:
            arquivo.rename(arquivo.with_name("digestao-andamento.perdido"))
        elif len(pedidos) == 3:
            arquivo.write_text("{ isto nao e json", encoding="utf-8")
        return modelo()(system, prompt)

    r = digestao_vault.digerir(vault, perguntar=perguntar)
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"] and "superada" not in r
    assert len(pedidos) >= 4 and digestao_andamento.quadro() is None


@pytest.mark.parametrize("estado", [
    [], {"vez": "x", "dona": "texto"}, {"vez": "x", "dona": {"id": "x", "sinal": "ontem"}},
    {"ultima_tomada": {"em": None}, "execucoes": {"sem_andar": "muitas"}},
], ids=["lista", "dona_texto", "sinal_texto", "contas_texto"])
def test_estado_de_andamento_com_forma_errada_nao_para_a_digestao(vault, relogio, estado):
    _bruta(vault, "transcript-aaaaaaaa.md")
    (Path(config.CONFIG_DIR) / "digestao-andamento.json").write_text(json.dumps(estado), encoding="utf-8")
    assert digestao_andamento.quadro() is None
    assert digestao_andamento.situacao() == {"dona": None, "ultima_tomada": None, "execucoes": {"sem_andar": 0}}
    r = digestao_vault.digerir(vault, perguntar=modelo())
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]


def test_estado_de_andamento_ocupado_nao_para_quem_tem_a_trava_da_digestao(vault, relogio, monkeypatch):
    monkeypatch.setattr(digestao_andamento, "_ESPERA_DO_ESTADO_S", 0)
    _bruta(vault, "transcript-aaaaaaaa.md")
    with arquivo_travado(Path(config.CONFIG_DIR) / "digestao-andamento.json", espera=0):
        with arquivo_travado(Path(config.CONFIG_DIR) / "digestao", espera=0):
            r = digestao_vault.digerir(vault, perguntar=modelo())
            assert r["em_andamento"] is True and r["andamento"]["passo"] == "estado de andamento ocupado"
        r = digestao_vault.digerir(vault, perguntar=modelo())
        assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]


def test_trava_ocupada_sem_registro_de_andamento_so_perde_a_vez_depois_do_teto(vault, relogio):
    """Uma digestao de versao anterior a este registro segura a trava e nao escreve sinal nenhum."""
    _bruta(vault, "transcript-aaaaaaaa.md")
    with arquivo_travado(Path(config.CONFIG_DIR) / "digestao", espera=0):
        r = digestao_vault.digerir(vault, perguntar=modelo())
        assert r["em_andamento"] is True and r["andamento"]["sem_sinal_ha_s"] == 0.0
        relogio.agora += TETO - 1
        assert digestao_vault.digerir(vault, perguntar=modelo()).get("em_andamento") is True
        relogio.agora += 1
        r = digestao_vault.digerir(vault, perguntar=modelo())
        assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]
        assert r["assumiu_a_vez_de"]["passo"] == "trava ocupada, sem registro de andamento"


def test_digestao_que_caiu_com_a_trava_nao_segura_a_vez_ate_o_teto(vault, relogio):
    """O processo caiu no meio: a trava de arquivo se solta sozinha, o registro de andamento fica."""
    _bruta(vault, "transcript-aaaaaaaa.md")
    vez, _ = digestao_andamento.entrar(com_trava=True)
    vez.sinal("transcript-aaaaaaaa.md", "comecou")
    relogio.agora += 5
    r = digestao_vault.digerir(vault, perguntar=modelo())
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]
    assert "assumiu_a_vez_de" not in r


def test_dona_da_vez_em_processo_que_nao_existe_mais_nao_segura_a_vez(vault, relogio):
    _bruta(vault, "transcript-aaaaaaaa.md")
    morto = subprocess.Popen([sys.executable, "-c", "pass"])
    morto.wait()

    def registrar(pid):
        (Path(config.CONFIG_DIR) / "digestao-andamento.json").write_text(json.dumps({
            "vez": "outra", "dona": {"id": "outra", "processo": "outro-processo", "pid": pid, "com_trava": False,
                                     "comecou": relogio.agora, "sinal": relogio.agora,
                                     "transcricao": "transcript-aaaaaaaa.md", "passo": "comecou"}}),
            encoding="utf-8")

    registrar(os.getpid())                   # outro processo, vivo e com sinal recente: em andamento
    assert digestao_vault.digerir(vault, perguntar=modelo()).get("em_andamento") is True
    registrar(morto.pid)
    r = digestao_vault.digerir(vault, perguntar=modelo())
    assert [f["transcricao"] for f in r["feitos"]] == ["transcript-aaaaaaaa.md"]


def test_ha_um_sinal_antes_de_cada_pedido_ao_modelo(vault, relogio):
    falas = [f"fala {i} " + "x" * 2_500 for i in range(12)]
    _bruta(vault, "transcript-aaaaaaaa.md", falas)
    vistos = []

    def perguntar(system, prompt):
        relogio.agora += 60
        vistos.append((digestao_andamento.quadro()["passo"], digestao_andamento.quadro()["sem_sinal_ha_s"]))
        return modelo()(system, prompt)

    r = digestao_vault.digerir(vault, perguntar=perguntar)
    partes = r["feitos"][0]["partes"]
    assert partes >= 3
    # o primeiro pedaco depois de "comecou", cada pedaco seguinte depois do sinal do anterior, e o reduce
    # depois do sinal dele: nenhum pedido comeca com mais de um pedido de silencio atras dele
    assert [p for p, _ in vistos] == (["comecou"] + [f"pedaco {i} de {partes}" for i in range(1, partes)]
                                      + ["reduce, pedido 1"])
    assert {s for _, s in vistos} == {60.0}
    assert digestao_andamento.quadro() is None      # acabou: ninguem em andamento


def test_o_reduce_em_etapas_da_um_sinal_antes_de_cada_pedido(vault, relogio):
    """Respostas longas do map nao cabem num pedido de reduce so: ele junta por grupos e depois junta os
    grupos. Com um sinal so antes do primeiro pedido, o silencio crescia a cada pedido do reduce."""
    nomes = {"alfa": "transcript-aaaaaaaa.md", "beta": "transcript-bbbbbbbb.md"}
    for marca, nome in nomes.items():
        _bruta(vault, nome, [f"fala {marca} {i} " + "x" * 2_500 for i in range(12)])
    vistos, lendo = [], []

    def perguntar(system, prompt):
        relogio.agora += 60
        if system != REDUZIR:
            lendo[:] = ["beta" if "fala beta" in prompt else "alfa"]
        q = digestao_andamento.quadro()
        vistos.append((lendo[0], system == REDUZIR, q["transcricao"], q["passo"], q["sem_sinal_ha_s"]))
        if system == REDUZIR:
            return f"- DONE: junta de {len(prompt)} caracteres"
        return "- DONE: " + "y" * 6_000

    r = digestao_vault.digerir(vault, perguntar=perguntar)       # as duas na mesma execucao
    assert sorted(f["transcricao"] for f in r["feitos"]) == sorted(nomes.values())
    assert {silencio for *_, silencio in vistos} == {60.0}
    for marca, nome in nomes.items():
        dela = [v for v in vistos if v[0] == marca]
        assert {v[2] for v in dela} == {nome}                    # o sinal leva o nome da transcricao da vez
        do_reduce = [v[3] for v in dela if v[1]]
        assert len(do_reduce) >= 3, do_reduce                    # um pedido por grupo e o que junta os grupos
        assert do_reduce == [f"reduce, pedido {i}" for i in range(1, len(do_reduce) + 1)]


def test_fila_do_modelo_parada_para_a_digestao_sem_contar_falha_contra_a_transcricao(vault, relogio):
    _bruta(vault, "transcript-aaaaaaaa.md")
    _bruta(vault, "transcript-bbbbbbbb.md")
    pedidos = []

    def perguntar(system, prompt):
        pedidos.append(system)
        raise FilaParada("the local model queue did not move: no slot opened in 900s")

    r = digestao_vault.digerir(vault, perguntar=perguntar)
    assert "queue did not move" in r["servidor_travado"]
    assert len(pedidos) == 1                 # a segunda transcricao nem e tentada: esperaria a mesma fila
    assert r["falhas"] == [] and digestao_vault._falhas_conhecidas(vault.cfg) == {}
    assert len(digestao_vault.pendentes(vault.cfg)) == 2
