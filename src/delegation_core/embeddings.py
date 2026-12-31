"""
embeddings.py: BGE embedding function factory and text chunking utilities.

Isolated from vault.py so the embedding backend can be swapped without
touching vault logic. normalize_embeddings=True is mandatory for BGE
cosine similarity to be correct.

New in v0.2 (previously embedded in vault.py).
"""

import hashlib
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("embeddings")


#: Per-model retrieval calibration, measured on a real vault rather than guessed.
#:
#: Cosine thresholds are NOT portable between embedding models: a short query
#: against a long note scores on a different scale for each one. Switching this
#: vault from bge-base-en-v1.5 to bge-m3 moved the whole distribution down, and
#: carrying the old numbers over reported every result as "low confidence" while
#: the old 0.55 floor silently cut three of four known-good answers.
#:
#: Measured head-to-head over the same 1608 indexed rows, 9 known-answer queries:
#:   bge-base-en-v1.5: sharper when it hits (0.75-0.82 at rank 1), but returned
#:                      nothing at all for 4 of 9, three of them Portuguese.
#:   bge-m3          : found the answer in all 9, at a compressed scale
#:                      (irrelevant p95 0.480 / max 0.524; correct 0.518-0.677).
MODEL_PROFILES: dict[str, dict] = {
    "BAAI/bge-base-en-v1.5": {
        "collection": "vault_bge",          # historical name: do not rename, it holds existing data
        "dim": 768,
        "max_seq": 512,
        "search_threshold": 0.55,
        "confidence": (0.80, 0.65),
        "languages": "inglês",
        "summary": "menor e mais rápido, ranqueia com mais contraste: mas monolíngue",
    },
    "BAAI/bge-m3": {
        "collection": "vault_bge_m3",
        "dim": 1024,
        "max_seq": 8192,
        "search_threshold": 0.45,
        "confidence": (0.62, 0.50),
        "languages": "multilíngue (100+)",
        "summary": "acha o que o base não vê, sobretudo em português; escala comprimida",
    },
}

#: Used for any model without a measured profile. Deliberately conservative:
#: an unmeasured model gets the safest floor rather than another model's numbers.
DEFAULT_PROFILE = {
    "collection": "vault_custom",
    "dim": None,
    "max_seq": None,
    "search_threshold": 0.50,
    "confidence": (0.80, 0.65),
    "languages": "desconhecido",
    "summary": "sem calibração medida: limiares são chute conservador",
}


def profile_for(model_name: str) -> dict:
    """Return the retrieval profile for an embedding model.

    Matching is exact first, then case-insensitive on the bare model name, so
    "bge-m3" and "BAAI/bge-m3" resolve to the same profile.
    """
    if model_name in MODEL_PROFILES:
        return MODEL_PROFILES[model_name]
    bare = (model_name or "").rsplit("/", 1)[-1].lower()
    for known, profile in MODEL_PROFILES.items():
        if known.rsplit("/", 1)[-1].lower() == bare:
            return profile
    return DEFAULT_PROFILE


def collection_name_for(model_name: str) -> str:
    """ChromaDB collection holding this model's vectors.

    One collection per model, because their vectors have different dimensions and
    ChromaDB rejects a mismatched insert. Keeping them separate is also what makes
    switching models cheap: both indexes can coexist, so going back is immediate
    instead of a full reindex. Unknown models are slugged rather than sharing a
    bucket, which would reintroduce the dimension clash.
    """
    profile = profile_for(model_name)
    if profile is not DEFAULT_PROFILE:
        return profile["collection"]
    slug = "".join(c if c.isalnum() else "_" for c in (model_name or "custom").lower())
    return f"vault_{slug.strip('_')[:48]}"


def _tem_pesos(pasta: Path) -> bool:
    """Um arquivo de pesos que resolve. A pasta sozinha e o que um download interrompido deixa."""
    return any(p.is_file() for padrao in ("*.safetensors", "pytorch_model*.bin") for p in pasta.rglob(padrao))


