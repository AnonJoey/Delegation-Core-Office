"""Liga o pacote `digestao` ao vault: quais transcricoes resumir, e onde o resumo vai.

Resume so transcricao bruta de dia sem NENHUMA sessao curada (ou sem data no
nome), que e onde o bruto e o unico registro: 60 + 18 em 27/09. Da mais nova
para a mais antiga, no maximo `maximo` por execucao, para o modelo local nao
passar a noite inteira nisso. O resumo vai para `Sessions/` com
`gerado_por: digestao` (o sonho nao o compara), `digere: <transcricao>` e
`digere_assinatura: <assinatura do conteudo resumido>`, que e como a proxima
execucao sabe que aquela ja foi feita e que o resumo cobre a transcricao como
ela esta hoje.

Sessao retomada depois do resumo: o gancho de fim de sessao reescreve a
transcricao inteira, a assinatura deixa de bater e o resumo e refeito no mesmo
arquivo (a versao anterior entra no historico das notas). Ate 31/12/2026 bastava
existir um resumo com `digere:` para a transcricao sair da fila para sempre, e o
resumo da sessao retomada ficava parcial.

Medido numa transcricao real de 35 KB (Palworld, 18/06): 4 pedacos, 61 s,
nenhuma citacao sem lastro, e o conteudo bate com a correcao registrada na
memoria. O primeiro teste cortou o resumo no meio por falta de tokens: a etapa
de reduzir precisa de ~1.200, e nao dos 400 do sonho.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from .arquivos_json import substituir

_BRUTA = re.compile(r"transcript|transcri[cç][aã]o", re.IGNORECASE)
_DATA = re.compile(r"(\d{4}-\d{2}-\d{2})")
_DATA_NO_CABECALHO = re.compile(r"^date:\s*[\"']?(\d{4}-\d{2}-\d{2})", re.M)
_DIGERE = re.compile(r"^digere:[ \t]*(\S.*?)[ \t]*$", re.M)
_DIGERE_ASSINATURA = re.compile(r"^digere_assinatura:\s*[\"']?(.+?)[\"']?\s*$", re.M)
_EXPORTADA_EM = re.compile(r"^exported_at:\s*[\"']?(\S+?)[\"']?\s*$", re.M)
# A unica linha do corpo que muda a cada exportacao da mesma sessao (hooks/session_export.py), com a quebra.
_EXPORTADO = re.compile(r"^\*Exported automatically at [^\n]*\n?", re.M)
# Uma linha como a ligacao de notas (linker.py) a escreve: o wikilink e, quando ha, a semelhanca.
_LINHA_LIGADA = re.compile(r"^[ \t]*[-*+][ \t]+\[\[[^\]\n]+\]\](?:[ \t]*_\(sim: [\d.]+\)_)?[^\S\n]*(?:\n|\Z)", re.M)
_FIM_DE_LINHA = re.compile(r"[^\S\n]+$", re.M)
_COMPACTADA = re.compile(r"^compacted:[ \t]*true\b", re.M)
_TITULO = re.compile(r"^title:\s*[\"']?(.*?)[\"']?\s*$", re.M)
_PARTE = re.compile(r"^(.+)-parte-\d+$")
_HORA_DO_EXPORT = re.compile(r"^\*Exported automatically at [^\n]*$", re.M)

logger = logging.getLogger("digestao")

# Tamanho dos pedacos do map. Vai no cabecalho do progresso guardado: com outro corte, os indices
# guardados apontariam para outros pedacos.
ALVO = 10_000


def _digere(cabecalho: str) -> str | None:
    """A transcricao que esta nota resume. So sai aspa que esteja em par: um nome terminado em aspa perdia a ultima,
    e a transcricao era resumida de novo a cada execucao."""
    m = _DIGERE.search(cabecalho)
    if m is None:
        return None
    valor = m.group(1)
    if len(valor) > 1 and valor[0] == valor[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", valor[1:-1])
    if len(valor) > 1 and valor[0] == valor[-1] == "'":
        return valor[1:-1].replace("''", "'")
    return valor


def _linha_digere(stem: str) -> str:
    # Aspas so onde o YAML precisa delas: o nome comum fica como sempre foi gravado, legivel tambem por versao anterior.
    if re.match(r"\w", stem) and not re.search(r"""[:#"'\\]|\s$""", stem):
        return f"digere: {stem}"
    return 'digere: "' + stem.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _como_gravado(cfg, stem: str) -> str:
    """O nome como a gravacao o deixa: o que parece credencial sai coberto, e comparar com o nome cru nunca batia."""
    from .notewriter import _proteger
    return _digere(_proteger(cfg, _linha_digere(stem))[0]) or stem


def _sem_travessao(texto: str) -> str:
    """Travessao e meia-risca viram hifen. O titulo vem da transcricao e ia direto para o nome do arquivo
    e para o frontmatter; so o corpo era limpo."""
    return re.sub(r"(?:\s*-\s*)?\s*[\u2014\u2013]\s*(?:-\s*)?", " - ", texto).strip()


def _arquivo_de_vazias(cfg) -> Path:
    return Path(cfg.vault) / ".digestao" / "vazias.json"


def _hash_do_corpo(texto: str) -> str:
    """O que a digestao le, sem o que muda a cada export: o frontmatter (`exported_at`) e a linha do corpo em
    que o gancho `session_export` repete a hora."""
    from .digestao.resumo import corpo
    return hashlib.sha256(_HORA_DO_EXPORT.sub("", corpo(texto), count=1).encode("utf-8")).hexdigest()


def _assinatura(p: Path) -> str:
    """tamanho:mtime:hash do corpo.

    Era so tamanho:mtime. Num Mac de 15/12/2026 a rotina diaria regravou 79 de 1.634 transcricoes, e duas
    que estavam fora da fila por falhar sempre voltaram para ela, com o mesmo tamanho e outro mtime."""
    st = p.stat()
    return f"{st.st_size}:{st.st_mtime_ns}:{_hash_do_corpo(p.read_text(encoding='utf-8', errors='ignore'))}"


def _mesmo_corpo(guardada, p: Path) -> bool:
    """Se `p` ainda e o arquivo da assinatura guardada. So le o corpo quando tamanho ou mtime mudaram.

    Assinatura gravada antes do hash (`tamanho:mtime`) vale enquanto o arquivo nao for regravado."""
    if not isinstance(guardada, str):
        return False
    tamanho_mtime, hash_guardado = guardada.split(":")[:2], guardada.split(":")[2:]
    st = p.stat()
    if tamanho_mtime == [str(st.st_size), str(st.st_mtime_ns)]:
        return True
    return bool(hash_guardado) and hash_guardado[0] == _assinatura(p).split(":")[2]


def _tamanho_mtime(p: Path) -> str:
    st = p.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def _assinatura_da_fala(p: Path) -> str:
    """tamanho:mtime:hash:s, a das vazias e das falhas: o hash e do que a transcricao diz, sem as linhas da ligacao.

    Com elas dentro, a transcricao fora da fila por falhar sempre voltava para ela quando ganhava um link. O `:s` diz
    que o hash e desta regra. O progresso do map segue com `_assinatura`: um link no meio do texto muda os cortes."""
    return f"{_tamanho_mtime(p)}:{_hash_da_fala(p.read_text(encoding='utf-8', errors='ignore'))}:s"


def _iguais(guardada, atual: str) -> bool:
    """Se as duas sao da mesma transcricao: o mesmo arquivo, ou outro com o mesmo hash. Sem hash, so o arquivo intocado."""
    a, b = guardada.split(":"), atual.split(":")
    return a[:2] == b[:2] or a[2:3] == b[2:3] != []


def _mesma_fala(guardada, p: Path) -> bool:
    """Se `p` ainda diz o que dizia na assinatura guardada, com a regra de agora ou com a de `_assinatura`.

    So le o arquivo quando tamanho ou mtime mudaram."""
    if not isinstance(guardada, str):
        return False
    return _mesmo_corpo(guardada, p) or guardada.endswith(":s") and _iguais(guardada, _assinatura_da_fala(p))


def _sem_ligacoes(texto: str) -> str:
    """O texto sem as linhas que `linker.add_related_links` pos nele, na secao em que ela as poe.

    E a primeira `## Related` fora de bloco de codigo, dita na conversa ou nao: os links entram no fim da lista
    dela, ou logo abaixo do titulo sem lista. Sem secao nenhuma, a ligacao cria uma no fim do texto, e essa sai
    com o titulo. O link dito nessa lista e igual ao que a ligacao escreve e tambem sai. Isso nao esconde a
    continuacao da conversa: cada fala nova traz o proprio cabecalho (`### `), que segue contando.
    """
    if "Related" not in texto:
        return texto
    from .linker import _CODE_SPAN_RE, _RELATED_LIST_RE

    titulo = re.search(r"\n##+\s*Related\s*\n", _CODE_SPAN_RE.sub(lambda m: " " * len(m.group()), texto))
    if not titulo:
        return texto
    fim = _RELATED_LIST_RE.match(texto, titulo.end()).end()
    lista = _LINHA_LIGADA.sub("", texto[titulo.end():fim])
    if not (lista + texto[fim:]).strip():
        return texto[:titulo.start()].rstrip() + "\n"
    # A ligacao corta o espaco do fim da linha em que entra: dali em diante ele nao conta.
    return texto[:titulo.start()] + _FIM_DE_LINHA.sub("", texto[titulo.start():titulo.end()] + lista + texto[fim:])


def assinatura_do_conteudo(texto: str) -> str:
    """`<caracteres>:<16 hex do sha256>` do que a transcricao diz, sem o que muda a cada exportacao.

    Vai no cabecalho do resumo, que pode ser lido em outra maquina, entao nao leva a data do arquivo: ela
    muda numa copia, numa restauracao e em alguns clientes de sincronia. Ficam de fora o frontmatter
    (`exported_at`, `messages`) e a linha "Exported automatically at": o gancho os reescreve toda vez que
    exporta, mesmo sem fala nova. Ficam de fora tambem as linhas que a ligacao de notas escreve na transcricao
    (`_sem_ligacoes`): num vault medido em 31/12/2026, 12 de 64 resumos com assinatura seriam refeitos so por elas.
    """
    return _carimbo(_miolo(texto))


def _miolo(texto: str) -> str:
    """O que a transcricao diz: sem o frontmatter, a linha da exportacao e as linhas da ligacao."""
    from .digestao.resumo import corpo

    # Com o cabecalho: a ligacao le a nota inteira, e uma crase no titulo muda o que e bloco de codigo.
    return _EXPORTADO.sub("", corpo(_sem_ligacoes(texto)), count=1).rstrip() + "\n"


def _hash_da_fala(texto: str) -> str:
    return hashlib.sha256(_miolo(texto).encode("utf-8", "replace")).hexdigest()


def _carimbo(miolo: str) -> str:
    return f"{len(miolo)}:{hashlib.sha256(miolo.encode('utf-8', 'replace')).hexdigest()[:16]}"


def _assinatura_antiga(texto: str) -> str:
    """A assinatura como era ate 31/12/2026, com a lista de notas ligadas dentro.

    Os resumos gravados ate la levam esta. Ela continua valendo na comparacao, para a troca da conta nao
    mandar resumir de novo a transcricao que ja tinha a lista quando foi resumida.
    """
    from .digestao.resumo import corpo

    return _carimbo(_EXPORTADO.sub("", corpo(texto), count=1))


# {caminho: (tamanho:mtime, assinaturas do conteudo)}: o daemon calcula a fila de hora em hora, e so rele a
# transcricao cujo arquivo mudou desde a ultima vez.
_CONTEUDO_VISTO: dict[str, tuple[str, tuple[str, str]]] = {}


def _assinaturas_da_transcricao(p: Path) -> tuple[str, str]:
    """As duas que um resumo em dia pode levar: a de hoje e a que inclui a lista de notas ligadas."""
    rapida = _tamanho_mtime(p)
    visto = _CONTEUDO_VISTO.get(str(p))
    if visto and visto[0] == rapida:
        return visto[1]
    texto = p.read_text(encoding="utf-8", errors="ignore")
    a = (assinatura_do_conteudo(texto), _assinatura_antiga(texto))
    _CONTEUDO_VISTO[str(p)] = (rapida, a)
    return a


def _exportada_em(cabecalho: str) -> float | None:
    """Quando o gancho de fim de sessao exportou a transcricao pela ultima vez (`exported_at`), em epoch.

    O gancho grava a hora local da maquina dele, sem fuso; aqui ela e lida no fuso desta maquina."""
    from datetime import datetime

    m = _EXPORTADA_EM.search(cabecalho)
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1)).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _resumo_velho(p: Path, cabecalho: str, resumo: Path, assinatura: str | None) -> bool:
    """Se o resumo ja nao cobre a transcricao `p` como ela esta. `cabecalho`: o comeco do texto de `p`.

    Resumo de versao anterior nao tem assinatura, e refazer todos seria resumir o vault inteiro de novo.
    Para eles vale o `exported_at` da transcricao: so e refeito o que o gancho exportou de novo depois de o
    resumo ser escrito, e o resumo novo ja sai com assinatura. A data do arquivo nao serve: numa instalacao
    medida em 22/12/2026, de 443 transcricoes com resumo, 85 tinham o arquivo mais novo que o resumo e
    nenhuma tinha sido exportada de novo depois do resumo. Transcricao sem `exported_at` e resumo sem
    assinatura ficam como estao.
    """
    if assinatura is not None:
        return assinatura not in _assinaturas_da_transcricao(p)
    exportada = _exportada_em(cabecalho)
    return exportada is not None and exportada > resumo.stat().st_mtime


