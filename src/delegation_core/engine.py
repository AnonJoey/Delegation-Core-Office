"""
engine.py — DelegationEngine: manages the llama.cpp subprocess and inference.

v0.2: budget_mode awareness — when cfg.is_cpu_budget, hard caps are applied to
max_tokens in invoke() so the server stays within the 120s MCP client timeout
on CPU-only hardware (field deployment A pattern).

v0.4: async inference via httpx.AsyncClient. Subprocess management (startup
health polling, _start) remains sync and runs in a thread executor when called
from async context. Per-task budgets apply in all modes; CPU mode applies
stricter caps on top.

v0.4: auto budget mode — calibrate() measures actual tok/sec at startup;
_compute_budgets() derives per-task caps that stay within mcp_timeout_sec
(default 60s) with a 0.70 safety factor. budget_mode = "auto" selects this path.
"""

import asyncio
import atexit
import json
import logging
import os
import platform
import shlex
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import requests

from . import gpu
from . import calibracao
from .arquivos_json import substituir
from .config import Config

logger = logging.getLogger("engine")


class EmptyAnswer(RuntimeError):
    """The model answered with no text at all.

    Its own type because it is the one failure at this seam that must NOT be
    retried: the server responded, in time, with an empty message. Same prompt,
    same budget, same empty answer three retries later.
    """


def _chamada_de_ferramenta(chamadas, limite: int = 120) -> str:
    """`nome(argumentos)` das chamadas de ferramenta de uma resposta, cortado em `limite`.

    Vazio quando nao veio chamada que o servidor tenha conseguido ler.
    """
    if not isinstance(chamadas, list):
        return ""
    partes = []
    for c in chamadas:
        if not isinstance(c, dict):
            continue
        f = c.get("function") if isinstance(c.get("function"), dict) else {}
        nome = str(f.get("name") or "?")
        args = f.get("arguments", "")
        if not isinstance(args, str):
            args = json.dumps(args, ensure_ascii=False)
        partes.append(f"{nome}({args})")
    texto = "; ".join(partes)
    return texto if len(texto) <= limite else texto[:limite - 3] + "..."


class ServidorTravado(RuntimeError):
    """O servidor do modelo aceitou o pedido e nao respondeu, nem a um pedido de 1 token.

    Tipo proprio porque quem processa uma fila (a digestao) tem que parar a fila
    inteira, e nao passar para o proximo item: o proximo esperaria o mesmo prazo
    no mesmo servidor parado.
    """


class FilaParada(ServidorTravado):
    """Nenhuma vaga da fila do modelo local abriu dentro do prazo de espera.

    Subclasse de `ServidorTravado` porque pede a mesma reacao de quem processa uma
    fila: parar, sem contar a falha contra o item da vez. O item seguinte esperaria
    o mesmo prazo na mesma fila.
    """


# Espera por uma vaga na fila do modelo local. Ate 22/12/2026 a espera nao tinha
# prazo nenhum: o prazo de leitura abaixo so comeca a contar depois que o pedido
# HTTP sai, e quem esta na fila ainda nao mandou pedido. Uma vaga que nao voltasse
# deixava todo o resto esperando para sempre, sem linha no log.
_FILA_ESPERA_S = 900.0       # padrao de `llama_queue_wait_sec`


# Prazo de leitura de um pedido ao modelo local. Era 3600 s fixo, por tentativa,
# com 3 tentativas: num Mac em 09 e 10/12/2026 o mlx_lm.server travou (aceitava
# conexao, /health 200, nenhuma resposta) e a digestao ficou 21 horas parada, uma
# hora por tentativa, segurando a fila do modelo para todas as outras ferramentas.
# O /health nao ve a trava: no mlx_lm.server 0.32.2 ele so confere se a thread de
# geracao esta viva.
_PRAZO_TETO_S = 3600.0       # o de antes; sem velocidade medida, nada muda
_PRAZO_PISO_S = 120.0
_PRAZO_FOLGA_S = 60.0
_PRAZO_FATOR = 3.0
_CHARS_POR_TOKEN = 3.0       # menos caracteres por token do que o real: mais tokens, mais prazo
_SONDA_TETO_S = 600.0

# Reinicio do servidor pelo proprio daemon, quando a sonda confirma a trava. So com
# `comando_reinicio_servidor` na config: o daemon nao sabe sozinho quem mantem o
# servidor (launchd, systemd, outro processo). No Mac de 11/12/2026 o servidor travou
# as 22h36, a digestao percebeu em 15 minutos, e ninguem reiniciou ate as 09h41:
# 11 horas paradas. O `launchctl kickstart -k` de la trouxe o servidor de volta, e
# um pedido de 5 tokens respondeu em 8 s.
_REINICIO_PRAZO_COMANDO_S = 120.0   # quanto o comando pode levar
_REINICIO_ESPERA_S = 300.0          # quanto esperar o servidor responder depois dele
_REINICIO_PASSO_S = 2.0             # entre uma sonda e outra enquanto ele sobe
_REINICIO_INTERVALO_S = 1800.0      # no maximo um reinicio a cada meia hora, no processo todo
_reinicio_trava = threading.Lock()
_ultimo_reinicio: float | None = None


def _prazo_de_leitura(tok_sec: float, tokens_resposta: int, chars_prompt: int) -> float:
    """Quanto esperar pela resposta de um pedido, a partir da velocidade medida.

    Conta o prompt como se cada token dele custasse o mesmo que um token gerado.
    Processar o prompt e sempre mais rapido que gerar, entao isto ja e um teto
    folgado; o fator 3 cobre a geracao mais lenta com contexto longo. Sem
    velocidade medida, o prazo de antes.
    """
    if not tok_sec or tok_sec <= 0:
        return _PRAZO_TETO_S
    tokens = chars_prompt / _CHARS_POR_TOKEN + max(0, tokens_resposta)
    prazo = _PRAZO_FOLGA_S + _PRAZO_FATOR * tokens / tok_sec
    return min(_PRAZO_TETO_S, max(_PRAZO_PISO_S, prazo))


# Velocidade medida de passagem, no primeiro pedido que serve de medida. `calibrate()` so roda
# na partida do servidor e so com budget_mode "auto" (cli.py): nos outros modos ninguem media, e
# o prazo de leitura ficava no teto para sempre. Numa instalacao com budget_mode "normal" e sem
# calibracao.json (22/12/2026) cada pedido tinha 3600 s de prazo, e um pedido sem resposta segurou
# a digestao por 54 minutos.
_MEDIDA_TOKENS_MIN = 64      # resposta menor que isto mede mais o prompt do que a geracao
_MEDIDA_TEMPO_MIN_S = 0.5    # o mesmo piso de `calibrate()`: tempo menor que isto e ruido