def _model_is_cached(model_name: str) -> bool:
    """True when the model's weights are already on disk.

    Checks the Hugging Face hub cache layout (`models--org--name`) under whichever
    root is configured, plus the sentence-transformers cache some versions use.
    """
    roots = []
    for env in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(env):
            roots.append(Path(os.environ[env]))
    hf_home = os.environ.get("HF_HOME")
    roots.append(Path(hf_home) / "hub" if hf_home else Path.home() / ".cache" / "huggingface" / "hub")
    roots.append(Path.home() / ".cache" / "torch" / "sentence_transformers")

    slug = "models--" + model_name.replace("/", "--")
    alt = model_name.replace("/", "_")
    for root in roots:
        try:
            if _tem_pesos(root / slug) or _tem_pesos(root / alt):
                return True
        except (OSError, ValueError):
            # ValueError: a malformed value (embedded null byte) in one of the cache
            # env vars. A bad override must not take startup down with it.
            continue
    return False


def prefer_offline(model_name: str) -> bool:
    """Enable HF offline mode, but only when the weights are actually cached.

    Offline mode exists to stop a hub round-trip on every startup once the model is
    local. Setting it unconditionally is a trap: on a machine where the model was
    never downloaded it forbids the one download that would fix the situation, so
    startup fails identically forever instead of self-healing once.

    Returns True when offline mode was enabled.
    """
    if os.environ.get("HF_HUB_OFFLINE") is not None:
        return os.environ["HF_HUB_OFFLINE"] == "1"   # explicit operator choice wins
    if not model_name:
        return False        # nothing to look for: stay online rather than lock out
    if _model_is_cached(model_name):
        os.environ["HF_HUB_OFFLINE"] = "1"
        return True
    logger.info(
        "Embedding model %s is not cached locally: leaving HF online for this run "
        "so it can be fetched once. Later runs will start offline.", model_name,
    )
    return False


def detect_device() -> str:
    """Return 'cuda', 'mps', or 'cpu' depending on available hardware accelerators."""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        return "cpu"
    except Exception:
        return "cpu"


def _effective_max_seq_length(model_name: str, requested: int | None) -> int | None:
    """Resolve the sequence-length cap to apply, or None for "leave the model alone".

    MODEL_PROFILES already records each model's real input window, and until now that
    field was display-only: cli.py prints it in the model table and nothing else read
    it. It is the one number on hand that can catch a config asking for more than the
    weights can do: raising max_seq_length past a model's trained window does not
    extend the window, it hands the encoder positions its embeddings cannot represent.
    So a request above a *measured* ceiling is clamped down to it. An unmeasured model
    carries max_seq=None (DEFAULT_PROFILE), and a ceiling nobody has verified is not a
    ceiling worth enforcing, so those pass through exactly as configured.
    """
    if not requested or requested <= 0:
        return None
    ceiling = profile_for(model_name).get("max_seq")
    if ceiling and requested > ceiling:
        # Uma vez por par modelo e valor: esta funcao roda a cada carga do modelo, e
        # numa maquina medida em 26/10/2026 o mesmo aviso apareceu 1.055 vezes em 27 dias.
        if (model_name, requested) not in _CLAMPS_JA_AVISADOS:
            _CLAMPS_JA_AVISADOS.add((model_name, requested))
            logger.warning(
                "Configured max_seq_length=%d exceeds %s's %d-token window: clamping to %d "
                "(set embed_max_seq_length to %d to silence this)",
                requested, model_name, ceiling, ceiling, ceiling,
            )
        return ceiling
    return requested


#: Chars per token to assume when converting a token ceiling into a character
#: budget. Deliberately a FLOOR, not an average: for the ratio to protect
#: anything it has to hold for the densest text in the corpus, and dense text
#: tokenizes at fewer characters per token. Portuguese and code-heavy markdown
#: both sit below the ~4.0 that English prose averages, so 3.0 leaves margin.
_CHARS_PER_TOKEN_FLOOR = 3.0