def _vazias_conhecidas(cfg) -> dict:
    """Notas em que o modelo nao achou o que resumir: {nome: assinatura}. Mudou o corpo, volta a ser tentada."""
    try:
        dados = json.loads(_arquivo_de_vazias(cfg).read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, ValueError):
        return {}


def _lembrar_vazias(cfg, vazias: dict) -> None:
    arq = _arquivo_de_vazias(cfg)
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.name + ".tmp")
        tmp.write_text(json.dumps(vazias, ensure_ascii=False, indent=1), encoding="utf-8")
        substituir(tmp, arq)
    except OSError:
        pass  # perder a lista custa uma chamada rapida por nota na proxima noite; nao derruba o job


# Falha que se repete: a mesma transcricao derruba o modelo local toda vez. Medido em 06/12/2026:
# 9 transcricoes falhavam em todo lote (llama.cpp respondia com tool_calls e mensagem vazia),
# voltavam a frente da fila e ocupavam 9 das 20 vagas de cada lote. Depois de LIMITE_FALHAS
# falhas com o corpo igual, a transcricao sai da fila; se o corpo mudar, volta.
LIMITE_FALHAS = 3

# Pedido de prova, feito so quando a execucao inteira falhou: um pedaco pequeno e conhecido, com o mesmo
# prompt do map. Respondeu, o modelo esta no ar e as falhas sao das transcricoes. O texto nao cita arquivo
# nem comando de proposito: no Mac de 15/12/2026, 3 das 4 transcricoes falhavam porque o modelo respondia
# com uma chamada de ferramenta, e uma prova que parecesse uma tarefa poderia falhar do mesmo jeito.
_PROVA = ("### You\n\nWhich color did we pick for the kitchen wall?\n\n"
          "### Claude\n\nWe decided on blue, because the room gets little sun.\n")


