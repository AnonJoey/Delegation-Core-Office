"""
config.py: User configuration stored at ~/.delegation_core/config.json.

v0.2 additions:
  synthesis_enabled  toggle the LLM synthesis pipeline (default True)
  synthesis_lang     language for synthesis prompts: "en" | "pt" (default "en")
  budget_mode        "normal" | "cpu" | "auto": auto measures tok/sec at startup
                     and computes per-task budgets that stay within mcp_timeout_sec
  ingest_chunk_size  chunk size for external ingestion
  ingest_chunk_overlap  overlap for external ingestion chunks

v0.3 additions:
  split_min_chars    files larger than this are split into multiple notes
  split_max_notes    maximum notes produced per recursive split (default 10)

v0.4 additions:
  tok_sec              measured tokens/sec (0 = not calibrated yet)
  mcp_timeout_sec      budget ceiling for auto mode (default 60s)
  quality_threshold    synthesis scores below this trigger repair (default 0.50)
  heal_per_run         max notes re-synthesized per maintenance pass (default 10)
  never_merge_folders  folders excluded from merge and heal passes (default: sessions)

v0.5.1 additions:
  web_search_enabled  opt-in DuckDuckGo web search (default False). Off by
                      default because it reaches the public internet, outside
                      the local-only design. Requires the [web] extra:
                      pip install "delegation-core[web]"
  engine_mode         where generation runs: "local" (llama.cpp, default) or
                      "agent" (no local model: synthesis/compression delegated
                      to the calling Claude). Embeddings + search stay local in
                      both modes. "agent" is for machines that can't spare the
                      RAM/CPU to run a local model alongside other apps.

v0.7.0 additions:
  graphs_dir, graphs_registry_path  storage for the vendored code-graph pipeline
                      (graph_build/graph_list/graph_report tools). Opt-in via the
                      [graph] extra: see delegation_core/graph/__init__.py.
"""

import json
import logging
import os
import secrets
import shlex
import tempfile
from dataclasses import MISSING, asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from types import UnionType
from typing import get_args, get_origin
from .arquivos_json import substituir

logger = logging.getLogger("config")

CONFIG_DIR = Path.home() / ".delegation_core"
CONFIG_FILE = CONFIG_DIR / "config.json"

def vault_health_cache() -> Path:
    """O caminho do cache de saude do vault. UMA definicao, lida em tempo de chamada.

    Era montado com `Path.home() / ".delegation_core" / "vault_health.json"` em
    SEIS lugares, dentro das funcoes, e com CONFIG_DIR num setimo (installer).
    Um caminho montado a partir de Path.home() nao tem nome para ninguem
    reatribuir: o fixture do conftest, que promete "reaponta todo caminho de
    estado do usuario", alcanca constante de modulo e nao alcanca aquilo.

    O que custava, medido em 04/09/2026: rodar
    `pytest tests/test_frontmatter_valido.py` sobre um vault temporario de DUAS
    notas reescreveu o vault_health.json REAL do usuario, com
    vault_path=/tmp/pytest-of-joey/... e total_notes=2. E tres dos seis lugares
    fazem unlink(), entao um teste que escrevesse nota APAGAVA o cache real.

    Funcao e nao constante de proposito: uma constante seria copiada por
    `from .config import ...` no import de cada modulo, que e exatamente a
    armadilha que o conftest ja documenta para CONFIG_DIR. Lida daqui, um
    redirecionamento de CONFIG_DIR chega a todos os chamadores.

    Servir numero de outro vault ja era impedido: o cache carrega `vault_path` e
    `get_health_summary` recusa um cache alheio. Essa guarda nasceu de "two
    tests over different temp vaults returned identical health" -- trataram o
    sintoma desta mesma causa e deixaram o caminho fixo.
    """
    return CONFIG_DIR / "vault_health.json"


def resolve_folder(name: str, folders: list) -> str | None:
    """Return the canonically-cased entry of `folders` matching `name`, else None.

    Vault folder names are user-defined: the shipped defaults are lowercase
    ("decisions", "research", ...), but a vault configured through the wizard or
    edited by hand commonly uses Capitalized names ("Decisions", "Reference").
    Code that hardcoded a lowercase name and tested `"sessions" in folders`
    silently did the wrong thing on such a vault: export_session wrote to
    folders[0], the classifier's folder hints and its own returned label never
    matched, and orphan accounting skipped nothing. Matching is case-insensitive
    but the *caller* always gets back the real folder name, so the value is safe
    to use directly as a path segment.
    """
    if not name:
        return None
    target = name.strip().lower()
    for f in folders:
        if str(f).strip().lower() == target:
            return f
    return None


#: O Windows nao tem modo de pasta POSIX: la quem restringe e o perfil do usuario.
_PASTA_TEM_MODO = os.name == "posix"


def criar_pasta_de_config(pasta: Path | None = None) -> None:
    """Cria a pasta de configuracao so para o dono; a que ja existe fica como esta.

    Com o umask comum ela nascia 0o755, e o que mora nela sem modo proprio (logs, saidas de
    comando guardadas) podia ser lido por outra conta da mesma maquina. No Windows o modo nao vai:
    do Python 3.12.4 em diante, 0o700 la troca a ACL herdada por uma restrita.
    """
    pasta = CONFIG_DIR if pasta is None else pasta
    if _PASTA_TEM_MODO:
        pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        pasta.mkdir(parents=True, exist_ok=True)


def apertar_pasta_de_config() -> bool:
    """Tira o acesso de grupo e de outros da pasta criada por uma versao anterior. True se mudou.

    So a pasta: o modo de cada arquivo dentro dela fica como estava. Falha de permissao so
    vai para o log, porque nao impede o daemon de subir.
    """
    if not _PASTA_TEM_MODO:
        return False
    try:
        if not CONFIG_DIR.stat().st_mode & 0o077:
            return False
        os.chmod(CONFIG_DIR, 0o700)
    except FileNotFoundError:
        return False
    except OSError as e:
        logger.warning("could not restrict %s to its owner: %s", CONFIG_DIR, e)
        return False
    return True


#: Quantas versoes anteriores do config.json o historico guarda.
REVISOES_MANTER = 30


def guardar_revisao_anterior(arquivo: Path, novo_texto: str) -> Path | None:
    """Copia o config atual para <pasta>/config_history se o novo for diferente.

    A pasta sai do proprio arquivo, e nao de CONFIG_DIR, para esta funcao nao
    depender de nada alem do caminho que recebe. revisoes_config.py lista e
    reverte o que ela grava. A copia e dos bytes: um arquivo que nao e texto
    tambem fica guardado, em vez de se perder na gravacao seguinte.
    """
    try:
        atual = arquivo.read_bytes()
    except OSError:
        return None
    try:
        texto = atual.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        texto = None
    if texto == novo_texto:
        return None
    d = arquivo.parent / "config_history"
    d.mkdir(parents=True, exist_ok=True)
    destino = d / f"{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.json"
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(atual)
    for velho in sorted(d.glob("*.json"), reverse=True)[REVISOES_MANTER:]:
        velho.unlink(missing_ok=True)
    return destino


#: Chaves que hooks, instalador e cliente leem direto do arquivo, ou cujo padrao depende de outra chave
#: (`search_threshold`, do modelo): vao para o arquivo mesmo com o valor padrao.
SEMPRE_GRAVADAS = frozenset({
    "vault_path", "vault_folders", "engine_mode", "bge_model", "llama_binary", "llama_port", "search_threshold",
    "server_port", "server_token", "client_tokens", "tool_policies", "dashboard_port", "session_transcripts",
})