def effective_chunk_chars(model_name: str, requested_chars: int,
                          max_seq_length: int | None) -> int:
    """Clamp a character-sized chunk to what the model's token window can hold.

    Chunk size is configured in characters because chunk_text splits on
    characters; the model's limit is in tokens. Nothing reconciled the two, so a
    4000-character chunk: around 1000 English tokens, more in Portuguese: was
    fine under bge-m3's window and silently cut in half under bge-base-en-v1.5,
    whose window is 512. That is the very bug chunking exists to fix, returning
    at a smaller scale: the tail of every chunk simply never reaches the index.

    Returns the character budget to actually chunk with.
    """
    ceiling = _effective_max_seq_length(model_name, max_seq_length)
    if not ceiling or requested_chars <= 0:
        return requested_chars
    budget = int(ceiling * _CHARS_PER_TOKEN_FLOOR)
    if budget < requested_chars:
        logger.info(
            "Chunk size %d chars exceeds what %s can embed at %d tokens: "
            "chunking at %d chars instead",
            requested_chars, model_name, ceiling, budget,
        )
        return budget
    return requested_chars


def _is_out_of_memory(exc: BaseException) -> bool:
    """True for an accelerator out-of-memory failure.

    Three tiers, narrowest first, because a false positive here is expensive:
    the caller's response is to move the model to cpu permanently, so anything
    this wrongly accepts leaves the process quietly ~20x slower with only a log
    line to explain it.

    1. isinstance against torch's real exception, but only if torch is ALREADY
       imported. sys.modules is consulted rather than `import torch` so the
       module keeps its lazy-import discipline and still works where torch is
       absent: and if we are far enough along to be encoding on a GPU, torch is
       loaded by definition.
    2. Class name, for accelerator backends that define their own.
    3. Message text: needed because older torch raised a plain RuntimeError
       ("CUDA out of memory. Tried to allocate ..."): but requiring an
       accelerator to be named alongside the phrase. A bare "out of memory" from
       anywhere else in the stack used to be enough to trigger the fallback.
    """
    import sys
    torch = sys.modules.get("torch")
    if torch is not None:
        for name in ("OutOfMemoryError",):
            exc_type = getattr(torch.cuda, name, None) if hasattr(torch, "cuda") else None
            if exc_type is not None and isinstance(exc, exc_type):
                return True
    if type(exc).__name__ in ("OutOfMemoryError", "CudaOutOfMemoryError"):
        return True
    text = str(exc).lower()
    if "out of memory" not in text:
        return False
    return any(tag in text for tag in ("cuda", "gpu", "hip", "mps", "device"))


#: Serializa todo trabalho de torch na GPU da Apple (MPS) neste processo. Um Mac
#: caiu tres vezes com falha de Metal dentro do PyTorch, e o daemon roda agenda,
#: buscas do MCP e reindex em threads diferentes: duas chamadas simultaneas no
#: MPS sao a hipotese principal (nao medida). CPU e CUDA nao passam por aqui.
_TRAVA_MPS = threading.Lock()


def _com_trava(dispositivo, fn, *a, **k):
    """Chama `fn(*a, **k)`; com dispositivo "mps", segurando `_TRAVA_MPS`."""
    if str(dispositivo or "").lower() == "mps":
        with _TRAVA_MPS:
            return fn(*a, **k)
    return fn(*a, **k)