def _modelo_responde(pergunta) -> bool:
    from .digestao.resumo import MAPA
    try:
        return bool((pergunta(MAPA, _PROVA) or "").strip())
    except Exception as e:  # noqa: BLE001 - qualquer erro aqui quer dizer que nao respondeu
        logger.info("digestao: o modelo tambem nao respondeu ao pedido de prova (%s); as falhas nao contam",
                    str(e)[:200])
        return False


def _arquivo_de_falhas(cfg) -> Path:
    return Path(cfg.vault) / ".digestao" / "falhas.json"


def _falhas_conhecidas(cfg) -> dict:
    """{nome: {"assinatura": a de `_assinatura_da_fala`, "n": falhas seguidas, "erro": ultimo erro}}."""
    try:
        dados = json.loads(_arquivo_de_falhas(cfg).read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, ValueError):
        return {}


def _lembrar_falhas(cfg, falhas: dict) -> None:
    arq = _arquivo_de_falhas(cfg)
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.name + ".tmp")
        tmp.write_text(json.dumps(falhas, ensure_ascii=False, indent=1), encoding="utf-8")
        substituir(tmp, arq)
    except OSError:
        pass  # perder a lista so faz a transcricao ser tentada de novo


def _travada(falhas: dict, p: Path) -> bool:
    f = falhas.get(p.name)
    return bool(f) and f.get("n", 0) >= LIMITE_FALHAS and _mesma_fala(f.get("assinatura"), p)