_TEXTO_LIGA = {"true": True, "yes": True, "on": True, "1": True,
               "false": False, "no": False, "off": False, "0": False, "": False}


#: Limites em que `null` sempre valeu como 0 (desligado): quem le testa `if cfg.campo`.
_NULO_DESLIGA = frozenset({
    "dashboard_port", "local_idle_shutdown_sec", "loop_watchdog_sec", "brief_processos_max_dias"})


def _ler_campo(nome: str, valor, tipo):
    """`_converter` com as leituras que so valem para um campo."""
    if valor is None and nome in _NULO_DESLIGA:
        return tipo(0)
    if nome == "session_transcripts" and valor is False:
        return {"mode": "off"}
    if nome == "session_transcripts" and isinstance(valor, str):
        return {"mode": valor.strip().lower()}
    if nome == "comando_reinicio_servidor" and isinstance(valor, str):
        return shlex.split(valor)
    if nome == "agenda_tarefas" and valor is not None and not isinstance(valor, list):
        return []  # nenhuma rotina, como antes; o padrao ligaria as dez
    return _converter(valor, tipo)


def _converter(valor, tipo):
    """`valor` no tipo do campo. Levanta ValueError quando nao ha leitura unica."""
    aceita_nulo = False
    if isinstance(tipo, UnionType):
        aceita_nulo = type(None) in get_args(tipo)
        tipo = next(t for t in get_args(tipo) if t is not type(None))
    de_dict = get_args(tipo) == (dict,)
    tipo = get_origin(tipo) or tipo
    if valor is None:
        if aceita_nulo:
            return None
        if tipo is bool:
            return False  # null desliga, como nos hooks
        raise ValueError
    if tipo is bool:
        if isinstance(valor, bool):
            return valor
        if isinstance(valor, str) and valor.strip().lower() in _TEXTO_LIGA:
            return _TEXTO_LIGA[valor.strip().lower()]
        if isinstance(valor, (int, float)):
            return bool(valor)
        raise ValueError
    if tipo in (int, float):
        if isinstance(valor, bool):
            if valor:
                raise ValueError
            return tipo(0)  # false num limite sempre valeu 0
        if not isinstance(valor, (int, float, str)):
            raise ValueError
        try:
            numero = float(valor)
            if numero != numero or numero in (float("inf"), float("-inf")):
                raise ValueError
        except OverflowError:
            raise ValueError from None
        if isinstance(valor, tipo):
            return valor
        if tipo is int and 0 < numero < 1:
            return 1  # 0 desligaria um limite que estava ligado
        return int(numero) if tipo is int else (valor if isinstance(valor, int) else numero)
    if tipo is list and isinstance(valor, str) and not de_dict:
        return [valor] if valor.strip() else []
    if not isinstance(valor, tipo):
        raise ValueError
    return valor


def conferir_tipos(dados: dict) -> tuple[dict, list[str]]:
    """(as chaves conhecidas com o valor no tipo do campo, o que foi trocado, em texto).

    `"processos_enabled": "false"` e texto, e texto nao vazio vale como verdadeiro: o recurso que a pessoa
    desligou ficava ligado. O que nao da para ler no tipo do campo sai do resultado e vale o padrao. O
    texto da troca nao traz o valor do arquivo, que pode ser credencial.
    """
    certos, trocas = {}, []
    for k, v in dados.items():
        campo = Config.__dataclass_fields__.get(k)
        if campo is None:
            continue
        try:
            novo = _ler_campo(k, v, campo.type)
        except (ValueError, TypeError):
            trocas.append(f"{k}: {type(v).__name__} is not valid here, using the default")
            continue
        if type(novo) is not type(v) and not (v is None and not novo):
            lido = json.dumps(novo) if isinstance(novo, (bool, int, float)) else type(novo).__name__
            trocas.append(f"{k}: {type(v).__name__} read as {lido}")
        certos[k] = novo
    return certos, trocas


def _padrao(campo):
    return campo.default if campo.default is not MISSING else campo.default_factory()


class ConfigIlegivel(RuntimeError):
    """O config.json existe e nao leu: gravar agora poria o padrao por cima dele.

    Medido em 12/12/2026: com um config.json de JSON quebrado, ou truncado em
    binario, o `load()` devolve o padrao e a partida do servidor chama
    `ensure_server_token()`, que gera um token e grava. O arquivo virava o
    padrao (vault_path vazio, token novo, todo cliente sem acesso); o de JSON
    quebrado sobrava no config_history, o binario se perdia, porque o historico
    le texto.
    """


#: O que o daemon le de novo do arquivo a cada chamada; `save_changed` traz so isto para o objeto vivo.
_RELIDOS = ("client_tokens", "tool_policies")