class EmbedderSentenceTransformer:
    """Embedder do BGE sobre sentence-transformers, sem depender do ChromaDB.

    Existia como subclasse de `chromadb...SentenceTransformerEmbeddingFunction`.
    O indice SQLite so precisa de um callable que transforme textos em vetores,
    e herdar do chromadb mantinha a dependencia (e o custo de importa-lo, de
    segundos por invocacao da CLI) so para isso. O comportamento que o resto do
    codigo usa foi mantido:

    - `models`: cache de classe, uma instancia do SentenceTransformer por nome de
      modelo. E a unica referencia que segura os pesos; `gpu.release_embeddings`
      o esvazia para devolver a placa.
    - o teto de sequencia e o de lote chegam ao modelo. Nenhum dos dois passa pelo
      construtor do SentenceTransformer (que nao os aceita): `max_seq_length` e
      propriedade do modelo, e `batch_size` so entra por `.encode()`.
    - `name()`, `embed_documents`, `embed_query` e `default_space()` para quem
      ainda trata isto como uma funcao de embedding no estilo do Chroma.
    """

    #: Um SentenceTransformer por nome de modelo, compartilhado por todos os
    #: embedders daquele modelo.
    models: dict[str, Any] = {}

    def __init__(self, model_name: str, device: str = "cpu",
                 normalize_embeddings: bool = True,
                 max_seq_length: int | None = None, batch_size: int | None = None):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.device = device
        self.normalize_embeddings = normalize_embeddings
        self.max_seq_length = max_seq_length or None
        self.batch_size = batch_size or None
        if model_name not in self.models:
            self.models[model_name] = SentenceTransformer(
                model_name_or_path=model_name, device=device)
        self._model = self.models[model_name]
        if self.max_seq_length:
            # O modelo e compartilhado por nome: isto muda o unico existente.
            # O teto e reafirmado a cada encode (ver `_encode`) porque quem
            # construiu por ultimo nao pode decidir sozinho para todos.
            self._model.max_seq_length = self.max_seq_length

    @staticmethod
    def name() -> str:
        return "sentence_transformer"

    def default_space(self) -> str:
        return "cosine"

    def _encode(self, documents: list[str]):
        import numpy as np

        encode_kwargs = {}
        if self.batch_size:
            encode_kwargs["batch_size"] = self.batch_size
        # Re-assert the cap here, not only at construction. Every embedder over
        # one model shares its SentenceTransformer instance, so setting the cap
        # only in __init__ let the last one constructed silently decide the
        # sequence length for all of them. Applying it per encode makes each get
        # its own cap whoever built last, and costs an attribute compare on a
        # path that is about to run a transformer.
        if self.max_seq_length and getattr(self._model, "max_seq_length", None) != self.max_seq_length:
            self._model.max_seq_length = self.max_seq_length
        vectors = _com_trava(
            self.device, self._model.encode,
            documents,
            convert_to_numpy=True,
            normalize_embeddings=self.normalize_embeddings,
            **encode_kwargs,
        )
        return [np.array(v, dtype=np.float32) for v in vectors]

    def __call__(self, input):
        try:
            return self._encode(list(input))
        except Exception as e:
            # make_bge_embedding_function's fallback only covers OOM while the
            # weights are being *placed*. The OOM that motivated these limits hit
            # mid-reindex: inside encode, where nothing caught it and the reindex
            # died with the vault half indexed. The caps above are the actual fix;
            # this is the net under them, because how much VRAM is free depends on
            # what else is running (llama.cpp shares this GPU) and no static cap is
            # right on every machine. One move to cpu, permanent for this process:
            # a retry on the same device is the same failure, and a model that
            # bounces back to the GPU per call would just OOM again on the next one.
            if self.device == "cpu" or not _is_out_of_memory(e):
                raise
            # ERROR, not WARNING, and it says what the consequence is. This
            # is the one branch that permanently changes how fast the whole
            # process runs; a line that reads as routine is how a machine
            # ends up mysteriously an order of magnitude slower with nobody
            # able to say when it started.
            logger.error(
                "Embedding encode ran out of memory on %s (%s). Moving the model to "
                "cpu PERMANENTLY for this process: embedding will be far slower "
                "until it restarts. Lower embed_batch_size or embed_max_seq_length, "
                "or free the accelerator, to avoid this.", self.device, e,
            )
            _com_trava(self.device, self._model.to, "cpu")
            self.device = "cpu"
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:
                pass    # freeing the cache is opportunistic; failing to is not fatal
            return self._encode(list(input))

    def embed_documents(self, input):
        return self(input)

    def embed_query(self, input):
        return self([input])[0] if isinstance(input, str) else self(list(input))


#: Valores aceitos em `embed_device`. "auto" e o comportamento historico:
#: usar o acelerador que existir.
DISPOSITIVOS = ("auto", "cpu", "cuda", "mps")