def travadas(cfg) -> list[str]:
    """Transcricoes fora da fila por falhar LIMITE_FALHAS vezes seguidas, com o corpo igual.

    O registro guarda tambem a que foi apagada, movida ou regravada depois: essa nao esta mais nesta situacao."""
    falhas = _falhas_conhecidas(cfg)
    fora = []
    for nome in falhas:
        try:
            if _travada(falhas, _sessoes(cfg) / nome):
                fora.append(nome)
        except OSError:
            continue
    return sorted(fora)


def _renovar_assinaturas(cfg) -> None:
    """Regrava a assinatura das vazias e das falhas que ainda valem e sao da regra anterior, ou de antes de o arquivo mudar.

    Sem isto, a primeira passada da ligacao sobre a pasta devolveria todas a fila de uma vez. Com tamanho e data de
    agora, a que foi ligada depois tambem nao e relida a cada conta da fila."""
    vazias, falhas = _vazias_conhecidas(cfg), _falhas_conhecidas(cfg)
    if not vazias and not falhas:
        return
    base = _sessoes(cfg)

    def renovada(nome: str, guardada) -> str | None:
        try:
            p = base / nome
            if guardada.endswith(":s") and guardada.startswith(_tamanho_mtime(p) + ":"):
                return None
            return _assinatura_da_fala(p) if _mesma_fala(guardada, p) else None
        except (OSError, AttributeError):
            return None

    novas = {n: s for n, g in vazias.items() if (s := renovada(n, g))}
    if novas:
        _lembrar_vazias(cfg, {**vazias, **novas})
    novas = {n: {**f, "assinatura": s} for n, f in falhas.items()
             if isinstance(f, dict) and (s := renovada(n, f.get("assinatura")))}
    if novas:
        _lembrar_falhas(cfg, {**falhas, **novas})


# Progresso do map, por transcricao. No Mac com mlx_lm.server de 11/12/2026 a primeira da fila tinha
# 3.605 KB (a mediana da fila era 39 KB): uns 370 pedidos ao modelo antes de gravar o resumo. O servidor
# travou no meio, e o que estava feito se perdia; a transcricao recomecava do zero na execucao seguinte.
# Uma linha JSON por pedaco, acrescentada a cada resposta; a primeira linha diz de qual arquivo e de qual
# corte elas sao. Fica fora do vault, como a trava: e estado desta maquina, e o vault pode estar numa
# pasta sincronizada.
def _arquivo_de_progresso(p: Path) -> Path:
    from . import config
    return Path(config.CONFIG_DIR) / "digestao-progresso" / f"{p.name}.jsonl"


def _apagar_progresso(p: Path) -> None:
    try:
        _arquivo_de_progresso(p).unlink(missing_ok=True)
    except OSError:
        pass


def _progresso(p: Path) -> dict[int, str]:
    """Respostas do map guardadas por uma execucao anterior, se o corpo e o corte ainda sao os mesmos."""
    arq = _arquivo_de_progresso(p)
    try:
        linhas = arq.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    try:
        cab = json.loads(linhas[0]) if linhas else {}
    except ValueError:
        cab = {}
    if not isinstance(cab, dict) or cab.get("alvo") != ALVO or not _mesmo_corpo(cab.get("assinatura"), p):
        _apagar_progresso(p)  # a transcricao mudou: os pedacos de antes nao sao os de agora
        return {}
    feitas = {}
    for linha in linhas[1:]:
        try:
            d = json.loads(linha)
            feitas[int(d["i"])] = str(d["r"])
        except (ValueError, KeyError, TypeError):
            continue  # linha cortada por uma queda no meio da escrita: o pedaco e pedido de novo
    return feitas


def _guardador(p: Path, assinatura: str, partes: int):
    """`guardar(i, resposta)` para o resumir: acrescenta uma linha e, de 25 em 25 pedacos, diz no log onde esta."""
    arq = _arquivo_de_progresso(p)

    def guardar(i: int, resposta: str) -> None:
        try:
            arq.parent.mkdir(parents=True, exist_ok=True)
            with arq.open("a+b") as fh:
                linhas = []
                if fh.tell() == 0:
                    linhas.append(json.dumps({"assinatura": assinatura, "alvo": ALVO}))
                else:
                    fh.seek(-1, 2)
                    if fh.read(1) != b"\n":
                        linhas.append("")  # fecha a linha que uma queda deixou pela metade
                linhas.append(json.dumps({"i": i, "r": resposta}, ensure_ascii=False))
                fh.write(("\n".join(linhas) + "\n").encode("utf-8"))
        except OSError:
            pass  # sem o progresso, a transcricao recomeca do zero na proxima vez, como antes
        if (i + 1) % 25 == 0:
            logger.info("digestao: %s, pedaco %d de %d", p.name, i + 1, partes)

    return guardar