def _velocidade_do_pedido(dados: dict, decorrido_s: float) -> float:
    """Tokens por segundo de um pedido respondido, ou 0.0 se ele nao serve de medida.

    Prefere `timings.predicted_per_second`, que mede so a geracao (o servidor do llama.cpp o
    devolve). Sem ele, os tokens gerados sobre o tempo do pedido inteiro: esse tempo inclui o
    prompt, o numero sai menor que a velocidade de geracao e o prazo calculado dele sai mais
    longo, nunca mais curto.
    """
    if not isinstance(dados, dict):
        return 0.0
    try:
        tempos = dados.get("timings")
        if isinstance(tempos, dict) and int(tempos.get("predicted_n") or 0) >= _MEDIDA_TOKENS_MIN:
            por_segundo = float(tempos.get("predicted_per_second") or 0)
            if por_segundo > 0:
                return round(por_segundo, 2)
        uso = dados.get("usage")
        tokens = int(uso.get("completion_tokens") or 0) if isinstance(uso, dict) else 0
    except (TypeError, ValueError):
        return 0.0
    if tokens < _MEDIDA_TOKENS_MIN or decorrido_s <= 0:
        return 0.0
    return round(tokens / max(decorrido_s, _MEDIDA_TEMPO_MIN_S), 2)


def _medir_de_passagem(dados: dict, decorrido_s: float, tarefa: str) -> None:
    """Guarda a velocidade deste pedido como calibracao. So e chamada quando nao ha nenhuma."""
    try:
        velocidade = _velocidade_do_pedido(dados, decorrido_s)
        if velocidade <= 0:
            return
        calibracao.gravar(velocidade)
        logger.info("Measured %.2f tok/sec from a %s request (no calibration yet); "
                    "the read deadline of the next requests follows it", velocidade, tarefa)
    except Exception as e:  # noqa: BLE001 - medir nunca derruba um pedido que ja respondeu
        logger.debug("could not measure the model speed from a %s request: %s", tarefa, e)


# Normal-mode per-task token defaults
_TASK_BUDGETS: dict[str, int] = {
    "classify":       15,
    "compress":       400,
    "search_summary": 300,
    "synthesize":     2500,
    "summary":        200,
    "section_title":  20,
    # Tarefas de fundo (agenda noturna): pediam mais que o "default" e levavam
    # 512 calados. Medido em 27/09: o reduce da digestao pedia 1200.
    "digestao":       1200,
    "sonho":          400,
    "fatos":          1800,
    "resposta":       900,
    "default":        512,
}

# CPU mode applies these stricter caps instead
_CPU_TASK_BUDGETS: dict[str, int] = {
    "classify":       8,
    "compress":       200,
    "search_summary": 180,
    "synthesize":     2500,
    "summary":        200,
    "section_title":  20,
    # Tarefas de fundo (agenda noturna): pediam mais que o "default" e levavam
    # 512 calados. Medido em 27/09: o reduce da digestao pedia 1200.
    "digestao":       1200,
    "sonho":          400,
    "fatos":          1800,
    "resposta":       900,
    "default":        256,
}


def _compute_budgets(tok_sec: float, timeout_sec: int) -> dict[str, int]:
    """Compute per-task token caps from measured throughput and MCP timeout.

    Safety factor 0.70 keeps all tasks 30% inside the MCP timeout wall.
    Synthesis gets 1.5× headroom because it benefits most from longer output.
    """
    from math import floor
    ceiling = max(floor(timeout_sec * tok_sec * 0.70), 20)
    if ceiling < 50:
        import logging as _log
        _log.getLogger("engine").warning(
            "_compute_budgets: very low ceiling=%d (%.1f tok/sec × %ds × 0.70). "
            "Run 'delegation-core run --recalibrate' if this seems wrong.",
            ceiling, tok_sec, timeout_sec,
        )
    return {
        "classify":       min(15,   ceiling),
        "compress":       min(400,  ceiling),
        "search_summary": min(300,  ceiling),
        "synthesize":     min(2500, floor(ceiling * 1.5)),
        "summary":        min(200,  ceiling),
        "section_title":  min(20,   ceiling),
        "digestao":       min(1200, floor(ceiling * 1.5)),
        "sonho":          min(400,  ceiling),
        "fatos":          min(1800, floor(ceiling * 1.5)),
        "resposta":       min(900,  ceiling),
        "default":        min(512,  ceiling),
    }


#: Valores aceitos em `llama_device`.
LLAMA_DEVICES = ("auto", "gpu", "cpu")


def llama_device(cfg) -> str:
    """Onde o modelo local deve rodar. Valor desconhecido vira "auto" com aviso,
    em vez de levantar: um erro de digitacao nao pode deixar o motor sem subir."""
    escolha = (getattr(cfg, "llama_device", "auto") or "auto").strip().lower()
    if escolha not in LLAMA_DEVICES:
        logger.warning("llama_device=%r nao e um valor conhecido %s; usando auto",
                       getattr(cfg, "llama_device", None), list(LLAMA_DEVICES))
        return "auto"
    return escolha


def _llama_env(device: str) -> dict:
    """Ambiente do processo do modelo, conforme o dispositivo pedido.

    "cpu" esconde a placa so deste filho. Para "gpu" e "auto", um
    CUDA_VISIBLE_DEVICES vazio herdado do daemon sai: foi o que, em 26/09/2026,
    deixou o modelo em CPU a 5,5 tokens/s com a placa ociosa, porque um drop-in
    escondia a GPU do daemon inteiro para tirar o BGE de la.
    """
    env = dict(os.environ)
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    elif env.get("CUDA_VISIBLE_DEVICES") == "":
        del env["CUDA_VISIBLE_DEVICES"]
    return env