def resolver_dispositivo(preferencia: str | None = "auto") -> str:
    """Traduz a preferencia de config no dispositivo a usar.

    `detect_device()` responde o que EXISTE na maquina. Esta funcao responde o
    que se QUER usar, que e outra pergunta, e a separacao importa: pedir CPU
    numa maquina com CUDA e uma escolha legitima, nao um engano a ser corrigido.

    ## Por que isto existe

    Nesta maquina o BGE-m3 e o llama-server nao cabem juntos nos 16 GB da
    placa: o BGE segurava 3364 MiB e o segundo a carregar morria em
    `cudaMalloc`. A solucao em uso desde 09/09/2026 e um drop-in de systemd com
    `CUDA_VISIBLE_DEVICES=`, e o comentario dele explica por que foi preciso
    chegar a esse ponto: *"detect_device() escolhe cuda sempre que
    torch.cuda.is_available(), e nao le nenhuma variavel propria, entao esconder
    a placa e o unico jeito sem tocar no codigo"*.

    Esconder a placa do processo inteiro e um instrumento grosso: apaga a GPU
    para tudo que rodar ali, nao so para o encoder. Um campo de config faz a
    mesma coisa com a pontaria certa.

    Preferencia desconhecida cai em "auto" com aviso, em vez de levantar: um
    erro de digitacao no config nao pode deixar a busca sem embedder.
    """
    escolha = (preferencia or "auto").strip().lower()
    if escolha not in DISPOSITIVOS:
        logger.warning("embed_device=%r nao e um valor conhecido %s; usando auto",
                       preferencia, list(DISPOSITIVOS))
        escolha = "auto"
    if escolha == "auto":
        return detect_device()
    return escolha


_BLOQUEIO_DO_WINDOWS = ("Application Control", "WinError 4551", "4551",
                        "Controle de Aplicativo")


def _importar_sentence_transformers():
    import sentence_transformers  # noqa: F401  (puxa o torch e as DLLs dele)


def explicar_falha_de_import(e: BaseException) -> str:
    """O que dizer quando o BGE nao importa, sem esconder a causa.

    O chromadb troca QUALQUER ImportError por "The sentence_transformers python
    package is not installed", sem encadear a causa. Num Windows de 02/10/2026
    a causa era o Smart App Control bloqueando `torch\\_C...pyd`: pacote
    instalado, DLL proibida de carregar. Reinstalar nao resolve isso, e a frase
    do chromadb mandava reinstalar.
    """
    texto = f"{type(e).__name__}: {e}"
    if any(m in str(e) for m in _BLOQUEIO_DO_WINDOWS):
        return ("embedding model unavailable: Windows blocked a native PyTorch DLL "
                "(Smart App Control or App Control for Business). The package IS "
                "installed; reinstalling will not help. Allow the DLLs under the "
                f"venv's torch folder or disable the policy. Original error: {texto}")
    return f"embedding model unavailable: could not import sentence_transformers ({texto})"


def make_bge_embedding_function(model_name: str, max_seq_length: int | None = None,
                                batch_size: int | None = None,
                                device: str | None = "auto"):
    """Build the BGE embedding function (a plain callable over sentence-transformers).

    Uses normalize_embeddings=True,
    which is required for BGE models to produce correct cosine similarities.
    Automatically selects CUDA when available.

    max_seq_length and batch_size cap what a single encode call asks of the device.
    Transformer attention costs batch x seq^2, so bge-m3's advertised 8192-token
    window at .encode()'s default batch of 32 is enough to exhaust a 16 GB card
    partway through a reindex: observed in production. Both default to None,
    meaning "leave the model's own default alone", so every caller that predates
    them behaves exactly as before.
    """
    # Importado aqui, e com a causa preservada: um ImportError por DLL bloqueada
    # nao pode virar "not installed" (ver explicar_falha_de_import).
    try:
        _importar_sentence_transformers()
    except Exception as e:
        raise RuntimeError(explicar_falha_de_import(e)) from e
    max_seq_length = _effective_max_seq_length(model_name, max_seq_length)
    batch_size = batch_size or None

    def build(on_device: str):
        """One construction attempt. Both call sites below go through here so the
        cpu fallback cannot drift into loading the model without the limits: an
        unlimited cpu encode is slower than the failure it replaced, not safer."""
        if max_seq_length is None and batch_size is None:
            return EmbedderSentenceTransformer(
                model_name=model_name, device=on_device, normalize_embeddings=True)
        return EmbedderSentenceTransformer(
            model_name=model_name, device=on_device, normalize_embeddings=True,
            max_seq_length=max_seq_length, batch_size=batch_size)

    device = resolver_dispositivo(device)
    if device == "mps":
        # Apple Silicon MPS safety guard (DC-47): cap sequence length to 1024 and batch to 16
        # when not explicitly configured, preventing buffer allocation faults in unified memory.
        if max_seq_length is None:
            max_seq_length = 1024
        if batch_size is None:
            batch_size = 16

    logger.info("Loading BGE model: %s (device=%s, max_seq_length=%s, batch_size=%s)",
                model_name, device, max_seq_length or "model default",
                batch_size or "model default")
    try:
        return build(device)
    except Exception as e:
        # detect_device() only checks whether CUDA/MPS *exists*, not whether
        # there's free memory for it right now: a concurrently-running
        # llama.cpp server (this project's own local-LLM mode) can leave next
        # to nothing free, and every retry would hit the exact same OOM
        # forever since _ensure_ready() just calls this again unchanged. Fall
        # back to CPU once rather than leaving search permanently broken.
        if device == "cpu":
            raise
        # Vale tambem para quem PEDIU um dispositivo que a maquina nao tem: o
        # config e do usuario e pode viajar entre maquinas, entao um
        # `embed_device: cuda` num laptop sem placa cai para cpu com aviso em
        # vez de deixar a busca sem embedder.
        logger.warning("BGE load failed on %s (%s): falling back to cpu", device, e)
        return build("cpu")