def _sessoes(cfg) -> Path:
    for pasta in getattr(cfg, "vault_folders", []) or []:
        if pasta.lower() == "sessions":
            return Path(cfg.vault) / pasta
    return Path(cfg.vault) / "Sessions"


def _resumo_anterior(cfg, stem: str) -> Path | None:
    """O resumo mais novo que ja existe da transcricao `stem`, lido na hora de gravar o proximo."""
    base = _sessoes(cfg)
    gravado = _como_gravado(cfg, stem)
    achados = []
    try:
        notas = [p for p in base.iterdir() if p.suffix == ".md" and p.is_file()]
    except OSError:
        return None
    for p in notas:
        try:
            with p.open(encoding="utf-8", errors="ignore") as fh:
                achado = _digere(fh.read(800))
            if achado is not None and achado in (stem, gravado):
                achados.append((p.stat().st_mtime_ns, p))
        except OSError:
            continue
    return max(achados)[1] if achados else None


def pendentes(cfg) -> list[Path]:
    """As transcricoes a resumir: as que nao tem resumo e as que mudaram depois do resumo."""
    base = _sessoes(cfg)
    if not base.is_dir():
        return []
    notas = [p for p in base.iterdir() if p.suffix == ".md" and p.is_file()]
    brutas, curadas = [], []
    datas = {}
    dias_curados = set()
    compactadas = set()  # so restou o esqueleto: resumi-lo gravaria um resumo sem o conteudo
    resumos: dict[str, list[tuple[Path, str | None]]] = {}
    cabecalhos: dict[Path, str] = {}
    for p in notas:
        try:
            with p.open(encoding="utf-8", errors="ignore") as fh:
                cab = fh.read(800)
        except OSError:
            continue
        # Resumo se reconhece pelo cabecalho, nunca pelo nome. O nome do resumo herda o titulo da
        # transcricao ("Resumo da sessao - Session Transcript ..."), casa com _BRUTA e, tomado por
        # transcricao, era resumido de novo (resumo de resumo) enquanto a original seguia pendente:
        # tres resumos da mesma transcricao e dois de resumo, medidos em 2026-11-04.
        digerida = _digere(cab)
        if digerida:
            a = _DIGERE_ASSINATURA.search(cab)
            resumos.setdefault(digerida, []).append((p, a.group(1) if a else None))
            continue  # resumo gerado nao e transcricao nem conta como sessao curada do dia
        if _COMPACTADA.search(cab):
            compactadas.add(p)  # conta para o dia curado e para o indice das partes, e so nao entra na fila
        if _BRUTA.search(p.name):
            brutas.append(p)
            datas[p] = _data_da_sessao(p.name, cab)
            cabecalhos[p] = cab
            continue
        curadas.append(p)
        d = _DATA.match(p.name)
        if d:
            dias_curados.add(d.group(1))
    # Nota-indice de reuniao dividida (`<nome>` com links para `<nome>-parte-N`): a fala esta nas
    # partes, que ja estao na fila. Medido em 2026-11-04: eram as cinco da frente, sempre vazias.
    indices = {m.group(1) for p in brutas if (m := _PARTE.match(p.stem))}
    vazias = _vazias_conhecidas(cfg)
    falhas = _falhas_conhecidas(cfg)
    saida = []
    for p in brutas:
        if p in compactadas or p.stem in indices:
            continue
        try:
            if _mesma_fala(vazias.get(p.name), p) or _travada(falhas, p):
                continue
            chave = p.stem if p.stem in resumos else _como_gravado(cfg, p.stem)
            if chave in resumos:
                # Mais de um resumo da mesma transcricao: vale o mais novo.
                atual = max(resumos[chave], key=lambda r: r[0].stat().st_mtime_ns)
                if not _resumo_velho(p, cabecalhos[p], *atual):
                    continue
        except OSError:
            continue
        # So a data do nome decide o "dia ja curado", como antes: a do frontmatter muda o nome do
        # resumo e a ordem da fila, nao o que entra nela.
        d = _DATA.match(p.name)
        if d and d.group(1) in dias_curados:
            continue
        saida.append(p)
    saida.sort(key=lambda p: (datas.get(p) or "", p.stat().st_mtime), reverse=True)
    return saida


_TAG = re.compile(r"<[^>]{1,80}>")
_TURNO_VOCE = re.compile(r"^### You\b[^\n]*\n+(.*?)(?=^### |\Z)", re.S | re.M)


def _primeira_fala(texto: str) -> str:
    """A primeira fala do usuario que nao e so marcacao do Claude Code."""
    for m in _TURNO_VOCE.finditer(texto):
        corpo = m.group(1).strip()
        if not corpo or corpo.startswith("<"):
            continue
        linha = next((l.strip() for l in corpo.splitlines() if l.strip() and l.strip() != "---"), "")
        linha = re.sub(r"\s+", " ", _TAG.sub(" ", linha)).strip()
        if linha:
            return linha
    return ""


def _assunto(texto: str, stem: str) -> str:
    """Assunto do resumo: o titulo do bruto, ou a primeira fala real se o titulo for marcacao.

    Medido em 27/09: 40 das 75 transcricoes brutas tinham como titulo a
    marcacao `<local-command-caveat>Caveat: ...` que o Claude Code poe antes
    de um comando local, e o primeiro resumo saiu como "Resumo da sessao -
    _local-command-caveat_Caveat".
    """
    m = _TITULO.search(texto[:800])
    t = (m.group(1) if m else "").replace("Raw transcript", "").strip(" -:\u2014\u2013")
    if not t or "<" in t:
        t = _primeira_fala(texto)
    return (t or stem)[:70]