@dataclass
class Config:
    # ── vault ────────────────────────────────────────────────────────────────
    vault_path: str = ""
    vault_folders: list = field(default_factory=lambda: [
        "decisions", "research", "tools", "fixes", "reference", "sessions"
    ])

    # ── llama.cpp ────────────────────────────────────────────────────────────
    #: Qual servidor roda o modelo local. "llamacpp" (llama-server, GGUF) ou
    #: "mlx" (mlx_lm.server, Apple Silicon). Com "mlx", `llama_binary` aponta
    #: para o mlx_lm.server e `llama_model` e a pasta do modelo MLX ou o id do
    #: repositorio no Hugging Face (ex.: mlx-community/Qwen3.8-27B-8bit).
    motor_local: str = "llamacpp"
    #: Comando, como lista, que reinicia o servidor do modelo quando o motor confirma
    #: que ele travou (um pedido estourou o prazo e uma sonda de 1 token tambem).
    #: Vazio: o motor so avisa. Ex. no Mac com launchd:
    #: ["launchctl", "kickstart", "-k", "gui/501/com.local.mlx-server"].
    comando_reinicio_servidor: list[str] = field(default_factory=list)
    llama_binary: str = ""
    llama_model: str = ""
    llama_port: int = 8181
    llama_ctx: int = 4096
    llama_ngl: int = 999   # GPU layers to offload (999 = all)
    #: Pedidos atendidos ao mesmo tempo pelo llama-server (`--parallel`).
    #: 1 nao manda a flag. O contexto (`llama_ctx`) e dividido entre os slots.
    llama_parallel: int = 1
    #: Onde o modelo local roda, separado de onde roda o BGE (`embed_device`).
    #: "auto": o llama.cpp decide pelas camadas de `llama_ngl` e pela VRAM livre.
    #: "gpu": igual, e o processo do modelo nunca herda uma placa escondida.
    #: "cpu": zero camadas na GPU, e a placa escondida so do processo do modelo.
    llama_device: str = "auto"
    #: Let a reasoning model spend the token budget on its private thought
    #: channel. Off, because leaving it on fails silently: the model writes
    #: into `reasoning_content` first and only then into `content`, so a
    #: budget that runs out mid-thought returns an EMPTY answer with HTTP 200
    #: and no error anywhere. Measured on this machine with gemma-4-12B, the
    #: prompt "Responda apenas: TESTE OK" cost 1045 completion tokens with
    #: thinking on and 4 with it off, same answer. Ten queued reviews of real
    #: source files came back empty before this existed.
    llama_enable_thinking: bool = False

    # ── embeddings ───────────────────────────────────────────────────────────
    bge_model: str = "BAAI/bge-base-en-v1.5"

    # ── similarity thresholds ────────────────────────────────────────────────
    search_threshold: float = 0.55
    merge_threshold: float = 0.88

    # ── inference defaults ───────────────────────────────────────────────────
    max_tokens: int = 2048

    # ── v0.2: synthesis pipeline ─────────────────────────────────────────────
    synthesis_enabled: bool = True
    synthesis_lang: str = "en"   # "en" | "pt"

    # ── v0.2: hardware budget mode ───────────────────────────────────────────
    # "cpu": applies strict token caps to stay within the 120s MCP timeout on
    #        CPU-only machines (field deployment A pattern).
    # "normal": no additional caps beyond max_tokens.
    budget_mode: str = "normal"

    # ── historico das notas (historico_vault.py) ─────────────────────────────
    # Guarda cada versao de nota por conteudo, antes e depois de relink,
    # manutencao e rename, e de hora em hora. false desliga sem deixar rastro.
    # Mora em <vault>/.historico, menos com o vault numa pasta sincronizada
    # (OneDrive, Dropbox, iCloud...): ai vai para a pasta de estado, como o
    # indice (ver `historico_path`). `historico_dir` fixa outro lugar.
    historico_enabled: bool = True
    historico_dir: str = ""

    # ── reindex: limpeza retida quando notas demais somem de uma vez (sumico.py)
    # O reindex so apaga do indice os trechos de notas sumidas quando sao menos
    # que `reindex_sumico_minimo` notas OU menos que `reindex_sumico_fracao` do
    # que o indice tem. Acima disso segura, registra e o vigia alerta.
    reindex_sumico_minimo: int = 50
    reindex_sumico_fracao: float = 0.10

    # ── busca hibrida (busca_hibrida.py) ─────────────────────────────────────
    # Lexico BM25 + denso alternados, a densa primeiro, e reordenados por
    # cross-encoder no search_vault. Sem ele ficam na ordem alternada: a RRF
    # PIOROU a pergunta parafraseada (R@1 0,433 -> 0,250).
    busca_hibrida: bool = True
    busca_reordenar: bool = True
    busca_reordenador_modelo: str = ""
    busca_reordenador_dispositivo: str = "auto"
    busca_profundidade_rerank: int = 20
    busca_caracteres_rerank: int = 2000
    # Reordenador na CPU do Mac: duas buscas seguidas acima disto poem o
    # reordenador em pausa, de 15 min a 4 h (0 desliga a guarda). Num Mac virtual da CI, 30
    # candidatos de 2.000 caracteres levaram 58 s por busca na CPU (04/12/2026).
    busca_reordenador_prazo_s: float = 5.0
    # O primeiro lexico vai para o topo quando seu BM25 for >= 1,5x o segundo:
    # acerto exato (frase copiada, identificador) que o reordenador desmontava.
    # Validado em amostra nova: frase R@1 0,300 -> 0,483, parafrase inalterada.
    # 1,3 ajuda mais a frase e piora a parafrase nas duas amostras. 0 desliga.
    busca_razao_lexico_dominante: float = 1.5

    # ── agenda e alertas (vigia.py) ──────────────────────────────────────────
    # Tarefas recorrentes por cron e regras sobre o estado do sistema, rodando
    # dentro do daemon. agenda_tarefas None usa vigia.TAREFAS_PADRAO; uma lista
    # substitui (lista vazia = nenhuma tarefa).
    agenda_enabled: bool = True
    agenda_tarefas: list | None = None
    alertas_desktop: bool = True
    alerta_indice_atrasado: int = 100
    alerta_processo_parado_dias: int = 14

    # ── sonho (sonho_vault.py) ───────────────────────────────────────────────
    # recordacao: o search_vault registra o que devolveu, para qual pergunta.
    # sonho: toda noite o modelo local compara as notas novas com as antigas e
    # escreve em Reference/ as que atualizam ou contradizem alguma.
    recordacao_enabled: bool = True
    recordacao_path: str = ""
    achados_path: str = ""
    referencias_enabled: bool = True
    referencias_casa: str = ""
    fatos_enabled: bool = True
    fatos_path: str = ""
    fatos_pastas: list[str] | None = None
    fatos_na_escrita: bool = True
    codigo_enabled: bool = True
    codigo_path: str = ""
    codigo_pastas: list[str] | None = None
    sonho_enabled: bool = True
    # resumo automatico de transcricao bruta sem sessao curada (digestao_vault.py)
    digestao_enabled: bool = True

    # Registro de processos (tracker.py). Desligado, somem do tools/list as ferramentas que criam e
    # mudam processo (process_create, process_update, process_update_full, process_claim), a CLI
    # recusa criar e atualizar e o brief do SessionStart sai sem a secao de processos. Consultar
    # (process_get, process_list, process_watchdog) continua: o historico nao some.
    processos_enabled: bool = True
    # Brief do SessionStart: processo ativo sem atualizacao ha mais que estes dias sai da lista e
    # vira uma linha de contagem, para registro velho nao ser lido como estado atual. 0 = sem limite.
    # Padrao 30 desde 28/12/2026: com 0, uma instalacao atualizada para a 0.18.0 abria toda sessao com
    # 8 processos e passos de agosto e novembro. O hook le o mesmo valor (BRIEF_PROCESSOS_MAX_DIAS_PADRAO).
    brief_processos_max_dias: float = 30.0

    # ── porte do ai-memory (github.com/akitaonrails/ai-memory, MIT) ──────────
    # Tudo aqui nasce DESLIGADO: cada item muda o que o agente ve ou o que o
    # vault guarda, e quem liga escolhe. Ver docs/ai-memory.md.
    #
    # Envelhecimento: o que nao e lido esfria e vira resumo mais fatos duraveis
    # (envelhecimento_vault.py). So as pastas listadas esfriam; a validade
    # `expires_at:` vale no vault todo. O texto inteiro fica no historico.
    envelhecimento_enabled: bool = False
    envelhecimento_pastas: list[str] | None = None   # None: so Sessions
    envelhecimento_meia_vida_dias: float = 35.0
    envelhecimento_limiar_frio: float = 0.20
    envelhecimento_compactar: bool = True
    envelhecimento_path: str = ""
    # Passagem de bastao entre agentes, com aceitacao atomica (passagem_vault.py).
    passagem_enabled: bool = False
    passagem_path: str = ""
    # Resumo de inicio de sessao em niveis L0/L1 em vez de uma lista de caminhos.
    resumo_niveis_enabled: bool = False
    resumo_niveis_orcamento: int = 6000
    # Autoridade: nota canonica sobe e nota historica ou de sessao desce na busca.
    autoridade_enabled: bool = False
    autoridade_forca: float = 1.0   # 1.0 = os fatos do ai-memory; 0.5 = metade do efeito; 0 = nenhum

    # ── livro-caixa de uso (livro_mcp.py) ────────────────────────────────────
    # Cada chamada de ferramenta: duracao, caracteres de entrada e saida, erro,
    # e o tamanho das notas que a resposta aponta. usage_report le.
    livro_enabled: bool = True
    livro_path: str = ""

    # ── segredos (pacote segredos) ───────────────────────────────────────────
    # Cobre chave de API, token, chave privada e o server_token antes de gravar
    # nota, e em toda linha que a ferramenta `logs` devolve.
    redigir_segredos: bool = True

    # ── tokens por cliente (escopos.py) ──────────────────────────────────────
    # {nome: {"token": ..., "scope": "read" | "write"}}. O server_token segue
    # sendo o mestre. `delegation-core token create/list/revoke` administra.
    client_tokens: dict = field(default_factory=dict)

    # ── governanca (pacote governanca) ───────────────────────────────────────
    # {cliente | "*": {ferramenta | "read" | "write" | "destructive": acao}},
    # acao em allow, block, require_approval, rate_limit:N/S. Vazio nao muda
    # nada. `delegation-core policy` e `delegation-core approvals` administram.
    tool_policies: dict = field(default_factory=dict)
    approval_ttl_hours: float = 24.0

    # ── canal de atualizacao (canais.py) ─────────────────────────────────────
    # "branch": git pull --ff-only (o de sempre). "stable": a tag v* mais nova.
    update_channel: str = "branch"

    # ── memoria do Paperclip (adaptador_paperclip.py) ────────────────────────
    # Pasta do vault onde moram os registros: <pasta>/paperclip/<empresa>/.
    paperclip_memory_folder: str = "Reference"

    # ── Kompress (compressao/headroom_py, modelo ML do Headroom) ─────────────
    # Comprime texto em prosa com um ModernBERT. Roda em CPU por padrao (a GPU
    # ja e disputada pelo BGE e pelo llama.cpp) e nunca baixa o modelo no meio
    # de uma chamada: `delegation-core kompress setup` baixa.
    kompress_enabled: bool = True
    kompress_device: str = "cpu"
    # A saida de `delegation-core shell` que vai ao compressor (comandos de modulo Rust do RTK nao
    # portado: docker, kubectl, npm...) passa tambem pelo Kompress do daemon (6.1.3). Desligado por
    # padrao: medido em 23/11/2026 nesta maquina, em CPU, com o modelo ja carregado, 0,76 a 0,97 s
    # para 7.600 caracteres e 17% a menos; a primeira chamada leva 4,5 s (carga do modelo). E esse
    # tempo a mais em cada comando Bash do agente contra os tokens a menos. So vale com o daemon
    # atendendo o `shell`: o caminho local nunca carrega o modelo.
    shell_kompress: bool = False
    # Compressor de codigo por AST (6.3.1, porte do CodeAwareCompressor do Headroom): na deteccao
    # automatica, codigo-fonte passa por ele. Desligado como no original, que manda usar as
    # ferramentas do grafo de codigo. `compress_output(kind="code")` usa sempre.
    compress_code_ast: bool = False

    # ── proxy de API (pacote proxy, o proxy do Headroom fundido ao daemon) ───
    # Desligado por padrao: ligado, o agente aponta ANTHROPIC_BASE_URL (ou o
    # equivalente OpenAI) para http://127.0.0.1:<proxy_port> e os resultados
    # de ferramenta com mais de proxy_min_chars passam pelos compressores.
    proxy_enabled: bool = False
    proxy_port: int = 8789
    proxy_min_chars: int = 2000
    # Desliga por padrao, como no Headroom (HEADROOM_DEDUPE=0): um trecho de resultado de ferramenta
    # que ja apareceu igual num resultado anterior vira um ponteiro curto para o original, que segue
    # na mesma requisicao (proxy/dedup.py). Mexe nos bytes enviados, entao so liga quem pediu.
    proxy_cross_turn_dedup: bool = False
    # Um Read de arquivo que foi editado depois (conteudo desatualizado) vira um marcador com a chave
    # do original (recall_output). Troca bytes de turnos anteriores, entao desliga por padrao aqui;
    # no Headroom e o contrario. `proxy_read_superseded` faz o mesmo com o Read refeito inteiro depois.
    proxy_read_lifecycle: bool = False
    proxy_read_superseded: bool = False
    # Recuperacao automatica do original (6.3.3, CCR do Headroom): quando um pedido traz ponteiro de
    # compressao com o original na guarda, o proxy acrescenta a ferramenta `delegation_core_retrieve`
    # e resolve as chamadas a ela (ate 3 rodadas), entregando ao cliente so a resposta final.
    # Desligado como as outras: acrescentar uma ferramenta muda o pedido, e o cache do provedor
    # recomeca na primeira vez em que ela entra. Anthropic Messages e OpenAI Chat; Responses nao.
    proxy_ccr: bool = False
    proxy_upstream_anthropic: str = "https://api.anthropic.com"
    proxy_upstream_openai: str = "https://api.openai.com"

    # ── v0.2: external ingestion (field deployment C) ─────────────────────────────────────
    ingest_chunk_size: int = 3072
    ingest_chunk_overlap: int = 200
    # Tira do texto corrido (.md, .txt) as sequencias de linhas que ja apareceram
    # na mesma fonte, a copia de rewind ou retomada de sessao. Desligue se a fonte
    # repete trechos de proposito e cada arquivo precisa responder por eles.
    ingest_dedup_repeated_text: bool = True

    # ── v0.12: vault note chunking ───────────────────────────────────────────
    # Until v0.12 a vault note was indexed as ONE ChromaDB row holding the whole
    # file. Every embedding model has a hard input ceiling, so anything past it
    # was silently dropped: measured on a real vault, a 122k-token code-graph
    # report was 6.7% represented in the index and a 60k-token transcript 13.6%.
    # The remainder was unsearchable with nothing anywhere reporting it missing.
    # Notes are now chunked the way ingest.py has always chunked external files.
    # Sized in CHARACTERS (chunk_text splits on characters), see
    # embed_max_seq_length for the token ceiling these must stay under (3072 chars
    # cleanly aligns with 1024 tokens for bge-m3 / bge-base).
    vault_chunk_size: int = 3072
    vault_chunk_overlap: int = 200
    # Corta a nota em fim de linha, num ponto que depende so do texto em volta
    # (embeddings.chunk_text_em_linha), em vez de a cada N caracteres do comeco.
    # Uma edicao no meio de uma nota grande muda um trecho ou dois, nao todos os
    # de depois dela. A nota guardada no corte antigo continua valendo ate o
    # texto dela mudar: o reindex nao reembute o vault por causa da troca.
    vault_chunk_at_line_end: bool = True

    # ── v0.12: embedding execution limits ────────────────────────────────────
    # Both pinned explicitly rather than inherited from the model card. bge-m3
    # advertises 8192, and transformer attention costs batch x seq^2: a batch of
    # 8 at 8192 asks roughly 32 GB of attention buffer, which OOMs a 16 GB card
    # mid-reindex (observed in production, not theorised). With chunking above,
    # no chunk comes near this ceiling, so lowering it costs no recall.
    # 0 means "leave the model's own default alone".
    embed_max_seq_length: int = 2048
    embed_batch_size: int = 8
    # Prazo, em segundos, para carregar o modelo de embeddings (BGE). Estourado, a busca
    # responde com o motivo no `heartbeat` em vez de ficar pendurada, e a carga
    # segue em segundo plano. 0 desliga o prazo.
    embed_load_timeout_sec: float = 600.0
    #: "auto" (o acelerador que existir), "cpu", "cuda" ou "mps". Existe porque
    #: o BGE-m3 e o llama-server nao cabem juntos numa placa de 16 GB, e ate
    #: 09/09/2026 a unica forma de por o encoder na CPU era esconder a placa do
    #: processo inteiro com CUDA_VISIBLE_DEVICES= num drop-in de systemd.
    embed_device: str = "auto"
    #: Diretorios FORA do vault cujos `.md` tambem sao alvo valido de
    #: `[[wikilink]]`. Existe porque as memorias do Claude Code vivem em
    #: `~/.claude/projects/<projeto>/memory/` e sao linkadas das notas: sem
    #: isto elas contam como link quebrado para sempre, e em 26/09/2026 eram
    #: 9 dos 9 links quebrados deste vault. Vazio por padrao: quem nao
    #: configura nao muda de comportamento.
    external_link_dirs: list[str] = field(default_factory=list)
    #: "torch" (sentence-transformers), "llamacpp" (llama-server --embeddings) ou
    #: "auto". Em "auto" so usa o llama.cpp quando ele esta pronto (binario e
    #: GGUF existem); sem isso fica no torch, para uma atualizacao nunca deixar
    #: um indice existente sem embedder. O wizard grava "llamacpp" no Mac Apple
    #: Silicon, onde o BGE nao deve rodar no torch/MPS ao lado do MLX.
    embed_backend: str = "auto"
    #: llama-server dos embeddings. Vazio: o `llama-server` do PATH. Separado de
    #: `llama_binary` porque no Mac este aponta para o mlx_lm.server.
    embed_llama_binary: str = ""
    #: GGUF do BGE (f16: o cosseno com o torch e 0,99999, a colecao e a mesma).
    embed_gguf: str = ""
    embed_port: int = 8182

    # ── v0.12: default search scope ──────────────────────────────────────────
    # "" means adaptive (decided per vault from how much of it is generated).
    # A fixed "notes" default was right for the vault it was measured on (3,692
    # generated articles against 187 hand-written notes) and exactly wrong for a
    # vault whose authoritative material is ingested: one field deployment had
    # 6,637 external files invisible to the default every agent uses, and 3 of 4
    # probe queries returned a raw transcript where scope='all' returned the
    # authoritative document. Set explicitly to pin one scope for this machine.
    default_search_scope: str = ""

    # ── v0.13: client scoping ────────────────────────────────────────────────
    # A vault organised by client had no way to say "only this one". Searching
    # for one client's retention metrics returned six of ten results from
    # another client, and there was no parameter that could exclude them.
    # `client:` in a note's frontmatter is promoted to searchable metadata,
    # normalised through client_slug so Nortex and nortex land in one bucket.
    #
    # client_path_roots makes the same filter reach INGESTED files, which are
    # the bulk of a real index (92.8% of rows on the deployment that reported
    # this). The client is the path segment directly under a listed root:
    # "/Work/Acme" turns /Work/Acme/Nortex/deck.pdf into client "nortex".
    # Empty by default: deriving a client from an unconfigured path shape would
    # invent labels, and a wrong label silently excludes a document from the
    # filter that should have found it, which is worse than no label at all.
    client_path_roots: list = field(default_factory=list)
    # {slug: canonical slug}, for names that normalisation cannot merge because
    # they are genuinely different strings ("campo-incorporadora" -> "campo").
    # That is a judgement about the data, so it is configuration, not code.
    client_aliases: dict = field(default_factory=dict)

    # ── v0.12: subkind ranking weights (raw vs curated) ──────────────────────
    # Dampens raw verbose transcripts/chat dumps so authoritative curated notes
    # rank higher when semantic similarity is close. Default 1.0 for curated.
    subkind_weights: dict = field(default_factory=lambda: {
        "curated": 1.0,
        "chat": 0.98,
        "transcript": 0.95,
        "generated": 1.0,
        "external": 1.0,
    })

    # ── v0.3: recursive note splitting ───────────────────────────────────────
    # Files larger than split_min_chars trigger the three-tier split strategy.
    # PDFs with > 1 extractable page are always split regardless of char count.
    split_min_chars: int = 3000
    split_max_notes: int = 10

    # ── v0.4: quality + healing ───────────────────────────────────────────────
    tok_sec: float = 0.0
    mcp_timeout_sec: int = 60
    quality_threshold: float = 0.50
    heal_per_run: int = 10
    never_merge_folders: list = field(default_factory=lambda: ["sessions"])

    # ── daemon liveness ──────────────────────────────────────────────────────
    # Seconds the daemon's event loop may stay stuck before the process dumps
    # every thread's stack and exits 1, so launchd/systemd start a fresh one.
    # 0 turns it off. A stuck loop answers nobody: clients give up after 10-30s,
    # so 300 only ever ends a process that was already dead to every caller.
    loop_watchdog_sec: int = 300

    # ── onde mora o indice ───────────────────────────────────────────────────
    # Vazio: `<vault>/.chroma_bge`, como sempre. Preenchido: o indice mora ali.
    # Existe para o vault que fica numa pasta sincronizada (OneDrive, iCloud):
    # sincronizacao mexendo no SQLite do Chroma sob um processo aberto danifica
    # o indice. A recuperacao automatica preenche este campo sozinha quando poe
    # em quarentena um indice nessa situacao. Ver recuperacao.py.
    index_path: str = ""

    # Qual armazenamento guarda o indice vetorial: "sqlite" (indice_sqlite.py: um
    # arquivo SQLite em WAL com busca exata em numpy, sem os defeitos de corrupcao
    # abertos do ChromaDB 1.5.x), "chroma" (o antigo, que exige `pip install
    # delegation-core[chroma]`) ou vazio, que escolhe pelo que existe em disco:
    # indice SQLite presente -> sqlite; so indice do Chroma -> chroma (nunca troca
    # sozinho um indice que ja tem dados); nada -> sqlite, que e o de uma
    # instalacao nova. Trocar de um para o outro e `delegation-core index-migrate`,
    # nunca na mao: os dois ficam lado a lado e o antigo nao e tocado.
    index_backend: str = ""

    # ── v0.13.1: guard against a second index writer ─────────────────────────
    # When no daemon answers, index commands do the work in this process. That
    # is what keeps the CLI usable on a machine that never installed the
    # service, and it is also how a hook-fired `reindex` becomes a second
    # writer against an index the running daemon holds open, which is the
    # sequence that corrupted an index in the field: under load the daemon
    # stops answering without dying, "no daemon" reads as true, and two
    # processes write the same ChromaDB.
    #
    # Turn this off on a machine where the daemon is the only writer. The
    # fallback then refuses instead of writing. `--local` still wins, because
    # that is an operator asking on purpose rather than a hook guessing.
    allow_local_index_fallback: bool = True

    # ── v0.5.1: optional web search ──────────────────────────────────────────
    # Opt-in. Reaches the public internet via DuckDuckGo, so it is off by
    # default and its dependency (duckduckgo-search) ships as the [web] extra.
    web_search_enabled: bool = False

    # ── v0.5.1: engine mode ──────────────────────────────────────────────────
    # "local"  : run the model locally via llama.cpp (default).
    # "agent"  : no local model. Synthesis/compression is delegated to the
    #            calling MCP client (Claude): interactive tools return the raw
    #            retrieved material for the agent to reason over, and background
    #            maintenance uses a deterministic extractive fallback.
    # "hybrid" : best of both. Interactive/light work is delegated to Claude
    #            (fast, no local load). Big/slow/bulk generation uses the LOCAL
    #            model instead: background pipelines (synthesize/heal/ingestion)
    #            route local automatically (no agent is in the loop there), and
    #            oversized interactive inputs are NOT auto-run: the tool returns
    #            a token-cost estimate plus an explicit offer to run locally
    #            (pass use_local=true) so the choice is surfaced, never silent.
    # BGE embeddings + the vector index search always run locally in every mode.
    engine_mode: str = "local"

    # ── v0.5.1: hybrid routing ───────────────────────────────────────────────
    # In hybrid mode, an interactive input at or above this many characters is
    # treated as "big": instead of delegating to Claude, the tool returns a
    # cost estimate and offers the local model (opt-in via use_local=true).
    hybrid_local_min_chars: int = 8000

    # ── v0.11: HTTP transport ────────────────────────────────────────────────
    # The server is a single long-lived daemon that every MCP client connects
    # to over HTTP, replacing the previous stdio model where each client
    # spawned its own process (and its own BGE copy, and its own ChromaDB
    # writer, see client_tracking.py's module docstring for what that cost).
    #
    # server_host stays on loopback. Nothing here is designed to be reachable
    # from another machine: the token below is a guard against other *local*
    # processes, not a substitute for network isolation.
    server_host: str = "127.0.0.1"
    server_port: int = 8797
    server_path: str = "/mcp"

    # Bearer token every client must present. Generated on first use by
    # ensure_server_token(); empty means "not yet generated", never "no auth".
    # dashboard_api.py learned this the hard way in v0.8.1: an unauthenticated
    # local port let any website in the user's browser read and write the vault
    # via a guessed port. The surface here is the whole vault plus every tool,
    # so there is no unauthenticated mode to fall back to.
    server_token: str = ""

    # The dashboard's JSON API, served by the daemon on a second loopback port.
    # It used to be a sidecar the Tauri app spawned, which was the right shape
    # under stdio (mcp.run() served one transport), so the dashboard could not
    # attach to the MCP server and needed its own process. That process then
    # built its own VaultManager: measured on this machine, opening the
    # dashboard added a second 2314 MiB copy of BGE-m3 to the GPU and a second
    # ChromaDB opener on the same index, which is exactly what moving to a
    # daemon removed for every other client.
    #
    # The daemon already holds a warm VaultManager, so it serves those routes
    # itself. 0 disables it, and the sidecar entry point still works standalone
    # for a machine running no daemon.
    dashboard_port: int = 8788
    # When true, the dashboard API binds only to 127.0.0.1 on dashboard_port and
    # the MCP HTTP server forwards /api/*, static dashboard files, and /grimstone/*
    # on server_port so a host can expose a single port. Bearer token and CORS checks
    # remain enforced by the dashboard API.
    dashboard_behind_mcp: bool = False

    # How long the local model may sit loaded with an empty task line before the
    # worker unloads it. A queued task pins ~11.5 GiB on this machine (gemma-12B
    # Q6 alongside BGE-m3, measured: 3838 -> 15386 MiB), and without this a
    # single task holds that until the next daemon restart, reintroducing
    # exactly the GPU contention that engine_mode "agent" exists to avoid.
    #
    # Only applies in agent mode, where the local model runs solely to serve the
    # queue. In local/hybrid mode it is the engine every other caller uses, and
    # unloading it under them would turn one idle minute into a 10s reload on
    # the next call. 0 disables the unload entirely.
    local_idle_shutdown_sec: int = 300

    # Em modo agent o modelo local fica desligado. Os jobs que dependem dele
    # (extracao de fatos, digestao de transcricoes, sonho) adiam o trabalho e
    # dizem quanto ficou pendente, em vez de subir o servidor. Medido em
    # 2026-11-04: cada nota escrita acordava um gemma de 12B e deixava 10 GB de
    # VRAM ocupados por mais de 10 minutos, na mesma placa dos jogos.
    # True e a autorizacao explicita de quem decidiu que a tarefa e grande o
    # bastante; o modelo sobe, e sai sozinho apos `local_idle_shutdown_sec`.
    local_em_modo_agent: bool = False

    # ── v0.11: local-model queue ─────────────────────────────────────────────
    # How many llama.cpp requests may be in flight at once. One daemon now
    # fronts every client, so without this a burst of clients would stampede a
    # single local model. 1 keeps the model's own batching predictable; raise
    # it only if the model is served with real parallel slots.
    llama_queue_concurrency: int = 1
    # Quanto um pedido espera por uma vaga dessa fila, em segundos, antes de
    # desistir com erro. Sem prazo, uma vaga que nao voltasse (um pedido que
    # nunca retorna) parava todos os outros para sempre e sem linha no log.
    llama_queue_wait_sec: int = 900

    # Ingestion source policy stays last because these lists can be long.
    # Sources are opt-in. An empty list preserves one-off `ingest_folder(path)`;
    # once populated, ingestion accepts only enabled entries declared here.
    ingest_sources: list[dict] = field(default_factory=list)
    # A pattern can match a directory (`node_modules`), a filename (`*.log`),
    # or a source-relative path (`exports/private/*`).
    ingest_exclude_patterns: list[str] = field(default_factory=lambda: [
        ".git", "node_modules", "__pycache__", ".cache", ".mypy_cache",
        ".pytest_cache", ".ruff_cache", ".tox", ".venv", "venv", "dist",
        "build", "coverage", "htmlcov",
    ])
    # Raw Claude Code transcripts are useful local records, but their capture is
    # an explicit operator policy. The stdlib-only SessionEnd hook reads this
    # section directly from config.json.
    # automatic: save every completed session (the backwards-compatible default)
    # manual: save only the next session after `session capture-next`
    # off: never save raw transcripts
    session_transcripts: dict = field(default_factory=lambda: {"mode": "automatic"})

    # ── derived ──────────────────────────────────────────────────────────────

    @property
    def motor_e_mlx(self) -> bool:
        return (getattr(self, "motor_local", "llamacpp") or "").strip().lower() == "mlx"

    @property
    def modelo_no_pedido(self) -> str:
        """O campo "model" de cada pedido ao servidor local.

        O llama-server ignora o campo; o mlx_lm.server nao: um nome que ele nao
        conhece vira um pedido para CARREGAR aquele repositorio. Medido em
        06/10/2026 com mlx-lm 0.32: "local" falha em toda chamada ("Cannot find
        an appropriate cached snapshot"), e "default_model" usa o modelo que o
        servidor subiu com --model.
        """
        return "default_model" if self.motor_e_mlx else "local"

    @property
    def llama_url(self) -> str:
        return f"http://localhost:{self.llama_port}"

    @property
    def server_url(self) -> str:
        """The MCP endpoint clients put in their config. Always loopback."""
        return f"http://{self.server_host}:{self.server_port}{self.server_path}"

    @property
    def vault(self) -> Path:
        return Path(self.vault_path).expanduser()

    @property
    def chroma_path(self) -> Path:
        if str(self.index_path or "").strip():
            return Path(self.index_path).expanduser()
        return self.vault / ".chroma_bge"

    @property
    def usa_sqlite(self) -> bool:
        escolha = str(self.index_backend or "").strip().lower()
        if escolha in ("sqlite", "chroma"):
            return escolha == "sqlite"
        if (self.sqlite_path / "indice.db").exists():
            return True
        # Um indice do Chroma com dados nao e trocado por um vazio sem ninguem pedir.
        return not (self.chroma_path / "chroma.sqlite3").exists()

    @property
    def sqlite_path(self) -> Path:
        """Pasta do indice SQLite: ao lado do indice do Chroma, nunca por cima dele.

        Com `index_path` configurado ela fica ao lado dele, e com o vault numa pasta
        sincronizada vai para a pasta de estado: o indice nao pode morar onde um
        cliente de nuvem copia arquivo no meio da escrita, que e o que corrompeu o
        Chroma duas vezes num Mac em 23 e 29/09/2026. Um indice SQLite que ja existe
        dentro do vault continua sendo usado onde esta, para nao esvaziar quem migrou
        antes desta regra."""
        legado = self.vault / ".indice_sqlite"
        if str(self.index_path or "").strip():
            base = Path(self.index_path).expanduser()
            novo = base.with_name(f"{base.name}_sqlite")
        elif em_pasta_sincronizada(self.vault):
            novo = Path(CONFIG_DIR) / "indice_sqlite"
        else:
            return legado
        if not (novo / "indice.db").exists() and (legado / "indice.db").exists():
            return legado
        return novo

    @property
    def historico_path(self) -> Path:
        """Pasta do historico de versoes das notas.

        Com o vault numa pasta sincronizada, fica na pasta de estado desta
        maquina. O banco `versoes.sqlite3` e estado por maquina: um cliente de
        nuvem que copia o arquivo e o `-wal` no meio da escrita o corrompe. Num
        Mac com o vault no OneDrive isso aconteceu em 03/12/2026, e o banco foi
        recriado vazio. Fora da nuvem, o historico tambem vira a copia local das
        notas que a nuvem perder. Quem ja tinha historico dentro do vault tem as
        versoes trazidas na primeira abertura (`historico_vault.abrir`), e a
        pasta antiga fica onde esta.
        """
        if str(self.historico_dir or "").strip():
            return Path(self.historico_dir).expanduser()
        if em_pasta_sincronizada(self.vault):
            return Path(CONFIG_DIR) / "historico"
        return self.vault / ".historico"

    @property
    def index_dir(self) -> Path:
        """A pasta do indice que esta em uso, qualquer que seja o backend."""
        return self.sqlite_path if self.usa_sqlite else self.chroma_path

    @property
    def collection_name(self) -> str:
        """ChromaDB collection for the configured embedding model.

        Derived rather than fixed so two models can be indexed side by side in the
        same store: their vector dimensions differ (768 vs 1024), so a shared
        collection would reject the second one outright. With one collection each,
        switching models is a config edit: the other index is still there.
        """
        from .embeddings import collection_name_for
        return collection_name_for(self.bge_model)

    @property
    def log_path(self) -> Path:
        return CONFIG_DIR / "server.log"

    @property
    def embed_log_path(self) -> Path:
        return CONFIG_DIR / "embed_llama.log"

    @property
    def llama_log_path(self) -> Path:
        return CONFIG_DIR / "llama_cpp.log"

    @property
    def models_dir(self) -> Path:
        return CONFIG_DIR / "models"

    @property
    def llama_dir(self) -> Path:
        return CONFIG_DIR / "llama"

    @property
    def processes_path(self) -> Path:
        return CONFIG_DIR / "processes.json"

    @property
    def graphs_dir(self) -> Path:
        return CONFIG_DIR / "graphs"

    @property
    def graphs_registry_path(self) -> Path:
        return CONFIG_DIR / "graphs_registry.json"

    @property
    def is_cpu_budget(self) -> bool:
        return self.budget_mode == "cpu"

    @property
    def is_agent_mode(self) -> bool:
        """True when generation is delegated to the calling Claude (no local model)."""
        return self.engine_mode == "agent"

    @property
    def is_hybrid_mode(self) -> bool:
        """True when light work goes to Claude but big/bulk work uses the local model."""
        return self.engine_mode == "hybrid"

    @property
    def uses_local_model(self) -> bool:
        """True when this mode may need llama.cpp (local always; hybrid for big/bulk)."""
        return self.engine_mode in ("local", "hybrid")

    # Background/bulk generation tasks: no agent is in the loop when these run
    # (fire-and-forget maintenance/ingestion), so in hybrid they route to the
    # local model rather than being delegated to Claude.
    _HEAVY_TASKS = frozenset({"synthesize", "heal", "review_body"})

    def route(self, task: str = "default", input_chars: int = 0, use_local: bool = False) -> str:
        """Decide where a generation call runs. Returns:
          "local" : run llama.cpp locally
          "agent" : delegate to the calling Claude (return raw material)
          "offer" : big interactive input: don't auto-run; return a cost estimate
                    and offer the local model (caller re-invokes with use_local)
        Considers engine_mode + task type + input size + explicit opt-in.
        """
        if self.engine_mode == "local":
            return "local"
        if self.engine_mode == "agent":
            return "agent"
        # hybrid: nuanced routing
        if use_local:
            return "local"
        if task in self._HEAVY_TASKS:
            return "local"                       # background/bulk always local
        if input_chars >= self.hybrid_local_min_chars:
            return "offer"                       # big: surface the choice + cost
        return "agent"                           # light interactive -> Claude

    def local_index_fallback_allowed(self) -> bool:
        """Whether a command may write the index in this process.

        Two ways to say no, because they answer different needs: the config
        flag is the durable setting, and a `no_auto_reindex` file in the state
        directory is the switch you can flip without editing JSON, and, unlike
        a patched hook, neither is erased by the next install.
        """
        if not self.allow_local_index_fallback:
            return False
        return not (CONFIG_DIR / "no_auto_reindex").exists()

    def is_configured(self) -> bool:
        if self.is_agent_mode:
            return bool(self.vault_path)
        return bool(self.vault_path and self.llama_binary and self.llama_model)

    # ── persistence ──────────────────────────────────────────────────────────

    @classmethod
    def load(cls) -> "Config":
        if CONFIG_FILE.exists():
            try:
                try:
                    CONFIG_FILE.chmod(0o600)
                except OSError:
                    pass
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
                known, trocas = conferir_tipos(data)
                for troca in trocas:
                    logger.warning("%s: %s", CONFIG_FILE.name, troca)
                cfg = cls(**known)
                # Fora dos campos, como `_ilegivel`: o que o save() precisa saber do arquivo lido.
                cfg._no_arquivo = set(known)
                cfg._desconhecidas = {k: v for k, v in data.items() if k not in cls.__dataclass_fields__}
                cfg._recusadas = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k not in known}
                if "search_threshold" not in known:
                    from .embeddings import profile_for
                    cfg.search_threshold = profile_for(cfg.bge_model).get("search_threshold", 0.50)
                return cfg
            except Exception as e:
                logger.error("Could not load %s: %s (using defaults; save() refuses until it is fixed)",
                             CONFIG_FILE, e)
                cfg = cls()
                # Atributo fora dos campos: asdict() nao o grava, e so o save() o le.
                cfg._ilegivel = f"{type(e).__name__}: {e}"
                return cfg
        return cls()

    def save_changed(self, fields) -> None:
        """Persist only `fields`, on top of what is on disk now, under the config file lock.

        `save()` writes every field of this object. The dashboard holds the object it
        loaded when the daemon started, so a full save from it undid what the CLI wrote
        in between: a token created with `token create` disappeared, and one removed with
        `token revoke` came back into force (the daemon re-reads `client_tokens` from the
        file). Here the file is re-read under the lock, only the named fields take this
        object's values, and this object takes from the disk only the credentials and policies
        (`_RELIDOS`). The rest stays as loaded: the daemon keeps the vault, the index and the
        embedding model it opened, and taking another `vault_path` from an edited file halfway
        would write notes to one vault and search the other (30/12/2026).
        """
        from .locking import arquivo_travado

        nomes = [f for f in fields if f in self.__dataclass_fields__]
        criar_pasta_de_config()
        with arquivo_travado(CONFIG_FILE):
            disco = type(self).load() if CONFIG_FILE.exists() else self
            # `self` was loaded while the file was still good, so its save() would not refuse:
            # it would write the old object over the edit the person is in the middle of.
            disco._recusar_se_ilegivel()
            for nome in nomes:
                setattr(disco, nome, getattr(self, nome))
            # Pedido por nome: fica escrito mesmo quando o valor e igual ao padrao de hoje.
            disco._no_arquivo = set(getattr(disco, "_no_arquivo", ())) | set(nomes)
            disco._recusadas = {k: v for k, v in getattr(disco, "_recusadas", {}).items() if k not in nomes}
            disco._gravar()
            if disco is not self:
                for nome in _RELIDOS:
                    if nome not in nomes:
                        setattr(self, nome, getattr(disco, nome))
                self._no_arquivo = set(disco._no_arquivo)
                self._desconhecidas = dict(getattr(disco, "_desconhecidas", {}))
                self._recusadas = dict(disco._recusadas)

    def _recusar_se_ilegivel(self) -> None:
        motivo = getattr(self, "_ilegivel", "")
        if motivo and CONFIG_FILE.exists():
            raise ConfigIlegivel(
                f"{CONFIG_FILE} could not be read ({motivo}); saving now would replace it "
                f"with defaults. Fix the file, or move it aside and run setup again. "
                f"Earlier versions: {CONFIG_DIR / 'config_history'}")

    def _para_gravar(self) -> dict:
        """O que vai para o arquivo: a chave que ja estava nele, a que difere do padrao e SEMPRE_GRAVADAS.

        Gravar todos os campos congelava os padroes do dia: uma instalacao que rodou `token create` na
        v0.18.0 ficou com `brief_processos_max_dias: 0.0` escrito e nao recebeu o padrao 30 da versao
        seguinte. Chave que esta versao nao conhece volta como estava: pode ser de uma versao mais nova.
        """
        no_arquivo = getattr(self, "_no_arquivo", set())
        dados = {k: v for k, v in asdict(self).items()
                 if k in no_arquivo or k in SEMPRE_GRAVADAS or v != _padrao(self.__dataclass_fields__[k])}
        # Valor que nao se leu no tipo do campo volta como estava, ate alguem mudar o campo: gravar o
        # padrao no lugar de um `tool_policies` torto liberava as ferramentas que ele ainda segurava.
        for k, bruto in getattr(self, "_recusadas", {}).items():
            if getattr(self, k) == _padrao(self.__dataclass_fields__[k]):
                dados[k] = bruto
        return {**getattr(self, "_desconhecidas", {}), **dados}

    def save(self):
        """Persist the config under the config file lock. See `_gravar` for how it is written."""
        from .locking import arquivo_travado

        self._recusar_se_ilegivel()
        criar_pasta_de_config()
        with arquivo_travado(CONFIG_FILE):
            self._gravar()

    def _gravar(self) -> None:
        """Persist the config, atomically, never leaving a half-written one.

        `write_text` truncates the destination before writing, so a process that
        dies mid-write leaves a config that `load()` cannot parse — and `load()`
        answers an unparseable file with `cls()`, meaning DEFAULTS, meaning no
        vault_path, meaning "not configured". That is the exact state that took
        this machine out of service on 2026-09-02 (by a different cause: a test
        that called calibrate() and wrote a real config with a tmp vault_path).
        The conftest guard in the test suite exists because of that day.

        Six other state files in this package already write tmp+fsync+replace,
        each with a comment explaining this failure mode — localqueue, jobs,
        tracker, windows, ingest, clients. This one, the file the daemon cannot
        start without, was the one left out.

        The 0600 goes on the temporary file BEFORE the replace, not on the
        destination after it. server_token lives in here, and writing first and
        chmod-ing second leaves a window where the secret sits at the umask
        default. chmod is a no-op for this purpose on Windows, where the user
        profile directory is what actually restricts access.
        """
        self._recusar_se_ilegivel()
        criar_pasta_de_config()
        dados = json.dumps(self._para_gravar(), indent=2)
        try:
            guardar_revisao_anterior(CONFIG_FILE, dados)
        except Exception as e:  # noqa: BLE001 - historico e acessorio, gravar nao
            logger.warning("config history not saved: %s", e)
        # Nome unico: com o nome fixo, dois processos gravando juntos usavam o mesmo temporario e um
        # deles publicava o arquivo vazio que o outro tinha acabado de abrir.
        fd, nome_tmp = tempfile.mkstemp(prefix=CONFIG_FILE.name + ".", suffix=".tmp", dir=CONFIG_FILE.parent)
        tmp = Path(nome_tmp)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                try:
                    os.chmod(tmp, 0o600)
                except (OSError, AttributeError):
                    pass
                fh.write(dados)
                fh.flush()
                os.fsync(fh.fileno())
            substituir(tmp, CONFIG_FILE)
            # Mudado e gravado uma vez, o campo e de quem mudou: voltar ao padrao depois nao traz o valor recusado.
            self._recusadas = {k: v for k, v in getattr(self, "_recusadas", {}).items()
                               if getattr(self, k) == _padrao(self.__dataclass_fields__[k])}
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def ensure_server_token(self) -> str:
        """Return the bearer token, generating and persisting one on first call.

        Called from the server's startup path rather than only from `setup`, so
        an install that predates HTTP transport (or a config edited by hand)
        still comes up authenticated instead of coming up open.
        """
        if not self.server_token:
            self.server_token = secrets.token_urlsafe(32)
            self.save()
        return self.server_token