BACKENDS = ("auto", "torch", "llamacpp")


def resolver_backend(cfg) -> str:
    """"torch" ou "llamacpp": o que o config pede, com "auto" resolvido.

    "auto" escolhe o llama.cpp so quando binario e GGUF existem de verdade. Um
    valor desconhecido cai em "auto" com aviso, como `resolver_dispositivo`.
    """
    escolha = (getattr(cfg, "embed_backend", "auto") or "auto").strip().lower()
    if escolha not in BACKENDS:
        logger.warning("embed_backend=%r nao e um valor conhecido %s; usando auto",
                       escolha, list(BACKENDS))
        escolha = "auto"
    if escolha != "auto":
        return escolha
    from . import embed_llama
    return "llamacpp" if embed_llama.configurado(cfg) else "torch"


def usa_a_placa(cfg) -> bool:
    """O BGE vai carregar na CUDA neste processo (o llama.cpp e outro processo e nao disputa)."""
    return resolver_backend(cfg) == "torch" and resolver_dispositivo(getattr(cfg, "embed_device", "auto")) == "cuda"


class _Carga:
    """Uma carga de embedder em andamento, numa thread propria.

    A carga do SentenceTransformer nao tem prazo: num disco lento, com os pesos
    num OneDrive "so na nuvem" ou com a rede da Hugging Face pendurada, ela nunca
    volta, e tudo que precisa do indice espera atras dela (o `heartbeat`
    inclusive, que e quem deveria dizer o que esta acontecendo). Uma thread nao se
    mata, entao o prazo nao cancela a carga: ele solta quem espera, e a proxima
    chamada continua esperando ESTA carga em vez de iniciar outra, que dobraria a
    memoria do modelo.
    """

    def __init__(self, fabrica):
        self.resultado = None
        self.erro: BaseException | None = None
        self.pronta = threading.Event()
        threading.Thread(target=self._rodar, args=(fabrica,), daemon=True,
                         name="carga-do-embedder").start()

    def _rodar(self, fabrica):
        try:
            self.resultado = fabrica()
        except BaseException as e:    # entregue a quem espera, qualquer que seja
            self.erro = e
        finally:
            self.pronta.set()


_CARGAS: dict[tuple, _Carga] = {}
_CARGAS_LOCK = threading.Lock()


def carregar_com_prazo(chave: tuple, fabrica, prazo_s: float | None):
    """Roda `fabrica()` com prazo. Sem prazo (0 ou None), e a chamada direta de sempre."""
    if not prazo_s or prazo_s <= 0:
        return fabrica()
    with _CARGAS_LOCK:
        carga = _CARGAS.get(chave)
        if carga is None:
            carga = _CARGAS[chave] = _Carga(fabrica)
    if not carga.pronta.wait(prazo_s):
        raise TimeoutError(
            f"a carga do modelo de embeddings passou de {prazo_s:g} s e segue em andamento; "
            "a proxima chamada continua esperando por ela (embed_load_timeout_sec muda o prazo)")
    with _CARGAS_LOCK:
        if _CARGAS.get(chave) is carga:
            del _CARGAS[chave]
    if carga.erro is not None:
        raise carga.erro
    return carga.resultado