def _data_da_sessao(nome: str, cabecalho: str = "") -> str | None:
    """A data da sessao: a do comeco do nome, ou a do `date:` do frontmatter.

    O exportador de sessoes grava `transcript-<id>.md`, sem data no nome, com a data so no
    frontmatter: 305 das 677 transcricoes brutas do vault do servidor em 13/12/2026, e as 305 tem
    o `date:`. Sem ler o frontmatter, o resumo dessas saia com a data do dia da digestao: as tres
    sessoes de novembro resumidas em 12/12 viraram notas de 2026-12-12."""
    d = _DATA.match(nome)
    if d:
        return d.group(1)
    if cabecalho.startswith("---"):
        fim = cabecalho.find("\n---", 3)
        m = _DATA_NO_CABECALHO.search(cabecalho[:fim] if fim != -1 else cabecalho)
        if m:
            return m.group(1)
    return None


def _gravar(vault, titulo: str, corpo: str, data: str | None) -> dict:
    """Grava com a data DA SESSAO no nome, e nao a de hoje.

    Se a transcricao do `digere:` do corpo ja tem resumo, o novo entra no arquivo dele, com o mesmo nome
    (os links para a nota continuam valendo), e a versao anterior fica no historico das notas. O anterior e
    procurado aqui, na hora de gravar, e nao quando a fila foi montada: resumir leva minutos, e outra
    execucao pode ter gravado o dela nesse meio tempo. O retorno traz `substituiu` quando houve troca.

    O create_note sempre prefixa a data do dia; um resumo de 18/06 escrito em
    27/09 sairia como nota de 27/09, e as facetas de data e o boletim leem a
    data pelo nome. Visto no primeiro teste: `2026-09-27-Resumo da sessao
    2026-06-18...`. Segredo coberto, indexado e carimbado como no create_note.
    """
    from datetime import datetime
    from . import historico_vault
    from .notes import compose_note, criar_nota, gravar_nota, safe_filename
    from .notewriter import _proteger

    cfg = vault.cfg
    dia = data or datetime.now().strftime("%Y-%m-%d")
    pasta = _sessoes(cfg)
    titulo, _ = _proteger(cfg, titulo)  # vem da primeira fala da sessao, e vira nome de arquivo
    texto, _ = _proteger(cfg, compose_note(titulo, corpo, dia))
    digerida = _digere(corpo[:800])
    anterior = _resumo_anterior(cfg, digerida) if digerida else None
    try:
        if anterior is not None:
            dest = anterior
            historico_vault.guardar_versao(cfg, dest.relative_to(cfg.vault).as_posix(), dest.read_bytes(),
                                           "antes de refazer o resumo")
            gravar_nota(dest, texto)
        else:
            # O nome e tomado na criacao (-2, -3, ... se ja existe): ver notes.criar_nota.
            dest = criar_nota(pasta / f"{dia}-{safe_filename(titulo)}.md", texto)
    except OSError as e:
        return {"error": f"Write failed: {e}"}
    rel = dest.relative_to(cfg.vault).as_posix()
    if vault.index_note(texto, {"title": titulo, "path": rel, "folder": pasta.name}):
        vault.stamp_indexed([rel])
    saida = {"status": "ok", "path": rel}
    if anterior is not None:
        saida["substituiu"] = True
    return saida


def _com_sinal(guardar, vez, nome: str, partes: int):
    """O `guardar` do resumir com o sinal de andamento na frente: a execucao superada nao guarda o pedaco."""
    if vez is None:
        return guardar

    def guardar_e_avisar(i: int, resposta: str) -> None:
        vez.sinal(nome, f"pedaco {i + 1} de {partes}")
        guardar(i, resposta)

    return guardar_e_avisar


def digerir(vault, maximo: int = 5, perguntar=None, prazo_s: float | None = None) -> dict:
    """Resume ate `maximo` transcricoes pendentes. Uma digestao por vez nesta maquina.

    A trava e de arquivo, nao de thread: a tarefa horaria, a ferramenta MCP
    `digest_transcripts` e um laco externo podem chamar ao mesmo tempo, cada um
    calculava a mesma fila e a mesma transcricao ganhava duas notas de resumo.
    Quem chega com outra em andamento volta na hora com `em_andamento` e o quadro dela em `andamento`.

    "Em andamento" tem teto (digestao_andamento.TETO_SEM_SINAL_S): a trava so diz que alguem a segura.
    Uma digestao que parou de dar sinal perde a vez para a proxima que chegar, mesmo com a trava ainda
    presa a ela, e para sem gravar quando acordar (`superada` no resultado dela).
    """
    from . import config, digestao_andamento
    from .locking import TravaIndisponivel, arquivo_travado

    # fora do vault (que pode estar numa pasta sincronizada) e pega a parte, para
    # que uma TravaIndisponivel de dentro da digestao nao vire "em andamento"
    trava = arquivo_travado(Path(config.CONFIG_DIR) / "digestao", espera=0)
    try:
        trava.__enter__()
        com_trava = True
    except TravaIndisponivel:
        com_trava = False
    try:
        vez, quadro = digestao_andamento.entrar(com_trava)
        if vez is None:
            return {"em_andamento": True, "feitos": [], "falhas": [], "vazias": [], "andamento": quadro}
        try:
            saida = _digerir(vault, maximo, perguntar, prazo_s, vez)
        finally:
            vez.sair()
        if quadro is not None:
            saida["assumiu_a_vez_de"] = quadro
        digestao_andamento.registrar_execucao(saida)
        return saida
    finally:
        if com_trava:
            trava.__exit__(None, None, None)


