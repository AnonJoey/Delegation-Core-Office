"""Quem esta digerindo agora, e ha quanto tempo deu sinal.

Em 22/12/2026 uma digestao parou num pedido ao modelo local as 16:59 e a trava de arquivo
continuou com ela: a tarefa horaria das 17:27 voltou `em_andamento`, e nada mais foi resumido ate o
daemon ser reiniciado as 17:54. A trava diz que alguem a segura, nao que esse alguem esta trabalhando.

Este modulo guarda o segundo dado. A digestao que roda marca cada passo num arquivo de estado (comecou
uma transcricao, recebeu um pedaco, tem um resumo pronto). Quem chega e encontra a trava ocupada le o
estado: com sinal recente, volta `em_andamento`; sem sinal ha `TETO_SEM_SINAL_S` ou mais, assume a vez.
A que foi superada descobre no passo seguinte que a vez ja nao e dela e para sem gravar mais nada.

O arquivo fica fora do vault, como a trava: e estado desta maquina.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path

logger = logging.getLogger("digestao")

#: Tempo sem sinal a partir do qual uma digestao deixa de valer como "em andamento". Ha um sinal antes
#: de cada pedido ao modelo, entao o teto mede um pedido so. Numa instalacao medida em 22/12/2026 a
#: transcricao mais demorada do dia levou 116 s inteira; a espera pela fila do modelo desiste em 900 s
#: (`llama_queue_wait_sec`). Um pedido que demore mais que o teto e depois responda so custa trabalho
#: repetido: a execucao superada nao grava.
TETO_SEM_SINAL_S = 1800.0

#: Quantas execucoes seguidas com transcricao pendente e nenhum resumo abrem alerta (vigia.py). A tarefa
#: horaria roda uma por hora: tres sao tres horas com a fila parada.
SEM_ANDAR_ALERTA = 3

#: Por quanto tempo uma vez tomada de uma digestao parada segue aparecendo no alerta.
TOMADA_VISIVEL_S = 24 * 3600.0

#: Espera pela trava curta do arquivo de estado, que so e segurada durante uma leitura e uma escrita.
_ESPERA_DO_ESTADO_S = 5.0

#: Distingue este processo de outro com o mesmo PID (PID reaproveitado depois de um reinicio).
_PROCESSO = uuid.uuid4().hex


class Superada(Exception):
    """Outra digestao assumiu a vez enquanto esta estava parada."""


def _agora() -> float:
    return time.time()


def _arquivo() -> Path:
    from . import config
    return Path(config.CONFIG_DIR) / "digestao-andamento.json"


def _ler() -> dict:
    try:
        dados = json.loads(_arquivo().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(dados, dict):
        return {}
    # Parte sem o numero de que as contas dependem sai: um arquivo estragado nao pode parar a digestao.
    for parte, numero in (("dona", "sinal"), ("ultima_tomada", "em"), ("execucoes", "sem_andar")):
        item = dados.get(parte)
        if not (isinstance(item, dict) and isinstance(item.get(numero), (int, float))):
            dados.pop(parte, None)
    return dados


def _trocar(modificar):
    """Le, modifica e grava o estado sob a trava curta. Devolve o que `modificar` devolveu.

    `modificar(estado)` altera o dicionario no lugar. Levanta `TravaIndisponivel` se a trava curta nao
    abrir; falha de escrita nao levanta (a digestao nao para porque o estado nao pode ser gravado).
    """
    from .arquivos_json import gravar_json
    from .locking import arquivo_travado

    arq = _arquivo()
    with arquivo_travado(arq, _ESPERA_DO_ESTADO_S):
        estado = _ler()
        saida = modificar(estado)
        try:
            gravar_json(arq, estado)
        except OSError as e:
            logger.warning("digestao: o estado de andamento nao pode ser gravado: %s", e)
        return saida


def _processo_vivo(pid) -> bool:
    """Se o processo `pid` existe. Na duvida, sim: ai quem decide e o tempo sem sinal."""
    try:
        import psutil
        return bool(psutil.pid_exists(int(pid)))
    except Exception:  # noqa: BLE001 - sem psutil ou com pid ilegivel nao ha o que afirmar
        return True


def _quadro(dona: dict, agora: float) -> dict:
    """O que se sabe da digestao dona da vez, para quem pergunta."""
    return {"desde": dona.get("comecou"), "ultimo_sinal": dona.get("sinal"),
            "sem_sinal_ha_s": round(max(0.0, agora - float(dona.get("sinal") or 0)), 1),
            "transcricao": dona.get("transcricao"), "passo": dona.get("passo"),
            "teto_sem_sinal_s": TETO_SEM_SINAL_S}


class Vez:
    """A vez de uma digestao. `sinal()` a cada passo, `sair()` no fim."""

    def __init__(self, ident: str | None, com_trava: bool = False):
        self.id = ident  # None: a vez veio da trava de arquivo e o estado nao pode ser lido nem gravado
        self.com_trava = com_trava

    def sinal(self, transcricao: str | None = None, passo: str = "") -> None:
        """Marca um passo. Levanta `Superada` se outra digestao entrou depois desta."""
        from .locking import TravaIndisponivel

        if self.id is None:
            return

        def marcar(estado: dict) -> bool:
            atual = estado.get("vez")
            if atual is not None and atual != self.id:
                return False
            dona = estado.get("dona") if isinstance(estado.get("dona"), dict) else None
            if atual is None or dona is None or dona.get("id") != self.id:
                # o arquivo sumiu ou veio ilegivel: ninguem tomou a vez, ela e afirmada de novo
                dona = {"id": self.id, "processo": _PROCESSO, "pid": os.getpid(),
                        "com_trava": self.com_trava, "comecou": _agora()}
                estado["vez"], estado["dona"] = self.id, dona
            dona["sinal"] = _agora()
            if transcricao is not None:
                dona["transcricao"] = transcricao
            dona["passo"] = passo
            return True

        try:
            minha = _trocar(marcar)
        except TravaIndisponivel:
            return  # sem conseguir ler o estado nao ha como afirmar que a vez foi tomada
        if not minha:
            raise Superada("outra digestao assumiu a vez")

    def sair(self) -> None:
        from .locking import TravaIndisponivel

        if self.id is None:
            return

        def soltar(estado: dict) -> None:
            if estado.get("vez") == self.id:
                estado.pop("dona", None)

        try:
            _trocar(soltar)
        except TravaIndisponivel:
            pass  # a dona fica no arquivo e vence pelo teto


def entrar(com_trava: bool) -> tuple[Vez | None, dict | None]:
    """Pede a vez. `com_trava`: se quem chama conseguiu a trava de arquivo da digestao.

    Devolve `(vez, None)` quando a vez e de quem chama, `(vez, quadro)` quando ela foi tomada de uma
    digestao sem sinal (o quadro diz de qual), e `(None, quadro)` quando ha outra em andamento.
    """
    from .locking import TravaIndisponivel

    def decidir(estado: dict):
        agora = _agora()
        dona = estado.get("dona") if isinstance(estado.get("dona"), dict) else None
        tomada = None
        if dona is not None:
            sem_sinal = agora - float(dona.get("sinal") or 0)
            if com_trava and dona.get("com_trava"):
                pass  # a trava que era dela esta comigo: ela acabou sem avisar (o processo caiu)
            elif dona.get("processo") != _PROCESSO and not _processo_vivo(dona.get("pid")):
                pass  # o processo dela nao existe mais
            elif sem_sinal >= TETO_SEM_SINAL_S:
                tomada = _quadro(dona, agora)
                if dona.get("com_trava") and not com_trava:
                    estado["trava_presa"] = True  # a trava segue com quem parou
            else:
                return None, _quadro(dona, agora)
        elif not com_trava and not estado.get("trava_presa"):
            # Trava ocupada e ninguem no estado: uma digestao que acabou de entrar e ainda nao se
            # registrou, ou uma de versao anterior a este arquivo. Nao ha sinal velho que autorize tomar
            # a vez agora. Fica anotado quando isso foi visto: sem sinal dali em diante, o teto vale
            # tambem para ela.
            estado["dona"] = {"id": None, "processo": None, "pid": None, "com_trava": True, "comecou": agora,
                              "sinal": agora, "transcricao": None,
                              "passo": "trava ocupada, sem registro de andamento"}
            return None, _quadro(estado["dona"], agora)
        if com_trava:
            estado.pop("trava_presa", None)
        ident = uuid.uuid4().hex[:12]
        estado["vez"] = ident
        estado["dona"] = {"id": ident, "processo": _PROCESSO, "pid": os.getpid(), "com_trava": bool(com_trava),
                          "comecou": agora, "sinal": agora, "transcricao": None, "passo": "entrou"}
        if tomada is not None:
            estado["ultima_tomada"] = {**tomada, "em": agora}
        return Vez(ident, bool(com_trava)), tomada

    try:
        vez, quadro = _trocar(decidir)
    except TravaIndisponivel:
        if com_trava:
            return Vez(None, True), None  # com a trava da digestao na mao, o estado e so registro
        return None, {"desde": None, "ultimo_sinal": None, "sem_sinal_ha_s": None, "transcricao": None,
                      "passo": "estado de andamento ocupado", "teto_sem_sinal_s": TETO_SEM_SINAL_S}
    if vez is not None and quadro is not None:
        logger.warning("digestao: a anterior estava sem sinal ha %.0f s (teto %.0f s), parada em %s (%s); "
                       "esta execucao assume a vez", quadro["sem_sinal_ha_s"], TETO_SEM_SINAL_S,
                       quadro.get("transcricao") or "nenhuma transcricao", quadro.get("passo") or "sem passo")
    return vez, quadro


def quadro() -> dict | None:
    """A digestao dona da vez agora, ou None. So leitura."""
    dona = _ler().get("dona")
    return _quadro(dona, _agora()) if isinstance(dona, dict) else None


def registrar_execucao(saida: dict) -> None:
    """Conta as execucoes seguidas que tinham transcricao pendente e nao resumiram nenhuma.

    Ate 22/12/2026 o resultado da digestao horaria ia so para o log: fila parada por horas (modelo fora
    do ar, fila do modelo sem vaga, toda transcricao falhando) nao aparecia em lugar nenhum que um
    agente le. So conta a execucao que teve a vez e foi ate o fim: a que voltou `em_andamento` nao viu
    a fila, e a `superada` ja nao e dona de nada. Zera quando uma execucao resume, descarta uma vazia,
    para pelo prazo no meio de uma transcricao (estava trabalhando) ou encontra a fila vazia.
    """
    from .locking import TravaIndisponivel

    if not isinstance(saida, dict) or any(saida.get(k) for k in ("em_andamento", "superada", "desligado", "skipped")):
        return
    pendentes = int(saida.get("pendentes_antes") or 0)
    andou = bool(saida.get("feitos") or saida.get("vazias") or saida.get("interrompida_pelo_prazo"))
    falhas = saida.get("falhas") or []
    if saida.get("servidor_travado"):
        motivo = str(saida["servidor_travado"])
    elif falhas:
        motivo = f"{falhas[0].get('transcricao')}: {falhas[0].get('erro')}"
    else:
        motivo = "a execucao terminou sem tentar nenhuma transcricao"
    agora = _agora()

    def contar(estado: dict) -> None:
        antes = estado.get("execucoes") if isinstance(estado.get("execucoes"), dict) else {}
        if andou or not pendentes:
            estado["execucoes"] = {"sem_andar": 0}
            return
        seguidas = int(antes.get("sem_andar") or 0)
        estado["execucoes"] = {"sem_andar": seguidas + 1, "desde": antes.get("desde") if seguidas else agora,
                               "ultima": agora, "pendentes": pendentes, "motivo": motivo[:200]}

    try:
        _trocar(contar)
    except TravaIndisponivel:
        pass  # o estado e registro: a digestao nao falha por nao conseguir conta-la


def situacao() -> dict:
    """O que o vigia olha: a dona da vez, a ultima vez tomada e as execucoes que nao andaram. So leitura."""
    estado = _ler()
    agora = _agora()
    dona = estado.get("dona")
    tomada = estado.get("ultima_tomada")
    execucoes = estado.get("execucoes")
    return {"dona": _quadro(dona, agora) if isinstance(dona, dict) else None,
            "ultima_tomada": ({**tomada, "ha_s": round(max(0.0, agora - float(tomada.get("em") or 0)), 1)}
                              if isinstance(tomada, dict) else None),
            "execucoes": execucoes if isinstance(execucoes, dict) else {"sem_andar": 0}}