def construir_embedding_function(cfg, torch_builder):
    """A funcao de embedding do backend configurado.

    `torch_builder` e o `make_bge_embedding_function` que o chamador usa: o vault
    passa o dele, e os testes que o substituem la continuam valendo.
    """
    if resolver_backend(cfg) == "llamacpp":
        from .embed_llama import LlamaCppEmbeddingFunction
        return LlamaCppEmbeddingFunction(cfg)
    chave = ("torch", cfg.bge_model, getattr(cfg, "embed_device", "auto"))
    return carregar_com_prazo(
        chave,
        lambda: torch_builder(cfg.bge_model, max_seq_length=cfg.embed_max_seq_length,
                              batch_size=cfg.embed_batch_size,
                              device=getattr(cfg, "embed_device", "auto")),
        getattr(cfg, "embed_load_timeout_sec", 600))


_CLAMPS_JA_AVISADOS: set[tuple[str, int]] = set()


def sem_surrogatos(texto: str) -> str:
    """Tira os caracteres substitutos soltos (U+D800 a U+DFFF) de um texto.

    Texto extraido de PDF com fonte quebrada traz esses caracteres, e o tokenizador
    nao os aceita: levanta `TypeError: TextEncodeInput must be Union[...]`, que nao
    diz qual era o problema. Reproduzido em 26/10/2026 com `"a\\ud800b"`. O arquivo
    inteiro ficava fora da busca por causa de um caractere."""
    if not isinstance(texto, str):
        return texto
    return texto.encode("utf-8", "ignore").decode("utf-8")


def texto_indexavel(texto: str) -> str:
    """O texto como o indice o aceita: sem substitutos soltos e sem NUL.

    Um NUL (U+0000) no meio de um documento corrompe o FTS5 que o ChromaDB mantem
    no proprio SQLite, e o dano aparece no `add`, sem concorrencia: medido em
    26/10/2026 com o chromadb 1.5.9, um documento de 12 caracteres com NUL no meio
    deixa `integrity-check` em "database disk image is malformed". NUL no fim do
    texto nao faz mal, no meio e no inicio fazem. Texto extraido de PDF traz NUL de
    glifo sem mapa (1 de 396 PDFs desta maquina). Vira espaco, para nao colar as
    palavras vizinhas. O indice SQLite proprio aceita o NUL, mas o texto fica
    igual nos dois backends."""
    if not isinstance(texto, str):
        return texto
    return sem_surrogatos(texto).replace("\x00", " ")


def chunk_text(text: str, max_chars: int = 4000, overlap: int = 200) -> list[str]:
    """Split text into overlapping chunks for better embedding coverage of long documents.

    Used by IngestManager for external files that exceed the effective embedding window.
    Short texts (≤ max_chars) are returned as a single-element list unchanged.

    Neither size is trusted, because both arrive from user-editable config
    (ingest_chunk_size/ingest_chunk_overlap, vault_chunk_size/vault_chunk_overlap).
    An overlap at or above max_chars makes the stride `max_chars - overlap` zero or
    negative and the loop then appends forever: chunk_text("x" * 10000, 100, 100)
    grew until the OOM killer took the process (exit 137). A typo in a config file
    must not be able to do that, so the overlap is clamped to half of max_chars : 
    half rather than max_chars-1 because a stride of 1 character is barely less
    ruinous than a stride of 0, just slower to notice.
    """
    if max_chars <= 0:
        logger.warning("chunk_text got max_chars=%d: returning the text unsplit", max_chars)
        return [text]
    if len(text) <= max_chars:
        return [text]
    if not 0 <= overlap <= max_chars // 2:
        clamped = max(0, min(overlap, max_chars // 2))
        logger.warning(
            "chunk_text overlap=%d is out of range for max_chars=%d: clamping to %d",
            overlap, max_chars, clamped,
        )
        overlap = clamped
    chunks: list[str] = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + max_chars])
        # Stop as soon as a chunk reaches the end of the text. Without this the loop
        # takes one more stride and emits a tail that lies wholly inside the previous
        # chunk's overlap: chunk_text("x" * 7601) returned lengths [4000, 3801, 1],
        # and that 1-character duplicate became its own ChromaDB row with its own
        # embedding: a full vector of index spent on content its predecessor
        # already covers, and a spurious near-empty result competing in search.
        if start + max_chars >= len(text):
            break
        start += max_chars - overlap
    return chunks