# ── a frase de idioma, num lugar so ─────────────────────────────────────────

#: O que `synthesis_lang` diz a cada prompt que produz PROSA para uma pessoa ler.
#:
#: O ajuste existe desde a v0.2 e ate 03/09/2026 um unico modulo o lia,
#: `synthesizer.py`. Todo o resto montava prompt em ingles e deixava o modelo
#: local escolher o idioma da resposta, o que visto de fora faz o ajuste parecer
#: simplesmente quebrado: um vault inteiro em portugues, com
#: `synthesis_lang: "pt"` na config, recebia o resumo do `search_vault` em
#: ingles.
#:
#: Mora aqui, e nao em cada ponto de chamada, porque a copia ja tinha divergido
#: uma vez: o `compress` da ferramenta MCP ganhou a instrucao e o `cmd_compress`
#: do CLI, que e a mesma operacao no terminal, nao. Dentro do mesmo commit.
INSTRUCOES_DE_IDIOMA = {
    "pt": "Responda em portugues do Brasil.",
    "en": "Answer in English.",
}


def lang_instruction(cfg) -> str:
    """A frase de idioma para esta configuracao, ou vazio se o valor e estranho.

    Vazio e resposta legitima: um `synthesis_lang` que ninguem reconhece nao deve
    virar instrucao inventada, deve virar prompt identico ao que era antes disto
    existir.
    """
    valor = (getattr(cfg, "synthesis_lang", "en") or "en").lower()
    return INSTRUCOES_DE_IDIOMA.get(valor, "")