def _digerir(vault, maximo: int, perguntar, prazo_s: float | None, vez=None) -> dict:
    from .digestao import pedacos, resumir
    from .digestao_andamento import Superada
    from .engine import ServidorTravado, perguntar_local

    cfg = vault.cfg
    if not getattr(cfg, "digestao_enabled", True):
        return {"desligado": True}
    _renovar_assinaturas(cfg)
    fila = pendentes(cfg)
    if perguntar is None:
        from .engine import modelo_local_liberado, resultado_adiado
        if not modelo_local_liberado(cfg):
            return resultado_adiado(len(fila))
    feitos, falhas, vazias = [], [], []
    conhecidas = _vazias_conhecidas(cfg)
    falhas_antes = _falhas_conhecidas(cfg)
    falhas_mudaram = False
    novas_falhas = {}
    mapa = perguntar or perguntar_local(cfg, max_tokens=500, tarefa="digestao")
    reduzir = perguntar or perguntar_local(cfg, max_tokens=1200, tarefa="digestao")

    em = {"nome": None, "reduce": 0}  # a transcricao da vez e quantos pedidos de reduce ela ja fez

    def pergunta(system, prompt):
        from .digestao.resumo import REDUZIR
        if system != REDUZIR:
            return mapa(system, prompt)
        # O reduce em etapas faz um pedido por grupo e mais o final. Cada um leva o seu sinal: com um
        # sinal so antes do primeiro, o reduce de uma transcricao grande passava do teto trabalhando e
        # perdia a vez para a execucao seguinte.
        if vez is not None and em["nome"] is not None:
            em["reduce"] += 1
            vez.sinal(em["nome"], f"reduce, pedido {em['reduce']}")
        return reduzir(system, prompt)

    # So feito e erro real gastam a cota de `maximo`. Nota sem o que resumir custa uma resposta
    # curta do modelo e fica lembrada; o teto de tentativas evita que uma fila toda de vazias
    # prenda a execucao.
    # prazo_s para o laco entre uma transcricao e outra quando o tempo acaba, e tambem entre um pedaco e
    # outro dentro de uma transcricao: o que foi feito fica guardado e a proxima execucao continua dali.
    # Antes a que ja tinha comecado ia ate o fim, e a de 3.605 KB do Mac de 11/12/2026 segurava a tarefa
    # horaria de 900 s por mais de duas horas. O reduce, uma vez comecado, termina.
    fim = time.monotonic() + prazo_s if prazo_s is not None else None
    parar = (lambda: time.monotonic() >= fim) if fim is not None else None
    travado = ""
    interrompida = None
    superada = None
    for tentativa, p in enumerate(fila):
        if len(feitos) + len(falhas) >= maximo or tentativa >= maximo * 5:
            break
        if fim is not None and time.monotonic() >= fim:
            break
        partes, antes = 0, 0
        try:
            # Um sinal antes de cada pedido ao modelo: no comeco da transcricao, a cada pedaco respondido,
            # antes de cada pedido do reduce (em `pergunta`) e com o resumo pronto. O sinal tambem e onde
            # a execucao descobre que perdeu a vez.
            em["nome"], em["reduce"] = p.name, 0
            if vez is not None:
                vez.sinal(p.name, "comecou")
            texto = p.read_text(encoding="utf-8", errors="ignore")
            assinatura = _assinatura(p)
            feitas = _progresso(p)
            partes, antes = len(pedacos(texto, ALVO)), len(feitas)
            logger.info("digestao: comeca %s (%d KB, %d pedacos%s)", p.name, len(texto) // 1024, partes,
                        f", {antes} ja feitos numa execucao anterior" if antes else "")
            r = resumir(texto, pergunta, ALVO, feitas=feitas,
                        guardar=_com_sinal(_guardador(p, assinatura, partes), vez, p.name, partes), parar=parar)
            if vez is not None:
                vez.sinal(p.name, "resumo pronto")
        except Superada:
            superada = p.name
            break
        except ServidorTravado as e:
            # O servidor do modelo parou, nao a transcricao: a proxima esperaria o mesmo
            # prazo no mesmo servidor, e a falha nao conta contra esta.
            travado = str(e)[:300]
            logger.warning("digestao: servidor travado em %s; os pedacos ja respondidos ficam guardados", p.name)
            break
        except Exception as e:  # noqa: BLE001 - uma transcricao ruim nao para a fila
            logger.warning("digestao: %s falhou: %s", p.name, str(e)[:200])
            falhas.append({"transcricao": p.name, "erro": str(e)[:200]})
            try:
                ant = falhas_antes.get(p.name) or {}
                n = ant.get("n", 0) + 1 if _mesma_fala(ant.get("assinatura"), p) else 1
                novas_falhas[p.name] = {"assinatura": _assinatura_da_fala(p), "n": n, "erro": str(e)[:200]}
            except OSError:
                pass
            continue
        if r.get("interrompido"):
            interrompida = {"transcricao": p.name, "pedacos_feitos": r["feitas"], "pedacos": r["partes"]}
            logger.info("digestao: prazo acabou em %s com %d de %d pedacos feitos; a proxima execucao continua",
                        p.name, r["feitas"], r["partes"])
            break
        if r["vazio"]:
            _apagar_progresso(p)
            if falhas_antes.pop(p.name, None) is not None:
                falhas_mudaram = True
            vazias.append(p.name)
            try:
                conhecidas[p.name] = _assinatura_da_fala(p)
            except OSError:
                pass
            continue
        titulo = _sem_travessao(f"Resumo da sessao - {_assunto(texto, p.stem)}")
        rodape = ["## Fonte", "", f"Resumo automatico, pelo modelo local, da transcricao [[{p.stem}]] "
                  f"({r['partes']} partes)."]
        if r["sem_lastro"]:
            rodape.append("Citacoes que nao aparecem na transcricao, a conferir: "
                          + ", ".join(f"`{c}`" for c in r["sem_lastro"][:10]))
        # A troca do travessao e so do texto que o modelo escreveu: aplicada ao corpo inteiro ela
        # adulterava `digere:` e o wikilink de um stem que tivesse travessao, e a transcricao voltava
        # a ser resumida.
        resumo = r["resumo"].replace(chr(0x2014), ",").replace(chr(0x2013), "-")
        # A assinatura e a do texto que foi resumido, e nao a do arquivo agora: se a transcricao mudou
        # durante o resumo, a proxima execucao ve a diferenca e refaz.
        corpo = ("---\ngerado_por: digestao\ntype: session\n"
                 f"{_linha_digere(p.stem)}\ndigere_assinatura: {assinatura_do_conteudo(texto)}\n---\n\n" + resumo + "\n\n" + "\n".join(rodape) + "\n")
        nota = _gravar(vault, titulo, corpo, _data_da_sessao(p.name, texto))
        if nota.get("error"):
            # O resumo nao foi para o disco: os pedacos ficam guardados, e a proxima execucao so junta e grava. A
            # falha e do disco, e nao conta contra a transcricao.
            falhas.append({"transcricao": p.name, "erro": nota["error"][:200]})
            continue
        _apagar_progresso(p)
        if falhas_antes.pop(p.name, None) is not None:
            falhas_mudaram = True
        feito = {"transcricao": p.name, "resumo": nota["path"],
                 "partes": r["partes"], "sem_lastro": len(r["sem_lastro"])}
        if antes:
            feito["pedacos_de_execucao_anterior"] = antes
        if nota.get("substituiu"):
            feito["refeito"] = True
        feitos.append(feito)
        logger.info("digestao: %s %s (%d pedacos) em %s", p.name,
                    "mudou depois do resumo, resumo refeito" if nota.get("substituiu") else "resumida",
                    r["partes"], feito["resumo"])

    def perdeu_a_vez() -> bool:
        if vez is None:
            return False
        try:
            vez.sinal(passo="fechando")
        except Superada:
            return True
        return False

    def saida_de_superada(parou_em: str) -> dict:
        # A vez ja e de outra execucao, que calculou a fila dela e mantem os registros de vazias e de
        # falhas: esta nao grava resumo, progresso nem registro a partir daqui.
        logger.warning("digestao: outra execucao assumiu a vez enquanto esta estava em %s; esta para sem "
                       "gravar mais nada", parou_em or "nenhuma transcricao")
        return {"superada": True, "parou_em": parou_em, "pendentes_antes": len(fila), "feitos": feitos,
                "falhas": falhas, "vazias": vazias}

    # Quem sai do laco por erro do pedido (servidor travado, ou falha na ultima da fila) nao passou por
    # sinal depois de acordar. A vez e conferida aqui, antes do pedido de prova e dos registros de vazias
    # e de falhas: perdida a vez, eles ja sao de quem a assumiu.
    if superada is None and perdeu_a_vez():
        superada = em["nome"] or ""
    if superada is not None:
        return saida_de_superada(superada)
    if vazias:
        _lembrar_vazias(cfg, conhecidas)
    # A falha so conta contra a transcricao se o modelo esta no ar: com ele fora, todas falham, e
    # nenhuma deve sair da fila por isso. Outra que deu certo prova isso; sem nenhuma, pergunta. So com
    # a primeira prova, uma fila feita apenas das que falham nunca se esvaziava: 4 transcricoes de um Mac
    # foram tentadas de hora em hora em 15/12/2026, das 09h29 as 13h27, sem o falhas.json mudar desde as
    # 09h36. Servidor travado nao recebe a prova: ela esperaria o mesmo prazo.
    conta = bool(feitos)
    if novas_falhas and not conta and not travado:
        conta = _modelo_responde(pergunta)
        # O pedido de prova e um pedido ao modelo como os outros e pode ficar preso igual: quem acorda
        # dele sem a vez nao conta falha contra a transcricao que a outra execucao ja resumiu.
        if perdeu_a_vez():
            return saida_de_superada(em["nome"] or "")
    if novas_falhas and conta:
        falhas_antes.update(novas_falhas)
        falhas_mudaram = True
    if falhas_mudaram:
        _lembrar_falhas(cfg, falhas_antes)
    saida = {"pendentes_antes": len(fila), "feitos": feitos, "falhas": falhas, "vazias": vazias,
             "restam": max(0, len(fila) - len(feitos) - len(falhas) - len(vazias)),
             "travadas": sum(1 for f in falhas_antes.values() if f.get("n", 0) >= LIMITE_FALHAS)}
    if travado:
        saida["servidor_travado"] = travado
    if interrompida:
        saida["interrompida_pelo_prazo"] = interrompida
    return saida