# Um corte de linha em cada 1/_CORTE_K linhas, sorteado pelo hash do texto da linha.
_CORTE_K = 2
# Antes de cortar, o trecho proprio ja tem pelo menos esta fracao do teto.
_CORTE_MINIMO = 0.8


def _linha_de_corte(linha: str) -> bool:
    """A linha fecha trecho? Decide so pelo texto dela, igual em todo processo.

    blake2b e nao `hash()`: o `hash` de str muda a cada processo
    (PYTHONHASHSEED), e o daemon e o reindex da noite cortariam a mesma nota
    em lugares diferentes, sem nunca reaproveitar um vetor.
    """
    digest = hashlib.blake2b(linha.encode("utf-8", "surrogatepass"), digest_size=4).digest()
    return int.from_bytes(digest, "big") % _CORTE_K == 0


def chunk_text_em_linha(text: str, max_chars: int = 4000, overlap: int = 200) -> list[str]:
    """Corta em fim de linha, num ponto que depende so do texto em volta.

    `chunk_text` corta a cada `max_chars - overlap` caracteres contados do
    comeco. Uma edicao no meio de uma nota grande muda o texto de todo trecho
    depois dela, e o reaproveitamento de vetor do `index_note` so pega os de
    antes. Medido em 10/12/2026 numa nota de 2,07 milhoes de caracteres
    editada a 39,4% do texto: 719 trechos, 436 a reembutir. Com este corte, 795
    trechos e 1 a reembutir. No vault inteiro do PC (81.529 notas), 3,1% de
    trechos a mais; 73,9% das notas cabem num trecho so e ficam iguais.

    Regras, todas deterministicas:
    - texto que cabe em `max_chars` volta inteiro, como no `chunk_text`;
    - cada trecho proprio tem no maximo `max_chars - overlap` caracteres e
      fecha no fim de uma linha sorteada por `_linha_de_corte`, depois de ter
      `_CORTE_MINIMO` do teto; sem linha sorteada, fecha na ultima linha que
      cabe; linha maior que o teto e cortada em pedacos do teto;
    - cada trecho depois do primeiro comeca com o fim do anterior, ate
      `overlap` caracteres, a partir de um comeco de linha quando ha um
      nessa janela.
    Juntando os trechos proprios volta o texto inteiro, sem perda.
    """
    if max_chars <= 0:
        logger.warning("chunk_text_em_linha got max_chars=%d: returning the text unsplit", max_chars)
        return [text]
    if len(text) <= max_chars:
        return [text]
    overlap = max(0, min(overlap, max_chars // 2))
    proprios = _trechos_proprios_em_linha(text, max_chars - overlap)
    trechos = [proprios[0]]
    for anterior, proprio in zip(proprios, proprios[1:]):
        cauda = anterior[-overlap:] if overlap else ""
        quebra = cauda.find("\n")
        if 0 <= quebra < len(cauda) - 1:
            cauda = cauda[quebra + 1:]
        trechos.append(cauda + proprio)
    return trechos


def _trechos_proprios_em_linha(text: str, teto: int) -> list[str]:
    """Os trechos sem a sobreposicao: juntos, sao o texto inteiro."""
    minimo = int(teto * _CORTE_MINIMO)
    proprios: list[str] = []
    atual = ""
    for linha in text.splitlines(keepends=True):
        while len(linha) > teto:
            if atual:
                proprios.append(atual)
                atual = ""
            proprios.append(linha[:teto])
            linha = linha[teto:]
        if atual and len(atual) + len(linha) > teto:
            proprios.append(atual)
            atual = ""
        atual += linha
        if len(atual) >= minimo and _linha_de_corte(linha):
            proprios.append(atual)
            atual = ""
    if atual:
        proprios.append(atual)
    return proprios
