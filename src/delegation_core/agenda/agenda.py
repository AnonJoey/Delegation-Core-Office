"""Tarefas recorrentes por cron, com estado em disco e contagem de falha.

## Por que existe

O delegation-core so sabia agendar uma vez (`local_task_submit` com
`run_after`). Tudo que precisa acontecer de novo dependia de alguem lembrar,
ou de um hook de sessao do Claude Code, que so roda quando alguem abre o
Claude Code. Nesta maquina o `reindex.log` ficou parado de 01/09 a 26/09 sem
que nada avisasse.

O openclaw (`src/cron/`, com `failure-alerts.ts`) e o hermes
(`cron/scheduler.py`) tem agenda propria com alerta de falha. Esta traz o
nucleo disso.

## Regras

- **Primeira vez que uma tarefa aparece nao dispara.** A ancora e o momento em
  que ela foi vista; a primeira execucao e o proximo horario depois disso.
  Sem isso, subir o daemon dispararia toda tarefa de uma vez.
- **Atraso nao vira rajada.** Se o daemon ficou fora durante varios horarios, a
  tarefa roda uma vez so e a ancora pula para agora. Doze reindex seguidos
  depois de uma noite desligado nao servem a ninguem.
- **Tarefa `so_na_janela` nao recupera fora de hora.** A regra acima roda a tarefa
  atrasada assim que o daemon volta, a qualquer hora: e o que uma maquina que dorme
  de noite precisa para o reindex acontecer. Para a tarefa cujo cron escolhe as horas
  de proposito (a digestao continua, fora do expediente), a mesma regra a disparava
  as 09:00, quando a maquina acordava. Com `so_na_janela`, a execucao atrasada so
  acontece se a hora atual ainda esta entre as do cron; senao a ancora pula para
  agora e a tarefa espera o proximo horario dela.
- **Relogio que recuou nao cala a agenda.** Ancora no futuro (fuso trocado num
  notebook, acerto manual) deixava toda tarefa parada ate o relogio alcancar a
  ancora: 4 horas sem nenhuma, nem a dos alertas, numa troca de 4 horas. A ancora
  adiantada volta para agora.
- **Falha conta.** `falhas_seguidas` volta a zero no primeiro sucesso; e o que
  o alerta de falha le.

## Criterio de lego

Recebe tarefas e um executor por chamada; guarda estado num JSON. Nao sabe o
que cada acao faz, nem o que e daemon, vault ou MCP.
"""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .cron import Cron, CronInvalido

#: O laco do daemon olha a agenda a cada 30 s e uma tarefa sincrona pode segurar a
#: seguinte por alguns minutos: ate aqui a execucao conta como na hora, nao como atrasada.
ATRASO_TOLERADO = timedelta(minutes=5)
#: Recuo de relogio menor que isto e acerto de NTP: mexer na ancora ai fazia a
#: tarefa que acabou de rodar ficar devida de novo no mesmo minuto.
RECUO_TOLERADO = timedelta(minutes=5)


def _ancora(estado: dict) -> datetime | None:
    """A ancora gravada, ou None. Uma ilegivel no agenda.json levantava ValueError no laco e nenhuma
    tarefa rodava, nem as outras (medido em 29/12/2026). Com fuso, a comparacao com `agora` levantaria."""
    try:
        d = datetime.fromisoformat(str(estado.get("ancora") or ""))
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except (ValueError, OverflowError):  # OverflowError: com fuso, no ano 1 ou 9999
        return None


@dataclass
class Tarefa:
    nome: str
    cron: str
    acao: str
    argumentos: dict = field(default_factory=dict)
    ligada: bool = True
    #: Atrasada, so roda se a hora atual ainda esta entre as do cron (ver "Regras").
    so_na_janela: bool = False

    def expressao(self) -> Cron:
        return Cron.ler(self.cron)


def tarefas_de_config(lista: list[dict]) -> tuple[list[Tarefa], list[str]]:
    """Le a lista da config. Tarefa com cron invalido fica de fora e vira erro legivel.

    Valor que nao e lista nao agenda nada e diz o tipo recebido: `true` levantava TypeError em quem
    monta a agenda, e `false`, `0` e `""` viravam lista vazia sem erro nenhum (29/12/2026).
    """
    if lista is None:
        return [], []
    if not isinstance(lista, (list, tuple)):
        return [], [f"agenda_tarefas must be a list of tasks ([] turns every routine off), "
                    f"got {type(lista).__name__}: no routine was scheduled"]
    ok, erros = [], []
    nomes = set()
    for i, d in enumerate(lista):
        if not isinstance(d, dict):
            erros.append(f"task {i}: must be an object with nome, cron and acao, got {type(d).__name__}")
            continue
        ligada = d.get("ligada", True)
        if not isinstance(ligada, bool):
            # bool("false") e True: a tarefa que a pessoa desligou com texto continuava rodando
            erros.append(f"task {i} ('{d.get('nome', '')}'): ligada must be true or false, "
                         f"got {type(ligada).__name__}; the task was left out")
            continue
        try:
            t = Tarefa(nome=str(d["nome"]), cron=str(d["cron"]), acao=str(d["acao"]),
                       argumentos=dict(d.get("argumentos") or {}), ligada=ligada)
            t.expressao()
            janela = d.get("so_na_janela", False)
            if not isinstance(janela, bool):
                raise ValueError(f"so_na_janela must be true or false, got {janela!r}")
            t.so_na_janela = janela
        except (KeyError, TypeError, ValueError, CronInvalido) as e:
            erros.append(f"tarefa {i}: {e}")
            continue
        if t.nome in nomes:
            erros.append(f"tarefa {i}: nome repetido '{t.nome}'")
            continue
        nomes.add(t.nome)
        ok.append(t)
    return ok, erros


