"""Liga o pacote `recuperacao` ao `search_vault`: indice lexico do vault, reordenador, e quando usar.

## A regra, e por que ela e esta

Medido no vault real (ENRIQUECIMENTO.md, item 1), 60 perguntas parafraseadas:

| modo | R@1 | MRR@10 |
|---|---|---|
| denso (o que havia) | 0,433 | 0,533 |
| hibrido RRF sem reordenador | 0,250 | 0,420 |
| hibrido RRF + reordenador | 0,717 | 0,762 |

A fusao RRF sozinha **piora** a pergunta de gente: o ruido lexico empurra o
acerto denso para baixo. Por isso ela nao e usada. Sem o reordenador (modelo
nao baixado, placa sem espaco, config desligada, em pausa na CPU do Mac, ou com erro no
meio da busca), as duas listas se alternam, a densa primeiro: o primeiro lugar e
sempre o da densa. Com ele, os candidatos saem dessa mesma lista alternada.

Antes a busca ficava so densa nesse caso. Medido em 16/12/2026 numa copia do vault
do gss, resposta certa entre os 10 primeiros, sem reordenador:

| pergunta | so densa | RRF | alternada |
|---|---|---|---|
| 36 perguntas de gente | 35 | 33 | 36 |
| 60 transcricoes, duas palavras comuns do assunto | 20 | 47 | 52 |
| 60 transcricoes, frase do meio | 30 | 55 | 54 |

As perguntas sobre transcricao foram tiradas do proprio texto, o que favorece o
lexico; as de gente, nao.

O reordenador ordena os candidatos e, quando ha mais candidatos que o limite,
decide tambem quais saem: na GPU (20 candidatos) a pergunta de duas palavras
comuns acha 39 das 60 transcricoes, e nao 52.

## Onde vale

Escopos `all`, `notes`, `notes+external` e `external` (este com o seu proprio
indice), sem `graph` e sem `client`: fundir uma lista filtrada com outra sem
filtro devolveria o que o filtro existe para tirar. Em `all` e `notes+external`
a lista lexica so tem notas do vault, entao o arquivo ingerido divide o lugar com
elas. Medido em 16/12/2026, `notes+external` sem reordenador, 10 primeiros: 60
frases de arquivos ingeridos caem de 36 para 32, e 60 transcricoes por duas
palavras comuns sobem de 15 para 52.

Passam por aqui `search_vault`, os cartoes, a CLI e a busca do painel. `VaultManager.search` continua
densa para quem a usa por dentro: o merger decide fusao de notas pela
similaridade, e um acerto so lexico nao tem similaridade.

## O reordenador

`busca_reordenador_dispositivo`: "auto" usa a GPU se houver 1,5 GB livres na
hora de carregar, e senao desliga a reordenacao (em CPU ela custou 5,8 s por
consulta). "cuda" ou "cpu" forcam. O modelo nunca e baixado no meio de uma
busca: se nao estiver no cache local, a busca sai sem ele e o `doctor` diz.

De uma nota longa ele le o comeco e o trecho que casou com a pergunta
(`ranqueamento.trecho`), e nao so o comeco.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from .notes import ler_nota as _texto_da_nota
from .notes import pasta_da_nota

logger = logging.getLogger("busca_hibrida")

_FM = re.compile(r"^---\n.*?\n---\n?", re.S)
_CLIENTE = re.compile(r"^client:[ \t]*[\"']?(.*?)[\"']?[ \t]*$", re.M)
_TITULO = re.compile(r"^title:\s*[\"']?(.*?)[\"']?\s*$", re.M)
# So o titulo e as linhas de lista e em branco logo abaixo dele. Ate 29/12/2026 ia ate o proximo `## ` ou o
# fim do arquivo, e o texto anexado depois do bloco (vault_update_note) saia do indice lexico e do texto do
# reordenador junto com os links. `linker.add_related_links` acha o fim do bloco pela mesma regra.
_RELATED = re.compile(r"\n## Related\n(?:[ \t]*[-*+][ \t][^\n]*(?:\n|\Z)|[ \t]*\n)*")

#: Nao reescanear o disco a cada busca: 10 mil stats custam ~0,1 s.
INTERVALO_SINCRONIA = 30.0
#: Quanto uma busca espera a sincronia vencida antes de responder com o indice que tem.
ESPERA_SINCRONIA = 1.0

_estado = {"indice": None, "sincronizado_em": 0.0, "reordenador": None, "motivo_sem_reordenador": ""}
_trava = threading.Lock()


def ler_nota(caminho: Path, tirar_related: bool = True) -> tuple[str, str]:
    """(titulo, corpo) sem frontmatter e sem o bloco `## Related` injetado pelo relink.

    O Related sai porque e lista de nomes de OUTRAS notas: na primeira medicao,
    o topo denso de uma pergunta sobre contencao de GPU foi uma nota cujo trecho
    casado era so o Related apontando para a nota certa.
    """
    t = _texto_da_nota(caminho)
    fm = _FM.match(t)
    titulo = caminho.stem
    if fm:
        m = _TITULO.search(fm.group(0))
        if m and m.group(1).strip():
            titulo = m.group(1).strip()
        t = t[fm.end():]
    if tirar_related:
        t = _RELATED.sub("\n", t)
    return titulo, t


def _ficha(cfg, rel: str, raiz: Path) -> dict:
    """`subkind` e `client` de um acerto so lexico, da nota: saia sempre "curated" e sem cliente."""
    from .notes import classificar_subtipo, client_slug
    try:
        texto = _texto_da_nota(raiz / rel)
    except OSError:
        texto = ""
    fm = _FM.match(texto)
    m = _CLIENTE.search(fm.group(0)) if fm else None
    return {"subkind": classificar_subtipo(rel, texto),
            "client": client_slug(m.group(1), getattr(cfg, "client_aliases", None)) if m else ""}


def ligado(cfg) -> bool:
    return bool(getattr(cfg, "busca_hibrida", True))


def aplicavel(cfg, scope: str, graph: str, client: str) -> bool:
    return ligado(cfg) and not graph and not client and (scope or "all") in ("all", "notes", "external", "notes+external")


_FONTE_GRAFO = re.compile(r"^source:[ \t]*[\"']?graph_build[\"']?[ \t]*$", re.M)


def _e_gerada(caminho: Path) -> bool:
    """Nota gerada pelo graph_build: `source: graph_build` no frontmatter, lido nos primeiros 600 caracteres.

    A marca, e nao a palavra: ate 22/12/2026 bastava `graph_build` aparecer nesses 600 caracteres, e a nota
    escrita a mao SOBRE o graph_build entrava vazia no indice lexico (achado I15 de 19/12/2026). O artigo de
    grafo sem carimbo sai pela pasta, em `sincronizar`.
    """
    try:
        with caminho.open(encoding="utf-8", errors="ignore") as f:
            cabeca = f.read(600)
    except OSError:
        return False
    if not cabeca.startswith("---\n"):
        return False
    fim = cabeca.find("\n---", 3)
    return bool(_FONTE_GRAFO.search(cabeca if fim == -1 else cabeca[:fim]))


def _abrir(cfg):
    """So abre o indice, sem sincronizar: quem sincroniza e `_indice` ou `sincronizar`.

    Separado porque `sincronizar()` sem indice chamava `_indice()`, que ja
    sincronizava por conta propria, e a primeira sincronia rodava duas vezes
    (pego pelo teste da sincronia externa, que conta o que foi gravado).
    """
    from . import raiz_vault
    from .ranqueamento import IndiceLexico

    with _trava:
        if _estado["indice"] is None:
            raiz_vault.garantir(cfg.vault)  # abrir cria .lexico/ com os pais: recriaria um vault ausente
            _estado["indice"] = IndiceLexico(Path(cfg.vault) / ".lexico" / "indice.sqlite3")
        return _estado["indice"]


def _indice(cfg):
    """O indice lexico das notas; vencido, sincroniza em fundo e responde com o que ja tem.

    Sincronizar e andar pelo vault e fazer um stat em cada nota. Sozinho custa
    0,05 s no gss; com outra thread do daemon ocupada em Python puro (o passe de
    saude do vault, ~20 s a cada 10 min) cada chamada ao sistema espera a vez do
    GIL, e a mesma caminhada levou 27,3 s (medido em 10/12/2026, 3.473 notas,
    processo a parte com uma thread ocupada ao lado). A busca que caia nessa
    sincronia esperava o passe inteiro: 12,9 s numa busca as 00:55:26, que
    terminou junto com o passe. So a primeira sincronia do processo (o
    aquecimento da partida, ou a primeira busca) e feita na hora.

    A busca espera a sincronia em fundo por no maximo `ESPERA_SINCRONIA`: sem espera nenhuma, a nota gravada
    depois da ultima busca nao aparecia pelas palavras na primeira busca seguinte, que e a de uma rotina diaria
    que grava e confere.
    """
    idx = _abrir(cfg)
    with _trava:
        ja_sincronizou = _estado["sincronizado_em"] > 0
        precisa = time.time() - _estado["sincronizado_em"] > INTERVALO_SINCRONIA
    if precisa:
        if ja_sincronizou:
            _sincronizar_em_fundo(cfg, idx)
            fio, desde = _sincronia_atual
            if fio is not None:
                # contado do inicio da sincronia: varias buscas seguidas (os cartoes) nao somam a espera
                fio.join(timeout=max(0.0, desde + ESPERA_SINCRONIA - time.monotonic()))
        else:
            sincronizar(cfg, idx)
    return idx


_sincronizando = threading.Lock()
#: (thread, inicio) da ultima sincronia em fundo: a busca simultanea espera a que ja esta andando.
_sincronia_atual: tuple[threading.Thread | None, float] = (None, 0.0)


def _sincronizar_em_fundo(cfg, idx) -> bool:
    """Uma sincronia por vez numa thread; False se ja ha uma andando."""
    global _sincronia_atual
    if not _sincronizando.acquire(blocking=False):
        return False

    def roda():
        try:
            sincronizar(cfg, idx)
        except Exception as e:  # noqa: BLE001 (a proxima busca vencida tenta de novo)
            logger.warning("sincronia do indice lexico em fundo falhou: %s", e)
        finally:
            _sincronizando.release()

    fio = threading.Thread(target=roda, name="lexico-em-fundo", daemon=True)
    fio.start()
    _sincronia_atual = (fio, time.monotonic())
    return True


def sincronizar(cfg, idx=None) -> dict:
    """Poe o indice lexico em dia com as notas escritas a mao (gerada fica de fora)."""
    from .listagem_vault import notas_do_vault
    from .notes import classificar_caminho

    # `is None`, e nao `or`: IndiceLexico tem __len__, entao um indice VAZIO e
    # falso, e `idx or _indice(cfg)` recursava _indice -> sincronizar -> _indice
    # ate estourar a pilha. Era exatamente o caso da primeira busca de um vault
    # novo, que caia para densa em silencio. Achado pelo teste, antes de rodar.
    if idx is None:
        idx = _abrir(cfg)
    raiz = Path(cfg.vault)
    docs = []
    for rel in notas_do_vault(cfg):
        p = raiz / rel
        # A mesma regra da densa. Os relatorios antigos do graph_build nao tem a marca que `_e_gerada` procura:
        # 557 das 3.471 notas com texto no indice do gss (16/12/2026) eram deles, e `notes+external` existe para
        # deixar o gerado de fora.
        if "/graphs/" in f"/{rel}" or classificar_caminho(rel)[0] == "generated":
            continue
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        def ler(p=p):
            if _e_gerada(p):
                return ("", "")
            return ler_nota(p)
        docs.append((rel, m, ler))
    r = idx.atualizar(docs)
    with _trava:
        _estado["sincronizado_em"] = time.time()
    return r


def esquecer_caminho(cfg, rel: str) -> None:
    """Tira uma nota do indice lexico ja, sem esperar a proxima sincronia."""
    try:
        # So se ja estiver aberto: abrir criaria .lexico/ num vault que nem usa
        # a busca hibrida, e um indice aberto depois sincroniza de qualquer jeito.
        with _trava:
            idx = _estado["indice"]
        if idx is not None:
            idx.remover(rel)
    except Exception as e:  # noqa: BLE001 - a sincronia seguinte resolve
        logger.debug("indice lexico nao tirou %s: %s", rel, e)


# ── arquivos ingeridos (scope external) ─────────────────────────────────────
#
# O indice lexico de cima so conhece nota do vault. Arquivo ingerido de fora
# (ingest_folder) nao esta no disco do vault e reextrair PDF ou docx a cada
# sincronia seria caro; o texto de cada pedaco ja esta no ChromaDB. Este segundo
# indice e montado a partir dele, pedaco por pedaco, e a versao de cada pedaco e
# o `ingested_at` que o ingest grava. Medido no teste ponta a ponta de 27/09: a
# busca externa, so densa, pos uma captura de tela na posicao 6 para uma frase
# que estava nela.

_PEDACO = re.compile(r"::chunk_\d+$")
_PAGINA = 2000


def _versao(meta: dict) -> float:
    try:
        return datetime.fromisoformat(str(meta.get("ingested_at", ""))).timestamp()
    except ValueError:
        return 0.0


def _abrir_externo(vault):
    from . import raiz_vault
    from .ranqueamento import IndiceLexico

    with _trava:
        if _estado.get("indice_externo") is None:
            raiz_vault.garantir(vault.cfg.vault)
            _estado["indice_externo"] = IndiceLexico(Path(vault.cfg.vault) / ".lexico" / "externo.sqlite3")
        return _estado["indice_externo"]


def _indice_externo(vault):
    """O indice externo como esta, disparando a sincronia em segundo plano se vencida.

    Nunca sincroniza dentro da busca. Medido na copia do indice real: a
    PRIMEIRA sincronia de 26.905 pedacos levou 183 s, o que estouraria a
    chamada MCP; a incremental leva 0,9 s, que ainda nao e custo para por em
    toda busca. Enquanto o indice estiver vazio, a busca externa fica densa.
    """
    idx = _abrir_externo(vault)
    with _trava:
        vencida = time.time() - _estado.get("externo_sincronizado_em", 0.0) > INTERVALO_SINCRONIA
        rodando = _estado.get("externo_sincronizando", False)
        if vencida and not rodando:
            _estado["externo_sincronizando"] = True
            disparar = True
        else:
            disparar = False
    if disparar:
        def _rodar():
            try:
                sincronizar_externo(vault, idx)
            except Exception as e:  # noqa: BLE001
                logger.warning("sincronia do lexico externo falhou: %s", e)
            finally:
                with _trava:
                    _estado["externo_sincronizando"] = False
        threading.Thread(target=_rodar, name="lexico-externo", daemon=True).start()
    return idx


def sincronizar_externo(vault, idx=None) -> dict:
    """Poe o indice lexico dos ingeridos em dia com as linhas do ChromaDB, em paginas.

    Paginado porque um `get` unico de dezenas de milhares de linhas estoura o
    limite de variaveis do SQLite do Chroma ("too many SQL variables", visto em
    27/09 na copia do indice real).
    """
    if idx is None:
        idx = _abrir_externo(vault)
    col = vault.collection
    antes = idx.mtimes()
    vistos: dict[str, float] = {}
    offset = 0
    while True:
        pag = col.get(where={"is_external": "true"}, include=["metadatas"], limit=_PAGINA, offset=offset)
        ids = pag.get("ids") or []
        for i, m in zip(ids, pag.get("metadatas") or []):
            vistos[i] = _versao(m or {})
        if len(ids) < _PAGINA:
            break
        offset += _PAGINA
    novos = [i for i, v in vistos.items() if antes.get(i) != v]
    for k in range(0, len(novos), 200):
        lote = novos[k:k + 200]
        r = col.get(ids=lote, include=["documents", "metadatas"])
        for i, doc, m in zip(r.get("ids") or [], r.get("documents") or [], r.get("metadatas") or []):
            idx.gravar(i, vistos[i], (m or {}).get("title", ""), doc or "")
    removidos = 0
    for i in set(antes) - set(vistos):
        idx.remover(i)
        removidos += 1
    with _trava:
        _estado["externo_sincronizado_em"] = time.time()
    return {"gravados": len(novos), "removidos": removidos, "total": len(idx)}


def buscar_externo_lexico(vault, consulta: str, limite: int = 30) -> list[tuple[str, float, str]]:
    """(caminho do arquivo, pontuacao, id do melhor pedaco), um por arquivo, do melhor ao pior."""
    idx = _indice_externo(vault)
    if len(idx) == 0:
        return []
    saida, vistos = [], set()
    for pid, sc in idx.buscar(consulta, limite * 4):
        caminho = _PEDACO.sub("", pid)
        if caminho in vistos:
            continue
        vistos.add(caminho)
        saida.append((caminho, sc, pid))
        if len(saida) >= limite:
            break
    return saida


def _modelo_no_cache(modelo: str) -> bool:
    """O modelo inteiro esta no cache: a configuracao E os pesos.

    So o config.json nao basta: o download em segundo plano do update grava ele
    primeiro, e um download interrompido deixava o modelo "no cache" sem pesos,
    a busca falhando a cada chamada e o update dizendo "ja estava".
    """
    try:
        from huggingface_hub import try_to_load_from_cache
        if not isinstance(try_to_load_from_cache(modelo, "config.json"), str):
            return False
        return any(isinstance(try_to_load_from_cache(modelo, nome), str)
                   for nome in ("model.safetensors", "pytorch_model.bin"))
    except Exception:
        return False


def vai_usar_reordenador(cfg) -> bool:
    """Se o `reordenador()` pode escolher um dispositivo nesta maquina (sem carregar nada).

    Para decidir o download: em `auto`, com CUDA (a memoria livre muda ate a
    busca, entao nao e ela que decide aqui) ou com a GPU da Apple.
    """
    if not getattr(cfg, "busca_hibrida", True) or not getattr(cfg, "busca_reordenar", True):
        return False
    disp = getattr(cfg, "busca_reordenador_dispositivo", "auto") or "auto"
    if disp != "auto":
        return True
    return _tem_cuda() or _mps_disponivel()


def _tem_cuda() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _gpu_livre_mb() -> int:
    try:
        import torch
        if not torch.cuda.is_available():
            return 0
        livre, _ = torch.cuda.mem_get_info()
        return int(livre / 2**20)
    except Exception:
        return 0


def _mps_disponivel() -> bool:
    """GPU da Apple (memoria unificada). Sem torch, ou fora de um Mac com chip da Apple, False."""
    try:
        import torch
        return bool(hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
    except Exception:
        return False


def baixar_reordenador(cfg) -> str:
    """Baixa o modelo do reordenador para o cache local, fora de qualquer busca.

    Devolve "desligado", "ja estava", "baixado" ou "falhou: ..."; nunca levanta.
    """
    try:
        if not getattr(cfg, "busca_reordenar", True):
            return "desligado"
        from .ranqueamento.rerank import MODELO_PADRAO
        modelo = getattr(cfg, "busca_reordenador_modelo", "") or MODELO_PADRAO
        if _modelo_no_cache(modelo):
            return "ja estava"
        from huggingface_hub import snapshot_download
        snapshot_download(repo_id=modelo)
        return "baixado"
    except Exception as e:
        return f"falhou: {type(e).__name__}: {e}"


#: Quando o reordenador vai para a CPU por escolha nossa (Mac com chip da Apple),
#: ele le menos: 10 candidatos de 1.000 caracteres. Medido na CPU de um PC em
#: 04/12/2026: 30 x 2.000 = 8,7 s por busca, 15 x 1.000 = 2,2 s, 10 x 800 = 1,1 s.
#: A perda de qualidade dessa reducao nao foi medida.
PROFUNDIDADE_CPU = 10
CARACTERES_CPU = 1000


#: Depois de duas buscas lentas seguidas no perfil reduzido, quanto tempo a busca sai sem reordenar antes de o
#: reordenador tentar de novo. Dobra a cada pausa sem uma busca no prazo desde a anterior, ate o teto.
#: Antes ele ficava desligado ate o daemon reiniciar: num Mac de 12 a 15/12/2026, so funcionou nas
#: horas seguintes a cada reinicio.
PAUSA_S = 900
PAUSA_MAX_S = 4 * 3600

#: Na CPU, uma pontuacao por vez. O modelo ja usa varios nucleos, e duas buscas juntas dividiam os mesmos.
#: Medido num Ryzen 7 7700X em 15/12/2026, perfil reduzido: 3,0 s sozinha, 5,7 a 5,9 s cada uma de duas
#: juntas. As duas passavam do limite de 5 s e contavam como "duas lentas seguidas".
_vez_na_cpu = threading.Lock()


class _Cronometrado:
    """Repassa ao reordenador e soma o tempo gasto em `pontuar`, sem a espera pela vez na CPU."""

    def __init__(self, reord):
        self._reord = reord
        self.gasto = 0.0

    def pontuar(self, consulta, textos):
        if getattr(self._reord, "dispositivo", None) != "cpu":
            return self._pontuar(consulta, textos)
        with _vez_na_cpu:
            return self._pontuar(consulta, textos)

    def _pontuar(self, consulta, textos):
        t0 = time.monotonic()
        try:
            return self._reord.pontuar(consulta, textos)
        finally:
            self.gasto += time.monotonic() - t0

    def __getattr__(self, nome):
        return getattr(self._reord, nome)


def _em_pausa() -> bool:
    return bool(_estado.get("reordenador_desligado")) and time.monotonic() < _estado.get("reordenador_volta_em", 0.0)


def reordenador(cfg):
    """O reordenador, carregado uma vez, ou None com o motivo em `_estado`."""
    from .ranqueamento import CrossEncoderReordenador
    from .ranqueamento.rerank import MODELO_PADRAO

    with _trava:
        if _estado["reordenador"] is not None:
            return _estado["reordenador"]
        if _em_pausa():
            _estado["motivo_sem_reordenador"] = _estado["reordenador_desligado"]
            return None
        if _estado.get("reordenador_desligado"):
            logger.info("a pausa do reordenador acabou; tentando de novo")
            _estado["reordenador_desligado"] = _estado["motivo_sem_reordenador"] = ""
    if not getattr(cfg, "busca_reordenar", True):
        _estado["motivo_sem_reordenador"] = "busca_reordenar=false"
        return None
    modelo = getattr(cfg, "busca_reordenador_modelo", "") or MODELO_PADRAO
    if not _modelo_no_cache(modelo):
        _estado["motivo_sem_reordenador"] = f"modelo {modelo} nao esta no cache local"
        return None
    disp = getattr(cfg, "busca_reordenador_dispositivo", "auto") or "auto"
    if disp == "auto":
        # O "auto" so olhava a CUDA. Num Mac com chip da Apple o reordenador
        # nunca carregava, a busca ficava densa (R@1 0,433 contra 0,717 com ele)
        # e transcricao bruta passava na frente da nota curada. Na GPU da Apple
        # (MPS), porem, um Mac caiu tres vezes em menos de um dia (03 e 04/12/2026)
        # com falha de Metal dentro do PyTorch, e a queda leva o daemon inteiro.
        # Entao no Mac o reordenador roda na CPU: busca mais lenta, daemon de pe.
        if _gpu_livre_mb() >= 1500:
            disp = "cuda"
        elif _mps_disponivel():
            disp = "cpu_reduzido"
        else:
            _estado["motivo_sem_reordenador"] = "sem 1,5 GB livres na GPU (em CPU custa 5,8 s por busca)"
            return None
    if disp == "mps":
        # pedido explicito de MPS tambem vai para a CPU, pelo mesmo motivo
        logger.warning("busca_reordenador_dispositivo=mps ignorado: a GPU da Apple derrubou o daemon; usando cpu")
        disp = "cpu_reduzido"
    caracteres = int(getattr(cfg, "busca_caracteres_rerank", 2000))
    profundidade = None
    if disp == "cpu_reduzido":
        disp, caracteres, profundidade = "cpu", min(caracteres, CARACTERES_CPU), PROFUNDIDADE_CPU
    r = CrossEncoderReordenador(modelo=modelo, dispositivo=disp, max_caracteres=caracteres)
    r.profundidade_max = profundidade
    with _trava:
        _estado["reordenador"] = r
        _estado["motivo_sem_reordenador"] = ""
    return r


def situacao(cfg) -> dict:
    """Para o doctor e o heartbeat: o que esta ligado e, se nao, por que."""
    # Com a pausa vencida, o motivo guardado so sairia na proxima busca.
    vencida = bool(_estado.get("reordenador_desligado")) and not _em_pausa()
    return {
        "ligada": ligado(cfg),
        "reordenador_carregado": _estado["reordenador"] is not None,
        "motivo_sem_reordenador": "" if vencida else _estado["motivo_sem_reordenador"],
        "notas_no_indice_lexico": len(_estado["indice"]) if _estado["indice"] is not None else None,
    }


def _reordenada(cfg, reord, query: str, densos: list[str], pontuados: list[tuple[str, float]],
                texto_de) -> list[str] | None:
    """A ordem final com o reordenador, ou None se ele falhar (a busca sai sem ele). Cuida tambem do prazo na CPU."""
    from .ranqueamento import combinar

    profundidade = int(getattr(cfg, "busca_profundidade_rerank", 20))
    if getattr(reord, "profundidade_max", None):
        profundidade = min(profundidade, int(reord.profundidade_max))
    # guarda da CPU: so conta quando o modelo ja estava carregado (a carga nao e a
    # busca), e so o tempo da pontuacao: ler as notas do disco fica de fora, porque
    # uma nota que a nuvem demora a entregar nao e culpa do reordenador
    na_cpu_carregado = getattr(reord, "dispositivo", None) == "cpu" and getattr(reord, "_ce", None) is not None
    cronometro = _Cronometrado(reord)
    try:
        ordem = combinar(query, densos, [p for p, _ in pontuados], limite=len(densos) + len(pontuados),
                         reordenador=cronometro, texto_de=texto_de,
                         profundidade_rerank=profundidade,
                         pontos_lexicos=[s for _, s in pontuados],
                         razao_dominante=float(getattr(cfg, "busca_razao_lexico_dominante", 1.5)) or None)
    except Exception as e:  # noqa: BLE001
        logger.warning("reordenacao falhou, esta busca saiu sem reordenar: %s", e)
        return None
    prazo = float(getattr(cfg, "busca_reordenador_prazo_s", 5.0) or 0)
    gasto = cronometro.gasto
    # So no perfil reduzido (CPU por escolha nossa): quem pediu `cpu` aceitou o
    # custo. E so com duas buscas lentas seguidas: uma busca lenta pode ser a
    # maquina ocupada com outra coisa (um reindex, duas sessoes buscando juntas).
    reduzido = bool(getattr(reord, "profundidade_max", None))
    lenta = na_cpu_carregado and reduzido and prazo > 0 and gasto > prazo
    with _trava:
        _estado["buscas_lentas_seguidas"] = (_estado.get("buscas_lentas_seguidas", 0) + 1) if lenta else 0
        if na_cpu_carregado and reduzido and not lenta:
            _estado["reordenador_pausa_s"] = 0
        # ja em pausa: esta busca tinha comecado antes dela, e nao a estica
        pausar = _estado["buscas_lentas_seguidas"] >= 2 and not _estado.get("reordenador_desligado")
        if pausar:
            # Esta busca ja saiu reordenada; as proximas saem sem reordenar durante a pausa, em vez de cada uma
            # levar o mesmo tempo. O modelo sai da memoria e e carregado de novo na volta.
            pausa = min(_estado.get("reordenador_pausa_s", 0) * 2 or PAUSA_S, PAUSA_MAX_S)
            motivo = (f"na CPU duas buscas seguidas passaram do limite, a ultima com {gasto:.1f} s "
                      f"(busca_reordenador_prazo_s = {prazo:g} s); busca sem reordenar por {pausa // 60} min, "
                      "depois tenta de novo")
            _estado.update(reordenador=None, reordenador_desligado=motivo, motivo_sem_reordenador=motivo,
                           reordenador_pausa_s=pausa, reordenador_volta_em=time.monotonic() + pausa,
                           buscas_lentas_seguidas=0)
    if pausar:
        logger.warning("reordenador em pausa: %s", motivo)
    return ordem


def buscar(vault, query: str, limit: int = 5, scope: str = "all", snippet_chars: int = 800,
           folder: str = "") -> list[dict] | None:
    """A lista de acertos no mesmo formato de `VaultManager.search`, ou None para cair no denso."""
    return buscar_com_modo(vault, query, limit, scope, snippet_chars, folder)[0]


def buscar_com_modo(vault, query: str, limit: int = 5, scope: str = "all", snippet_chars: int = 800,
                    folder: str = "", reordenar: bool = True) -> tuple[list[dict] | None, str]:
    """(acertos, modo): "hybrid+rerank", "hybrid" sem o reordenador, ou (None, "dense") para cair no denso.

    `reordenar=False` nem carrega o reordenador.
    """
    from .ranqueamento import alternar, trecho_para_ler

    cfg = vault.cfg
    reord = reordenador(cfg) if reordenar else None
    sem_hibrida = (None, "dense")
    try:
        densos = vault.search(query, limit=max(limit, 30), scope=scope, snippet_chars=snippet_chars,
                              **({"folder": folder} if folder else {}))
        if densos and "error" in densos[0]:
            return sem_hibrida
        pedaco_de: dict[str, str] = {}
        if scope == "external":
            ext = buscar_externo_lexico(vault, query, 30)
            if not ext and len(_abrir_externo(vault)) == 0:
                return sem_hibrida  # indice externo ainda sendo montado: fica densa
            pontuados = [(c, sc) for c, sc, _ in ext]
            pedaco_de = {c: pid for c, _, pid in ext}
        else:
            idx = _indice(cfg)
            pontuados = idx.buscar(query, 30 if not folder else 200)
            if folder:
                pontuados = [(p, sc) for p, sc in pontuados if pasta_da_nota(p, cfg.vault_folders) == folder][:30]
        lexicos = [p for p, _ in pontuados]
    except Exception as e:  # noqa: BLE001
        logger.warning("busca hibrida caiu para densa: %s", e)
        return sem_hibrida

    por_caminho = {h["path"]: h for h in densos}
    raiz = Path(cfg.vault)
    textos: dict[str, str] = {}

    def texto_de(rel: str) -> str:
        if rel not in textos:
            if scope == "external":
                # arquivo ingerido: o texto e o do pedaco que casou, guardado no
                # indice lexico; sem ele, o trecho que a busca densa devolveu
                guardado = _estado["indice_externo"].ler(pedaco_de[rel]) if rel in pedaco_de else None
                textos[rel] = (f"{guardado[0]}\n{guardado[1]}" if guardado
                               else por_caminho.get(rel, {}).get("snippet", ""))
                return textos[rel]
            try:
                t, c = ler_nota(raiz / rel)
                textos[rel] = f"{t}\n{c}"
            except OSError:
                textos[rel] = por_caminho.get(rel, {}).get("snippet", "")
        return textos[rel]

    caminhos_densos = [h["path"] for h in densos]
    ordem = None
    if reord is not None:
        cabe = int(getattr(reord, "max_caracteres", 0) or getattr(cfg, "busca_caracteres_rerank", 2000))
        ordem = _reordenada(cfg, reord, query, caminhos_densos, pontuados,
                            lambda rel: trecho_para_ler(query, texto_de(rel), cabe))
    modo = "hybrid" if ordem is None else "hybrid+rerank"
    if ordem is None:
        ordem = alternar(caminhos_densos, lexicos, len(densos) + len(lexicos))

    # A ordem vem inteira e o corte no limite e aqui: a nota que o indice lexico ainda tem e o disco nao sai da
    # lista, e a seguinte ocupa o lugar dela.
    saida = []
    for rel in ordem:
        if len(saida) >= limit:
            break
        if rel in por_caminho:
            h = dict(por_caminho[rel])
            h["fonte"] = "denso+lexico" if rel in lexicos else "denso"
        elif scope == "external":
            guardado = _estado["indice_externo"].ler(pedaco_de.get(rel, "")) or (Path(rel).stem, "")
            h = {"title": guardado[0] or Path(rel).stem, "path": rel, "folder": "_external",
                 "kind": "external", "subkind": "external", "client": "",
                 "snippet": guardado[1].strip()[:max(snippet_chars, 0)],
                 "similarity": 0.0, "fonte": "lexico"}
        else:
            # O indice lexico sincroniza a cada 30 s; uma nota apagada, movida
            # ou esquecida nesse intervalo ainda aparece nele. Achado no
            # test-drive de 05/10: vault_forget_note e, no mesmo segundo, um
            # search_vault que caia com FileNotFoundError em vez de responder.
            try:
                titulo, corpo = ler_nota(raiz / rel)
            except OSError:
                esquecer_caminho(cfg, rel)
                continue
            h = {"title": titulo, "path": rel, "folder": pasta_da_nota(rel, cfg.vault_folders),
                 "kind": "note", **_ficha(cfg, rel, raiz),
                 "snippet": corpo.strip()[:max(snippet_chars, 0)],
                 # sem similaridade densa: nao inventar uma. 0,0 deixa a
                 # confianca do search_vault vir so de evidencia densa.
                 "similarity": 0.0, "fonte": "lexico"}
        saida.append(h)
    return saida, modo


def buscar_sem_modelo(vault, query: str, limit: int = 5, scope: str = "all", snippet_chars: int = 800) -> list[dict]:
    """A mesma busca do `search_vault` sem o reordenador: para o painel e a CLI sem daemon.

    Os dois usavam so a densa e nao achavam o que o `search_vault` acha. Sem reordenador porque o painel responde
    na hora e a CLI e outro processo: carregar ali uma segunda copia do modelo custa memoria e segundos.
    """
    if aplicavel(vault.cfg, scope, "", ""):
        hits, _ = buscar_com_modo(vault, query, limit, scope, snippet_chars, reordenar=False)
        if hits is not None:
            return hits
    return vault.search(query, limit=limit, scope=scope, snippet_chars=snippet_chars)