def _detached_popen_kwargs() -> dict:
    if platform.system() == "Windows":
        # CREATE_NO_WINDOW, nao DETACHED_PROCESS: desanexado, o servidor nao tem console e cada
        # programa de console que ele lancasse abriria uma janela visivel (24/11/2026).
        return {"creationflags": 0x08000000 | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


# ── local-model queue ────────────────────────────────────────────────────────
#
# Process-global on purpose. llama.cpp is ONE server process shared by everything
# in here, while DelegationEngine gets instantiated more than once (server.py
# builds one, cli.py builds its own). A per-instance gate would let those two
# stampede the same model, which is the exact thing this exists to stop.
#
# Why a threading.Semaphore and not asyncio.Semaphore: this process runs several
# event loops. jobs.submit() calls asyncio.run() inside a daemon thread — the
# comment at server.py's _run_bg spells that out — so an asyncio primitive
# created on the main loop and awaited from a job's loop raises "attached to a
# different loop". A threading semaphore is loop-agnostic; the wait is handed to
# an executor thread so no event loop is ever blocked while queueing.
_model_gate: threading.Semaphore | None = None
_model_gate_lock = threading.Lock()
_queue_waiting = 0          # callers parked in the queue, not yet running
_queue_running = 0          # callers currently talking to llama.cpp
_queue_counters_lock = threading.Lock()
#: De quanto em quanto a espera pela vaga confere se quem pediu desistiu.
_FILA_PASSO_S = 0.5


def _gate(concurrency: int) -> threading.Semaphore:
    """Return the process-wide gate, sized by the first caller to need it."""
    global _model_gate
    if _model_gate is None:
        with _model_gate_lock:
            if _model_gate is None:
                _model_gate = threading.Semaphore(max(1, concurrency))
                logger.info("Local-model queue armed at concurrency=%d", max(1, concurrency))
    return _model_gate


class _Espera:
    """O que a corrotina que espera a vaga e a thread do executor combinam entre si."""

    __slots__ = ("trava", "desistiu", "pegou")

    def __init__(self) -> None:
        self.trava = threading.Lock()
        self.desistiu = False
        self.pegou = False


def _esperar_vaga(gate: threading.Semaphore, prazo_s: float, espera: _Espera) -> bool:
    """Roda numa thread do executor: pega uma vaga em ate `prazo_s`, ou devolve False.

    Em passos curtos, para ver que a corrotina desistiu (foi cancelada). Com um
    `gate.acquire()` so, sem prazo, a thread de uma espera cancelada seguia viva,
    pegava a vaga quando ela abrisse e ninguem a devolvia: uma vaga a menos ate o
    processo reiniciar (reproduzido em tests/test_fila_do_modelo_prazo.py).
    """
    fim = time.monotonic() + prazo_s
    while True:
        with espera.trava:
            if espera.desistiu:
                return False
        resto = fim - time.monotonic()
        if resto <= 0:
            return False
        if gate.acquire(timeout=min(resto, _FILA_PASSO_S)):
            with espera.trava:
                if espera.desistiu:
                    gate.release()
                    return False
                espera.pegou = True
            return True


def _prazo_da_fila(cfg) -> float:
    try:
        prazo = float(getattr(cfg, "llama_queue_wait_sec", _FILA_ESPERA_S))
    except (TypeError, ValueError):
        return _FILA_ESPERA_S
    return prazo if prazo > 0 else _FILA_ESPERA_S


def queue_stats() -> dict:
    """Snapshot of the local-model queue, for heartbeat()/dashboards."""
    with _queue_counters_lock:
        return {"waiting": _queue_waiting, "running": _queue_running}


# As esperas que estouraram o prazo da fila, neste processo. `FilaParada` chega a quem fez o pedido
# e ao log; o vigia le daqui para abrir alerta (vigia.py, regra `fila_do_modelo_parada`).
_fila_parada: dict = {"vezes": 0}


def _anotar_fila_parada(prazo_s: float, rodando: int, esperando: int, tarefa: str) -> None:
    with _queue_counters_lock:
        _fila_parada.update(vezes=int(_fila_parada.get("vezes") or 0) + 1, ultima=time.time(),
                            prazo_s=prazo_s, rodando=rodando, esperando=esperando, tarefa=tarefa)


def fila_parada() -> dict:
    """Quantas esperas estouraram o prazo da fila desde a partida, e os dados da ultima."""
    with _queue_counters_lock:
        return dict(_fila_parada)


def _reset_queue_for_tests() -> None:
    """Drop the gate so a test can re-arm it at a different concurrency."""
    global _model_gate, _queue_waiting, _queue_running
    with _model_gate_lock:
        _model_gate = None
    with _queue_counters_lock:
        _queue_waiting = 0
        _queue_running = 0
        _fila_parada.clear()
        _fila_parada["vezes"] = 0


#: Quanto um servidor vivo pode levar carregando o modelo antes de ser tido como travado.
_TETO_DA_CARGA_S = 1800


class DelegationEngine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._proc: subprocess.Popen | None = None
        self._we_started_it = False
        self._log_fh = None
        self._start_lock = threading.Lock()
        self._http: httpx.AsyncClient | None = None
        # De que laco de eventos e o `_http`, e os clientes dos outros lacos que usam este
        # motor ao mesmo tempo. Ver `_async_client`.
        self._http_laco: asyncio.AbstractEventLoop | None = None
        self._http_de_outros: dict[int, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
        self._http_trava = threading.Lock()
        self._subiu_em = 0.0  # quando o servidor que este motor iniciou subiu
        atexit.register(self._shutdown)
        # The arbiter evicts BGE before this engine spawns llama.cpp, and needs
        # a handle to do it through. Weakref-held, so registering does not keep
        # a throwaway engine alive.
        gpu.register_llama_owner(self)

    # ── async HTTP client ─────────────────────────────────────────────────────

    @staticmethod
    def _novo_cliente() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            limits=httpx.Limits(max_connections=5, max_keepalive_connections=3),
            timeout=httpx.Timeout(3600.0, connect=10.0),
            trust_env=False,
        )

    @staticmethod
    def _laco_atual() -> asyncio.AbstractEventLoop | None:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None

    def _principal_e_de(self, laco: asyncio.AbstractEventLoop | None) -> bool:
        """Se `laco` pode usar (e fechar) o `_http`: quando ele nao esta em uso por OUTRO laco rodando."""
        dono = self._http_laco
        return dono is None or dono is laco or not dono.is_running()

    @property
    def _async_client(self) -> httpx.AsyncClient:
        """O cliente HTTP deste motor para o laco de eventos que esta rodando.

        Um cliente por laco. O `perguntar_local` usa um motor so por porta, e cada
        chamada dele roda num `asyncio.run` proprio, na thread de quem chamou
        (digestao, fatos, sonho, resposta). Com `llama_queue_concurrency` maior
        que 1 duas threads usavam o mesmo cliente ao mesmo tempo, e a que
        terminava primeiro o fechava (`aclose`) com o pedido da outra em voo: o
        laco da outra nunca era avisado e so voltava no prazo de leitura. Uma
        digestao ficou 54 minutos assim num pedido que o modelo respondeu em 2 s
        (22/12/2026), com o prazo de 3600 s de quem nao tem a velocidade medida (reproduzido em tests/test_motor_um_cliente_por_laco.py).

        Fora de um laco, e em uso sequencial (um `asyncio.run` depois do outro),
        o cliente e o mesmo de antes: o `_http`.

        Um laco tem um cliente so, do primeiro pedido ate o `aclose`. O que ganhou
        cliente proprio fica com ele mesmo depois que o dono do `_http` sai: se
        passasse para o `_http`, ficava com dois, o `aclose` so fechava o proprio
        e o `_http` sobrava aberto, preso a um laco fechado. A chamada seguinte
        herdava esse cliente e a sonda de saude dela falhava com "Event loop is
        closed" (reproduzido no mesmo arquivo de teste).
        """
        laco = self._laco_atual()
        with self._http_trava:
            for chave, (outro, cliente) in list(self._http_de_outros.items()):
                if cliente.is_closed or outro.is_closed():
                    del self._http_de_outros[chave]
            par = self._http_de_outros.get(id(laco))
            if par is not None and par[0] is laco:
                return par[1]
            if laco is None or self._principal_e_de(laco):
                if self._http is None or self._http.is_closed:
                    self._http = self._novo_cliente()
                if laco is not None:
                    self._http_laco = laco
                return self._http
            # O `_http` esta em uso por outro laco, que esta rodando: este ganha o seu.
            par = (laco, self._novo_cliente())
            self._http_de_outros[id(laco)] = par
            return par[1]

    async def aclose(self) -> None:
        """Fecha o cliente do laco que esta rodando, e so ele: o de outro laco tem pedido em voo."""
        laco = self._laco_atual()
        with self._http_trava:
            par = self._http_de_outros.get(id(laco))
            if par is not None and par[0] is laco:
                del self._http_de_outros[id(laco)]
                cliente = par[1]
            elif self._principal_e_de(laco):
                # O `_http` sai do motor aqui, sob a trava: entre soltar a trava e o `aclose` marcar o
                # cliente como fechado, outro laco que pedisse o cliente recebia este.
                cliente, self._http, self._http_laco = self._http, None, None
            else:
                cliente = None
        if cliente is not None and not cliente.is_closed:
            await cliente.aclose()

    async def __aenter__(self) -> "DelegationEngine":
        return self

    async def __aexit__(self, *_) -> None:
        await self.aclose()

    # ── public ───────────────────────────────────────────────────────────────

    async def ensure_running(self, force: bool = False) -> bool:
        # force=True is the local task line (localworker.py): work an agent
        # queued *for the local model*, which must run even in agent mode. Every
        # other caller keeps the old behaviour, so nothing the daemon starts by
        # itself can wake llama.cpp.
        if self.cfg.is_agent_mode and not force:
            return False   # no local model to run in agent mode
        if await self.check_health(force=force):
            return True
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._start_locked)

    def pode_subir(self) -> bool:
        """True quando `_start` teria o que lancar: o binario existe e, fora do MLX,
        o arquivo do modelo tambem. As mesmas duas condicoes que `_start` confere,
        sem lancar nada: o heartbeat usa isto para separar "modelo dormindo, sobe
        no primeiro uso" de "nao ha modelo para subir"."""
        if not (self.cfg.llama_binary or "").strip():
            return False
        try:
            if not Path(self.cfg.llama_binary).expanduser().is_file():
                return False
            if getattr(self.cfg, "motor_e_mlx", False):
                return bool((self.cfg.llama_model or "").strip())
            return bool((self.cfg.llama_model or "").strip()) and Path(self.cfg.llama_model).expanduser().is_file()
        except OSError:
            return False

    async def check_health(self, force: bool = False) -> bool:
        if self.cfg.is_agent_mode and not force:
            return False   # nothing to health-check; generation is delegated
        try:
            r = await self._async_client.get(f"{self.cfg.llama_url}/health", timeout=3.0)
            return r.status_code == 200
        except Exception:
            return False

    def budget(self, task: str, requested: int = 0) -> int:
        """Return effective max_tokens for a task, respecting budget_mode.

        auto   mode: caps derived from calibrated tok_sec + mcp_timeout_sec.
        cpu    mode: stricter fixed caps from _CPU_TASK_BUDGETS.
        normal mode: per-task defaults from _TASK_BUDGETS.
        If requested > 0: min(requested, effective cap).
        """
        medido = calibracao.ler(self.cfg.tok_sec)
        if self.cfg.budget_mode == "auto" and medido > 0:
            budgets = _compute_budgets(medido, self.cfg.mcp_timeout_sec)
        elif self.cfg.is_cpu_budget:
            budgets = _CPU_TASK_BUDGETS
        else:
            budgets = _TASK_BUDGETS
        cap = budgets.get(task, budgets.get("default", 512))
        return min(requested, cap) if requested else cap

    async def calibrate(self) -> float:
        """Measure actual tok/sec from a direct API call that reads completion_tokens.

        Using invoke() would discard usage stats. We call the endpoint directly so we
        can read r.json()["usage"]["completion_tokens"] and avoid dividing by a fixed
        target that the model may not reach (EOS fires early at ~15-20 tokens for
        "count to ten", causing a ~2× overestimate when target_tokens=40 is used).
        """
        await self.ensure_running()
        payload = {
            "model": getattr(self.cfg, "modelo_no_pedido", "local"),
            "messages": [{"role": "user", "content": "Write the numbers one to twenty, one per line."}],
            "max_tokens": 100,
            "temperature": 0.0,
        }
        # Calibrate in the SAME regime inference runs in, or the number it
        # produces describes a different machine than the one that will serve
        # the requests. With thinking on, a reasoning model spends most of its
        # completion tokens on a channel the caller never receives, so the
        # per-task caps _compute_budgets derives from this measurement are caps
        # on thought rather than on answer — and every task truncates.
        if not getattr(self.cfg, "llama_enable_thinking", False):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        start = time.monotonic()
        r = await self._async_client.post(
            f"{self.cfg.llama_url}/v1/chat/completions",
            json=payload,
        )
        elapsed = max(time.monotonic() - start, 0.5)
        # Uma resposta de erro virava 5 tokens em 0,5 s, e essa velocidade inventada passava a limitar todo orcamento.
        if r.status_code >= 400:
            raise RuntimeError(f"the model server answered the calibration request with HTTP {r.status_code}")
        data = r.json()
        actual_tokens = (data.get("usage") or {}).get("completion_tokens") or 0
        if actual_tokens <= 0:
            content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if not content:
                raise RuntimeError("the local model answered the calibration request with no tokens; nothing was recorded")
            actual_tokens = max(len(content) // 4, 5)
        tok_sec = round(actual_tokens / elapsed, 2)
        # A medicao vai para o arquivo dela e NAO para o config. `Config.save()`
        # grava o arquivo inteiro a partir do objeto em memoria deste processo,
        # entao calibrar aqui revertia qualquer ajuste feito no dashboard depois
        # que este engine carregou o config. Ver calibracao.py.
        calibracao.gravar(tok_sec)
        logger.info("Calibrated: %.2f tok/sec (%.1fs for %d actual tokens)", tok_sec, elapsed, actual_tokens)
        return tok_sec

    async def invoke(
        self,
        prompt: str,
        system: str = "",
        max_tokens: int = 0,
        temperature: float = 0.4,
        task: str = "default",
        max_retries: int = 3,
        retry_delay: int = 20,
        force_local: bool = False,
        fallback_payload: str = "",
    ) -> str:
        """Async call to llama.cpp /v1/chat/completions. task selects budget cap.

        force_local bypasses the agent-mode short-circuit below. It exists for
        the local task line: a task an agent explicitly queued for the local
        model, where returning an extractive summary instead of running it would
        answer a different question than the one asked.

        fallback_payload is what to return INSTEAD of running the model when the
        short-circuit fires. Pass it. The heuristic underneath guesses where the
        instruction ends by splitting on the first blank line, and that guess was
        wrong for four of its five callers: measured on 2026-09-04, three notes
        in this user's vault held prompt text where their content should be, two
        of them flagged `prompt_leak` by a detector that saw the symptom and
        never named the cause. See `_extractive_fallback`.
        """
        # v5.1 agent mode: no local model. Interactive tools branch to hand raw
        # context to the calling Claude before reaching invoke(); the callers
        # that DO reach here are background/no-agent pipelines (classify,
        # synthesize, heal) which cannot call back into the agent. Give them a
        # deterministic extractive reduction so maintenance never hangs on a
        # model that isn't there.
        if self.cfg.is_agent_mode and not force_local:
            return self._extractive_fallback(
                prompt, self.budget(task, max_tokens),
                payload=fallback_payload, task=task)

        # Everything past here talks to the one local model, so it queues. The
        # gate is taken before ensure_running() deliberately: starting llama.cpp
        # is itself the heaviest thing that can happen here, and letting four
        # callers discover a cold model simultaneously is how you get four
        # startup attempts racing for the same port.
        async with self._queued(task):
            return await self._invoke_now(
                prompt, system, max_tokens, temperature, task, max_retries,
                retry_delay, force_local=force_local,
            )

    @asynccontextmanager
    async def _queued(self, tarefa: str = ""):
        """Hold the process-wide local-model gate for the duration of the block.

        `tarefa` so entra no registro de uma espera estourada (`fila_parada`).
        """
        global _queue_waiting, _queue_running
        gate = _gate(self.cfg.llama_queue_concurrency)

        # Fast path: gate free, no executor hop, no measurable overhead.
        if not gate.acquire(blocking=False):
            prazo = _prazo_da_fila(self.cfg)
            espera = _Espera()
            with _queue_counters_lock:
                _queue_waiting += 1
            waited_from = time.time()
            try:
                loop = asyncio.get_running_loop()
                try:
                    pegou = await loop.run_in_executor(None, _esperar_vaga, gate, prazo, espera)
                except BaseException:
                    # Cancelada (o cliente desistiu do pedido, o laco fechou). A thread do executor
                    # nao e cancelavel: ou ela ve `desistiu` e sai sem a vaga, ou ja a pegou e o
                    # resultado dela se perdeu no cancelamento; nesse caso quem devolve e esta ponta.
                    with espera.trava:
                        espera.desistiu = True
                        if espera.pegou:
                            gate.release()
                    raise
            finally:
                with _queue_counters_lock:
                    _queue_waiting -= 1
            if not pegou:
                stats = queue_stats()
                logger.warning("No slot in the local-model queue after %.0fs (%d running, %d still waiting)",
                               prazo, stats["running"], stats["waiting"])
                _anotar_fila_parada(prazo, stats["running"], stats["waiting"], tarefa)
                raise FilaParada(
                    f"the local model queue did not move: no slot opened in {prazo:.0f}s "
                    f"({stats['running']} request(s) running, {stats['waiting']} other(s) waiting). "
                    "A request that never returns holds its slot; restart the daemon if this repeats, "
                    "and see llama_queue_wait_sec and llama_queue_concurrency in config.json.")
            logger.info("Waited %.1fs in the local-model queue", time.time() - waited_from)

        with _queue_counters_lock:
            _queue_running += 1
        try:
            yield
        finally:
            with _queue_counters_lock:
                _queue_running -= 1
            gate.release()

    async def _invoke_now(
        self,
        prompt: str,
        system: str = "",
        max_tokens: int = 0,
        temperature: float = 0.4,
        task: str = "default",
        max_retries: int = 3,
        retry_delay: int = 20,
        force_local: bool = False,
    ) -> str:
        """invoke()'s body, run with the local-model gate already held.

        Sem `fallback_payload`: quem chega aqui vai falar com o modelo de
        verdade, e o parametro so existe para o curto-circuito de modo agente,
        que acontece antes.
        """
        if not await self.ensure_running(force=force_local):
            raise RuntimeError(
                f"the local model server ({'mlx_lm.server' if getattr(self.cfg, 'motor_e_mlx', False) else 'llama.cpp'}) "
                "could not be reached or started. "
                "Check motor_local, llama_binary and llama_model in ~/.delegation_core/config.json"
            )

        effective_tokens = self.budget(task, max_tokens)
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": getattr(self.cfg, "modelo_no_pedido", "local"),
            "messages": messages,
            "max_tokens": effective_tokens,
            "temperature": temperature,
        }
        # A reasoning model splits its output in two: `reasoning_content` for
        # the private thought channel, `content` for the answer. The budget is
        # spent on the first before a single token of the second is written, so
        # a long prompt with a bounded budget returns HTTP 200, finish_reason
        # "length", and an EMPTY answer. Nothing in the response says the model
        # ran out; the caller just gets "".
        #
        # `chat_template_kwargs.enable_thinking` is the server-side off switch
        # and it is honoured by llama.cpp's OpenAI endpoint. Note that
        # `reasoning_format: "none"` is NOT the same thing and is not a
        # substitute: measured here, it leaves thinking on and dumps the raw
        # `<|channel>thought` text into `content` instead.
        if not getattr(self.cfg, "llama_enable_thinking", False):
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        medido = calibracao.ler(self.cfg.tok_sec)
        prazo = _prazo_de_leitura(medido, effective_tokens, len(prompt) + len(system))
        prazo_da_vez = prazo
        limite = max_retries
        attempt = 0
        while attempt < limite:
            attempt += 1
            try:
                inicio = time.monotonic()
                r = await self._async_client.post(
                    f"{self.cfg.llama_url}/v1/chat/completions",
                    json=payload,
                    timeout=httpx.Timeout(prazo_da_vez, connect=10.0),
                )
                if r.status_code == 200:
                    dados = r.json()
                    resposta = self._answer_of(dados)
                    if medido <= 0:
                        # so depois de `_answer_of`: resposta vazia ou recusada nao e medida
                        _medir_de_passagem(dados, time.monotonic() - inicio, task)
                    return resposta
                if r.status_code in (503, 429):
                    logger.warning("llama.cpp busy (%s). Retry %d/%d", r.status_code, attempt, limite)
                    await asyncio.sleep(retry_delay)
                    continue
                r.raise_for_status()
            except httpx.TimeoutException:
                logger.warning("Inference timeout after %.0fs. Retry %d/%d",
                               prazo_da_vez, attempt, limite)
                sonda = min(prazo, _SONDA_TETO_S)
                if not await self._servidor_responde(sonda):
                    travado = (f"the local model server is stuck: no answer to a {task!r} request "
                               f"in {prazo_da_vez:.0f}s, nor to a 1-token test request in {sonda:.0f}s.")
                    reinicio = await self._reiniciar_servidor()
                    if reinicio is None:
                        raise ServidorTravado(
                            travado + " Restart the server (an mlx_lm.server kept by launchd: "
                            "launchctl kickstart -k gui/$(id -u)/<its label>), or set "
                            "comando_reinicio_servidor in config.json to let the daemon do it."
                        )
                    if reinicio:
                        raise ServidorTravado(travado + " " + reinicio)
                    # Voltou: o mesmo pedido de novo, com o prazo calculado, e pelo menos mais uma
                    # tentativa, mesmo que esta fosse a ultima.
                    prazo_da_vez = prazo
                    limite = max(limite, attempt + 1)
                    continue
                # Vivo e so lento: as proximas tentativas esperam como antes.
                prazo_da_vez = _PRAZO_TETO_S
                await asyncio.sleep(retry_delay)
            except EmptyAnswer:
                # Not transient. The server answered, in time, with nothing —
                # the same prompt and the same budget will answer with nothing
                # again. Retrying it burns three retry_delays (60s at the
                # default) and then reports "Delegation failed after 3
                # attempts", which buries the one sentence that says what
                # actually happened. Raise it as it is.
                raise
            except Exception as e:
                if attempt >= limite:
                    raise RuntimeError(f"Delegation failed after {limite} attempts: {e}") from e
                await asyncio.sleep(retry_delay)

        raise RuntimeError("Exhausted retries without success.")

    async def _reiniciar_servidor(self) -> str | None:
        """Roda `comando_reinicio_servidor` e espera o servidor responder a uma sonda de 1 token.

        None: nao ha comando na config. "": o servidor voltou. Outro texto: por que nao voltou,
        em ingles, para a mensagem do ServidorTravado. O comando roda sem shell, como lista.
        """
        global _ultimo_reinicio
        bruto = getattr(self.cfg, "comando_reinicio_servidor", None) or []
        if isinstance(bruto, str):
            bruto = shlex.split(bruto)  # escrito como uma linha so na config: vira a lista que seria
        cmd = [str(c) for c in bruto if str(c).strip()]
        if not cmd:
            return None
        with _reinicio_trava:
            agora = time.monotonic()
            if _ultimo_reinicio is not None and agora - _ultimo_reinicio < _REINICIO_INTERVALO_S:
                return (f"The daemon restarted it {agora - _ultimo_reinicio:.0f}s ago and restarts it at most "
                        f"once every {_REINICIO_INTERVALO_S:.0f}s.")
            _ultimo_reinicio = agora
        logger.warning("local model server stuck: running comando_reinicio_servidor: %s", " ".join(cmd))
        try:
            r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", timeout=_REINICIO_PRAZO_COMANDO_S)
        except (OSError, subprocess.SubprocessError) as e:
            return f"The restart command failed: {e}"
        if r.returncode != 0:
            saida = ((r.stderr or "") + (r.stdout or "")).strip()[:200]
            return f"The restart command exited with {r.returncode}: {saida}"
        fim = time.monotonic() + _REINICIO_ESPERA_S
        while (restante := fim - time.monotonic()) > 0:
            if await self._servidor_responde(min(restante, _SONDA_TETO_S)):
                logger.warning("local model server answered after the restart")
                return ""
            await asyncio.sleep(_REINICIO_PASSO_S)
        return f"After the restart command, the server did not answer within {_REINICIO_ESPERA_S:.0f}s."

    async def _servidor_responde(self, prazo: float) -> bool:
        """Um pedido de 1 token: qualquer resposta HTTP quer dizer que o servidor anda.

        Roda depois de um pedido que estourou o prazo, para separar "lento" de
        "parado". O mlx_lm.server junta pedidos num lote, entao a sonda nao espera
        o pedido abandonado terminar; mesmo num servidor de uma vaga, `prazo` e o
        tempo que um pedido inteiro deveria levar.
        """
        corpo = {
            "model": getattr(self.cfg, "modelo_no_pedido", "local"),
            "messages": [{"role": "user", "content": "ok"}],
            "max_tokens": 1,
            "temperature": 0.0,
        }
        if not getattr(self.cfg, "llama_enable_thinking", False):
            corpo["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            await self._async_client.post(
                f"{self.cfg.llama_url}/v1/chat/completions", json=corpo,
                timeout=httpx.Timeout(prazo, connect=10.0),
            )
            return True
        except httpx.HTTPError:
            return False

    # ── private ──────────────────────────────────────────────────────────────

    @staticmethod
    def _answer_of(data: dict) -> str:
        """The model's answer, and never a silent empty string.

        Four things go wrong at this seam and all four look like success:

        1. `content` is absent, because a reasoning model wrote only into
           `reasoning_content` before the budget ran out;
        2. `content` is JSON `null` rather than a string, which used to return
           `None` from a function annotated `-> str` and blow up at the caller
           instead of here;
        3. the answer is whitespace;
        4. the model wrote a tool call nobody offered, and the server moved it
           out of `content` (the error then names the call).

        Falling back to `reasoning_content` is deliberate: a truncated thought
        is worth more to the caller than nothing at all, and it makes the
        failure visible in the result instead of invisible in its absence. If
        both are empty the response carried no answer, and that is an error the
        caller must be told about rather than a task that quietly succeeded.
        """
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"llama.cpp returned no choices: {e}") from e

        content = (message.get("content") or "").strip()
        if content:
            return content

        reasoning = (message.get("reasoning_content") or "").strip()
        if reasoning:
            finish = (data.get("choices") or [{}])[0].get("finish_reason", "")
            logger.warning(
                "Model wrote only into reasoning_content (finish_reason=%s) — "
                "returning the thought channel. Raise max_tokens or keep "
                "llama_enable_thinking off.", finish,
            )
            return reasoning

        usage = data.get("usage") or {}
        finish = (data.get("choices") or [{}])[0].get("finish_reason")
        tokens = usage.get("completion_tokens")
        # Nenhum pedido daqui oferece ferramenta, mas o mlx_lm.server (0.32.2,
        # make_text_state_machine) passa para `tool_calls` tudo o que o modelo
        # escreve depois do marcador de chamada sempre que o tokenizador conhece
        # chamada de ferramenta, com ou sem `tools` no pedido. O texto some de
        # `content`, e a mensagem antiga culpava o raciocinio. Medido num Mac em
        # 10/12/2026: 22 falhas da digestao com finish_reason='tool_calls' e
        # completion_tokens de 39 a 254, todas descritas como orcamento gasto no
        # raciocinio. O nome da chamada vem antes de tudo porque a digestao
        # guarda so os 200 primeiros caracteres do erro.
        chamada = _chamada_de_ferramenta(message.get("tool_calls"))
        if chamada:
            raise EmptyAnswer(
                f"the local model answered with a tool call instead of text: {chamada} "
                f"(finish_reason={finish!r}, completion_tokens={tokens}). "
                "No tool was offered; the server moved everything the model wrote "
                "after its tool-call marker into tool_calls."
            )
        if finish == "tool_calls":
            raise EmptyAnswer(
                "the local model began its answer with a tool call the server could "
                f"not read, and the server dropped it (finish_reason={finish!r}, "
                f"completion_tokens={tokens}). No tool was offered. mlx_lm.server "
                "logs this as 'Failed to parse tool call'."
            )
        raise EmptyAnswer(
            "llama.cpp answered with an empty message "
            f"(finish_reason={finish!r}, "
            f"completion_tokens={tokens}). "
            "The budget was most likely spent on the reasoning channel."
        )


    @staticmethod
    def _extractive_fallback(prompt: str, max_tokens: int, payload: str = "",
                             task: str = "") -> str:
        """Deterministic, zero-compute stand-in used in agent mode for background
        callers that can't delegate to the agent.

        `payload` is the caller saying what its actual content is. That is the
        supported path, and the only one that cannot leak instructions.

        WHAT THIS USED TO DO, and why it is now the last resort. The rule was
        "callers format prompts as `<instruction>\\n\\n<raw payload>`, so drop the
        leading instruction line". Checked against every caller in this package:

            synthesizer   has blank lines, but the source text is at the END of
                          the template; cutting at the FIRST one cuts between two
                          instructions and returns the second one
            organizer._write_summary   no blank line at all: the whole prompt
                          comes back
            organizer._upgrade_one     no blank line, and the order is inverted
                          (content first, instruction second)
            classifier    matches the rule, and is also the one caller that
                          validates the answer, so it was never harmed
            localworker   passes force_local=True and never arrives here

        Measured on the user's vault on 2026-09-04: 8.596 notes scanned, THREE
        holding prompt text as their body. Two begin with "OUTPUT: Markdown only.
        No preamble..." — byte for byte the second paragraph of the synthesis
        template, i.e. exactly what survives the cut. Two of the three carry
        `quality_issues: ["prompt_leak"]`, so a detector downstream had been
        seeing the symptom without anyone tracing it here.

        A caller that passes nothing still gets the old behaviour, and now a
        warning naming its `task`: forgetting should be loud, not a prompt
        quietly filed as a note.
        """
        char_cap = max(200, int(max_tokens) * 4)
        if payload:
            return payload.strip()[:char_cap]

        logger.warning(
            "agent-mode fallback for task %r has no fallback_payload; guessing "
            "where the instruction ends. This is how prompt text reaches the "
            "vault as content.", task or "default")
        guess = prompt.strip()
        if "\n\n" in guess:
            tail = guess.split("\n\n", 1)[1].strip()
            guess = tail or guess
        return guess[:char_cap]

    def _is_healthy(self) -> bool:
        """Sync health check used during subprocess startup polling."""
        try:
            r = requests.get(f"{self.cfg.llama_url}/health", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def _start_locked(self) -> bool:
        with self._start_lock:
            if self._is_healthy():
                return True
            if self._we_started_it and self._proc is not None and self._proc.poll() is None:
                # O da partida anterior ainda carrega o modelo. Subir outro perdia a referencia a ele, e os dois ficavam
                # de pe depois do daemon sair (30/12/2026). Espera de novo pelo mesmo: encerrar um que so e lento faria a
                # carga recomecar do zero a cada chamada. So o que passou do teto e tido como travado.
                if self._aguardar("local model server", 45):
                    return True
                if self._proc is not None and time.monotonic() - self._subiu_em > _TETO_DA_CARGA_S:
                    logger.error("local model server still not healthy after %ds; stopped", _TETO_DA_CARGA_S)
                    self._shutdown()
                return False
            self._subiu_em = time.monotonic()
            return self._start()

    def _aguardar(self, nome: str, voltas: int) -> bool:
        """Espera o servidor que este motor subiu responder. O que nao responde no prazo segue de pe."""
        for i in range(voltas):
            time.sleep(2)
            if self._is_healthy():
                logger.info("%s ready after %ds", nome, (i + 1) * 2)
                return True
            if self._proc.poll() is not None:
                logger.error("%s exited prematurely: check %s", nome, self.cfg.llama_log_path)
                self._shutdown()  # fecha o log
                return False
        logger.error("%s did not become healthy within %ds; the next call waits for it again", nome, voltas * 2)
        return False

    def _start(self) -> bool:
        from pathlib import Path

        binary = Path(self.cfg.llama_binary).expanduser()
        model = Path(self.cfg.llama_model).expanduser()

        if not binary.exists():
            logger.error("local model server binary not found: %s", binary)
            return False
        if getattr(self.cfg, "motor_e_mlx", False):
            return self._start_mlx(binary)
        if not model.exists():
            logger.error("Model file not found: %s", model)
            return False

        cmd = [
            str(binary),
            "--model", str(model),
            "--port", str(self.cfg.llama_port),
            "--ctx-size", str(self.cfg.llama_ctx),
        ]
        # llama_ngl <= 0 means "let llama.cpp fit the layers to whatever is
        # free". Passing the flag at all disables that fitting: with
        # --n-gpu-layers 999 the loader logs "n_gpu_layers already set by user
        # to 999, abort" and then dies at cudaMalloc, which is precisely the
        # failure on a card that another process is sharing. An explicit
        # positive value is still honoured for anyone who wants to pin it.
        device = llama_device(self.cfg)
        if device == "cpu":
            cmd += ["--n-gpu-layers", "0"]
        elif self.cfg.llama_ngl > 0:
            cmd += ["--n-gpu-layers", str(self.cfg.llama_ngl)]
        # Flash attention plus an 8-bit KV cache. Measured on the 16 GB board
        # this runs on: with an f16 KV cache the weights fit and the load then
        # failed 132 MiB short on the compute buffer, so this is the margin
        # between loading and not loading, not a tuning preference.
        cmd += ["-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0"]
        slots = int(getattr(self.cfg, "llama_parallel", 1) or 1)
        if slots > 1:
            cmd += ["--parallel", str(slots)]
        logger.info("Starting llama.cpp: %s", " ".join(cmd))

        # Take the card before spawning. BGE and a 12B model do not both fit,
        # and the eviction has to happen before Popen rather than after a
        # failed load: llama.cpp does not retry, it exits.
        # So quem vai para a placa pede a placa: um modelo em CPU nao tem por
        # que despejar o BGE.
        if device != "cpu":
            gpu.take("llama")

        try:
            # llama.cpp's stdout/stderr are redirected straight into this file
            # for the process's whole lifetime — a plain "a" open with no
            # rotation grows unbounded across restarts (observed at ~490KB
            # after normal use on one dev machine, and this runs as a
            # long-lived autostart service). subprocess needs a real fd, not
            # a logging.Handler, so rotate by size at each startup instead:
            # good enough since growth only matters over the many restarts a
            # persistent service accumulates, not within a single run.
            _MAX_LLAMA_LOG_BYTES = 10 * 1024 * 1024
            log_path = self.cfg.llama_log_path
            # The handle from the previous start is closed before rotating: on Windows the
            # process holding its own log blocked the replace (review of fork PR 314).
            if self._log_fh:
                self._log_fh.close()
                self._log_fh = None
            if log_path.exists() and log_path.stat().st_size > _MAX_LLAMA_LOG_BYTES:
                # os.rename on Windows refuses an existing destination; the replace writes over the
                # old .1 and retries while a reader holds either file. If it is still denied,
                # llama.cpp starts appending to the big log: rotating it is not worth leaving the
                # local model out.
                try:
                    substituir(log_path, log_path.with_suffix(log_path.suffix + ".1"))
                except OSError as e:
                    logger.warning("llama.cpp log not rotated (%s); appending to %s", e, log_path)
            # Endurecimento e nao defeito: o objeto vai para Popen(stdout=...),
            # que usa o fd cru, entao o llama.cpp escreve os proprios bytes.
            # Explicito para que uma escrita futura em Python por aqui nao herde
            # o encoding do locale.
            self._log_fh = open(log_path, "a", encoding="utf-8")
            self._proc = subprocess.Popen(
                cmd,
                stdout=self._log_fh,
                stderr=self._log_fh,
                env=_llama_env(device),
                **_detached_popen_kwargs(),
            )
            self._we_started_it = True
        except Exception as e:
            logger.error("Failed to start llama.cpp: %s", e)
            return False

        return self._aguardar("llama.cpp", 45)

    def _start_mlx(self, binary) -> bool:
        """Sobe o mlx_lm.server, com os argumentos dele e nao os do llama.cpp.

        Antes, com o MLX fora do ar, o engine tentava o llama-server com
        --ctx-size, -fa e -ctk, que o mlx_lm.server recusa: o Mac ficava sem
        modelo ate alguem subir o servidor a mao. O modelo pode ser uma pasta
        ou um id do Hugging Face, que o proprio mlx_lm baixa na primeira vez.
        """
        from pathlib import Path

        modelo = self.cfg.llama_model.strip()
        if not modelo:
            logger.error("motor_local=mlx but llama_model is empty")
            return False
        if not Path(modelo).expanduser().exists() and modelo.count("/") != 1:
            logger.error("MLX model not found: %s (not a folder nor an org/name repo id)", modelo)
            return False
        cmd = [str(binary), "--model", str(Path(modelo).expanduser()) if Path(modelo).expanduser().exists() else modelo,
               "--host", "127.0.0.1", "--port", str(self.cfg.llama_port)]
        if not getattr(self.cfg, "llama_enable_thinking", False):
            # Tambem vai em cada pedido; no servidor vale ate para quem chamar
            # a porta por fora do delegation-core.
            cmd += ["--chat-template-args", '{"enable_thinking": false}']
        logger.info("Starting mlx_lm.server: %s", " ".join(cmd))
        try:
            log_path = self.cfg.llama_log_path
            self._log_fh = open(log_path, "a", encoding="utf-8")
            self._proc = subprocess.Popen(cmd, stdout=self._log_fh, stderr=self._log_fh,
                                          env=dict(os.environ), **_detached_popen_kwargs())
            self._we_started_it = True
        except Exception as e:
            logger.error("Failed to start mlx_lm.server: %s", e)
            return False
        # Um 27B de 8 bits sao ~30 GB lidos do disco: mais que os 90 s do llama.cpp.
        return self._aguardar("mlx_lm.server", 150)

    def _shutdown(self):
        if self._we_started_it and self._proc and self._proc.poll() is None:
            logger.info("Stopping llama.cpp subprocess")
            self._proc.terminate()
            try:
                self._proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        if self._log_fh:
            self._log_fh.close()
            self._log_fh = None


# Usado por sonho, fatos, digestao e resposta. Morava em sonho_vault, e fatos_vault
# importava sonho_vault so por ela, fechando o ciclo notewriter -> fatos -> sonho
# -> notewriter que tests/test_sem_ciclos_de_import.py proibe.
class ModeloLocalDesligado(RuntimeError):
    """O modelo local esta desligado de proposito (modo agent) e ninguem o autorizou."""


def modelo_local_liberado(cfg) -> bool:
    """Se um job de fundo pode falar com o modelo local, subindo-o se preciso.

    Em local e hybrid o modelo e do delegation-core e sempre pode. Em agent ele
    fica desligado: so sobe com `local_em_modo_agent`, a autorizacao explicita.
    """
    return (not cfg.is_agent_mode) or bool(getattr(cfg, "local_em_modo_agent", False))


def oferta_modelo_local(pendentes: int | None = None, segundos_por_item: float | None = None) -> str:
    """A frase que o job devolve quando adia: quanto falta e como autorizar."""
    if pendentes is None:
        quanto = "Este job precisa do modelo local, desligado em modo agent."
    else:
        quanto = f"{pendentes} item(ns) aguardam o modelo local, desligado em modo agent."
    custo = (f" levaria cerca de {max(1, round(pendentes * segundos_por_item / 60))} min e"
             if pendentes and segundos_por_item else "")
    return (f"{quanto} Processar{custo} carregaria cerca de 10 GB de VRAM. Para autorizar, defina "
            "local_em_modo_agent=true em config.json (o modelo sai sozinho apos a ociosidade) ou "
            "mude engine_mode para hybrid.")


def resultado_adiado(pendentes: int | None = None, segundos_por_item: float | None = None) -> dict:
    return {"skipped": "agent_mode", "pending": pendentes,
            "offer": oferta_modelo_local(pendentes, segundos_por_item)}


# O motor que sobe o llama-server e o dono do processo: e ele que sabe para-lo. Um
# motor novo por pergunta (como era) deixava o processo orfao, fora do alcance de
# qualquer descarga por ociosidade. Um por porta, e o cliente HTTP renasce a cada
# asyncio.run porque `aclose` o fecha.
_motores: dict[int, "DelegationEngine"] = {}
_motores_lock = threading.Lock()
_liberacoes: dict[int, threading.Timer] = {}


def _motor_compartilhado(cfg) -> "DelegationEngine":
    with _motores_lock:
        eng = _motores.get(cfg.llama_port)
        if eng is None:
            eng = _motores[cfg.llama_port] = DelegationEngine(cfg)
        return eng


def _liberar_se_ocioso(eng: "DelegationEngine") -> None:
    """Desliga o modelo que este motor subiu, se nada o usa e o modo e agent.

    Em local/hybrid o modelo e o motor de todas as chamadas: soltar custa um
    reload na proxima. `_shutdown` so para o processo que este motor iniciou,
    entao um llama-server subido a mao nunca e tocado.
    """
    if not eng.cfg.is_agent_mode:
        return
    stats = queue_stats()
    if stats["running"] or stats["waiting"]:
        return
    logger.info("local model idle for %ds in agent mode: unloading it",
                getattr(eng.cfg, "local_idle_shutdown_sec", 0))
    eng._shutdown()


def _agendar_liberacao(eng: "DelegationEngine") -> None:
    espera = getattr(eng.cfg, "local_idle_shutdown_sec", 0)
    if not espera or not eng.cfg.is_agent_mode:
        return
    with _motores_lock:
        antigo = _liberacoes.pop(eng.cfg.llama_port, None)
        if antigo is not None:
            antigo.cancel()
        t = threading.Timer(espera, _liberar_se_ocioso, args=(eng,))
        t.daemon = True
        _liberacoes[eng.cfg.llama_port] = t
        t.start()


def perguntar_local(cfg, max_tokens: int = 400, tarefa: str = "sonho"):
    """O modelo local como funcao sincrona, num laco proprio (o da thread e outro).

    Em modo agent recusa, a menos que `local_em_modo_agent` autorize. Quem chama
    deve consultar `modelo_local_liberado` ANTES de montar uma fila, para adiar o
    job inteiro em vez de falhar item a item; esta recusa e a rede de seguranca.
    """
    def perguntar(system: str, prompt: str) -> str:
        if not modelo_local_liberado(cfg):
            raise ModeloLocalDesligado(
                "the local model is off in agent mode; set local_em_modo_agent=true to allow it")
        eng = _motor_compartilhado(cfg)

        async def _uma():
            try:
                return await eng.invoke(prompt, system=system, max_tokens=max_tokens, temperature=0.1,
                                        task=tarefa, force_local=True)
            finally:
                await eng.aclose()
        try:
            return asyncio.run(_uma())
        finally:
            _agendar_liberacao(eng)
    return perguntar