def with_lang(system: str, cfg) -> str:
    """Anexa a frase de idioma a um `system`, sem sujeira quando ela e vazia.

    A juncao ingenua (`f"{system} {frase}"`) deixa um espaco pendurado no fim
    quando a frase nao existe, e esse e exatamente o tipo de detalhe que so
    aparece na configuracao que ninguem testa.
    """
    frase = lang_instruction(cfg)
    if not frase:
        return system
    return f"{system.rstrip()} {frase}"


#: Trechos de caminho que denunciam uma pasta sincronizada por cliente de nuvem.
#: Comparados em minusculas contra cada parte do caminho.
_MARCAS_DE_NUVEM = (
    "onedrive",            # "OneDrive", "OneDrive - Empresa"
    "mobile documents",    # iCloud Drive no macOS
    "icloud drive",
    "dropbox",
    "google drive",
    "googledrive",
    "cloudstorage",        # ~/Library/CloudStorage, onde o macOS monta todos
)


def em_pasta_sincronizada(caminho: Path) -> bool:
    partes = [p.lower() for p in Path(caminho).expanduser().parts]
    return any(marca in parte for parte in partes for marca in _MARCAS_DE_NUVEM)


def raiz_do_historico(cfg) -> Path:
    """Onde o historico deste vault mora (`Config.historico_path`).

    Mora aqui, e nao em `historico_vault`, porque o doctor tambem precisa
    saber, e `historico_vault` importa o vault, que importa o doctor."""
    caminho = getattr(cfg, "historico_path", None)
    return Path(caminho) if caminho else Path(cfg.vault) / ".historico"


def pasta_antiga_do_historico(cfg) -> Path | None:
    """A `.historico` de dentro do vault, quando o historico mora em outro lugar e ela existe."""
    antiga = Path(cfg.vault) / ".historico"
    try:
        if raiz_do_historico(cfg).resolve() == antiga.resolve():
            return None
    except OSError:
        return None
    return antiga if antiga.is_dir() else None


def caminho_local_do_indice() -> Path:
    """Onde o indice mora quando nao pode morar dentro do vault."""
    return Path(CONFIG_DIR) / "indice"