class EmSegundoPlano(dict):
    """Resultado de uma acao que so disparou o trabalho; o desfecho chega depois, por `Agenda.concluir`."""


class Agenda:
    def __init__(self, caminho_estado: str | Path, tarefas: list[Tarefa],
                 substituir: Callable[[Path, Path], object] | None = None):
        """`substituir(origem, alvo)`: a troca atomica de quem monta a agenda. O daemon passa a do
        nucleo, que insiste enquanto o destino esta aberto no Windows; este pacote nao importa o
        nucleo, e sozinho fica com o `os.replace`."""
        self.caminho = Path(caminho_estado)
        self._substituir = substituir
        self.tarefas = {t.nome: t for t in tarefas}
        self._trava = threading.Lock()
        self._estado = self._ler()

    # ── estado ─────────────────────────────────────────────────────────────

    def _ler(self) -> dict:
        try:
            d = json.loads(self.caminho.read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _gravar(self) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.caminho.with_name(self.caminho.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self._estado, ensure_ascii=False, indent=1), encoding="utf-8")
        if self._substituir is not None:
            self._substituir(tmp, self.caminho)
        else:
            os.replace(tmp, self.caminho)

    def estado(self, nome: str) -> dict:
        with self._trava:
            return dict(self._estado.get(nome, {}))

    # ── quando ─────────────────────────────────────────────────────────────

    def devidas(self, agora: datetime | None = None) -> list[Tarefa]:
        """As tarefas cujo proximo horario depois da ancora ja passou."""
        agora = agora or datetime.now()
        saida = []
        mudou = False
        with self._trava:
            for t in self.tarefas.values():
                if not t.ligada:
                    continue
                e = self._estado.setdefault(t.nome, {})
                if _ancora(e) is None:  # ausente, ou texto que nao e data: vale como tarefa nova
                    e["ancora"] = agora.isoformat(timespec="seconds")
                    mudou = True
                    continue
                if e.get("rodando"):
                    continue
                ancora = _ancora(e)
                if ancora - agora > RECUO_TOLERADO:
                    e["ancora"] = agora.isoformat(timespec="seconds")
                    mudou = True
                    continue
                try:
                    expressao = t.expressao()
                    prevista = expressao.proxima(ancora)
                except CronInvalido:
                    # A tarefa cujo cron nao da para calcular fica de fora sozinha.
                    # A excecao saindo deste laco parava TODAS as tarefas; o erro
                    # dela aparece em `proximas`.
                    continue
                if prevista > agora:
                    continue
                if t.so_na_janela and agora - prevista > ATRASO_TOLERADO and not expressao.hora_casa(agora):
                    e["ancora"] = agora.isoformat(timespec="seconds")
                    e["pulada"] = {"prevista": prevista.isoformat(timespec="minutes"),
                                   "em": agora.isoformat(timespec="seconds")}
                    mudou = True
                    continue
                saida.append(t)
            if mudou:
                self._gravar()
        return saida

    def proximas(self, agora: datetime | None = None) -> list[dict]:
        agora = agora or datetime.now()
        saida = []
        with self._trava:
            for t in self.tarefas.values():
                e = self._estado.get(t.nome, {})
                base = _ancora(e) or agora
                proxima, erro = None, {}
                if t.ligada:
                    try:
                        proxima = t.expressao().proxima(base).isoformat(timespec="minutes")
                    except CronInvalido as ex:
                        erro = {"erro": str(ex)}  # a listagem responde, e diz qual tarefa nao roda
                saida.append({
                    **asdict(t),
                    "proxima": proxima,
                    **{k: v for k, v in e.items() if k != "ancora"},
                    **erro,
                })
        return sorted(saida, key=lambda d: d["proxima"] or "9999")

    # ── executar ───────────────────────────────────────────────────────────

    def concluir(self, nome: str, rodada: str, erro: str | None, contar: bool = True) -> None:
        """O desfecho de um trabalho que a tarefa entregou a outra thread (`EmSegundoPlano`).

        `rodada` e a ancora de quando ela foi disparada. Sem isto a agenda dizia ok e zerava
        `falhas_seguidas` na entrega, e um reindex que falhava toda noite nao virava alerta (30/12/2026).
        `contar=False`: a mesma falha ja foi somada por outro pedido desta tarefa.
        """
        with self._trava:
            e = self._estado.setdefault(nome, {})
            e["concluida_da"] = rodada
            if erro is None:
                e["ultimo_status"] = "ok"
                e["falhas_seguidas"] = 0
                e.pop("ultimo_erro", None)
                e.pop("ultimo_detalhe", None)
            else:
                e["ultimo_status"] = "erro"
                e["falhas_seguidas"] = int(e.get("falhas_seguidas", 0)) + int(contar)
                e["ultimo_erro"] = erro
                e.pop("ultimo_detalhe", None)
            self._gravar()

    def executar(self, tarefa: Tarefa, executor: Callable[[dict], object],
                 agora: datetime | None = None) -> dict:
        """Roda uma vez, registra resultado e duracao, e move a ancora para agora.

        A tarefa que ja esta rodando neste processo nao roda de novo: volta
        `{"skipped": "running"}` sem tocar no estado. So `devidas` olhava a marca, e um pedido
        manual junto com o laco rodava a mesma tarefa duas vezes ao mesmo tempo (29/12/2026).
        """
        agora = agora or datetime.now()
        with self._trava:
            if self._estado.get(tarefa.nome, {}).get("rodando"):
                return {"skipped": "running", "task": tarefa.nome}
            e = self._estado.setdefault(tarefa.nome, {})
            antes = {k: e[k] for k in ("rodando", "ancora") if k in e}
            e["rodando"] = True
            e["ancora"] = agora.isoformat(timespec="seconds")
            try:
                self._gravar()
            except BaseException:
                # A marca nao chegou ao disco e o executor nao vai rodar. Sem desfazer,
                # "rodando" ficava so na memoria e `devidas` pulava a tarefa ate o
                # daemon reiniciar; com a ancora de volta ela e devida no proximo ciclo.
                e.pop("rodando", None)
                e.pop("ancora", None)
                e.update(antes)
                raise
        t0 = time.monotonic()
        subindo: BaseException | None = None
        try:
            resultado = executor(dict(tarefa.argumentos))
            erro = None
        except Exception as ex:  # noqa: BLE001 - a agenda registra, nao propaga
            resultado = None
            erro = f"{type(ex).__name__}: {ex}"
            detalhe = traceback.format_exc(limit=3)
        except BaseException as ex:
            # SystemExit, KeyboardInterrupt, CancelledError: a agenda nao engole, mas fecha o estado
            # antes de deixar subir. Ate 22/12/2026 a excecao saia daqui sem passar pelo fechamento:
            # "rodando" ficava gravado e `devidas` pulava a tarefa ate o daemon reiniciar.
            resultado = None
            erro = f"{type(ex).__name__}: {ex}"
            detalhe = traceback.format_exc(limit=3)
            subindo = ex
        dur = round(time.monotonic() - t0, 2)
        with self._trava:
            e = self._estado.setdefault(tarefa.nome, {})
            e.pop("rodando", None)
            e["ultima_execucao"] = agora.isoformat(timespec="seconds")
            e["ultima_duracao_s"] = dur
            e["execucoes"] = int(e.get("execucoes", 0)) + 1
            if erro is None and isinstance(resultado, EmSegundoPlano):
                # So foi entregue a outra thread: quem diz ok ou erro e `concluir`, que pode ter vindo antes.
                e["ultimo_resultado"] = _resumo(dict(resultado))
                if e.get("concluida_da") != e["ancora"]:
                    e["ultimo_status"] = "em_segundo_plano"
            elif erro is None:
                e["ultimo_status"] = "ok"
                e["falhas_seguidas"] = 0
                e.pop("ultimo_erro", None)
                e.pop("ultimo_detalhe", None)
                e["ultimo_resultado"] = _resumo(resultado)
            else:
                e["ultimo_status"] = "erro"
                e["falhas_seguidas"] = int(e.get("falhas_seguidas", 0)) + 1
                e["ultimo_erro"] = erro
                e["ultimo_detalhe"] = detalhe
            try:
                self._gravar()
            except Exception as ex:
                if subindo is None:
                    raise
                # A gravacao que falha nao troca a excecao que esta subindo. Na memoria o estado
                # ja fechou, e a proxima gravacao leva tudo para o disco.
                subindo.add_note(f"agenda: estado de '{tarefa.nome}' nao gravado ({type(ex).__name__}: {ex})")
            if subindo is not None:
                raise subindo
            return dict(e)

    def destravar_orfas(self) -> list[str]:
        """Tarefa marcada como rodando quando o processo morreu nunca mais rodaria. Solta."""
        soltas = []
        with self._trava:
            for nome, e in self._estado.items():
                if e.pop("rodando", None):
                    e["ultimo_status"] = "interrompida"
                    soltas.append(nome)
            if soltas:
                self._gravar()
        return soltas


def _resumo(r: object, limite: int = 500) -> object:
    """O resultado cabe no estado se for pequeno; senao so o tamanho vai."""
    try:
        s = json.dumps(r, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        s = repr(r)
    return r if len(s) <= limite else {"resumo": s[:limite] + "...", "tamanho": len(s)}
