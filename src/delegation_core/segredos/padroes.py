"""Achar e cobrir segredo em texto: chave de API, token, chave privada, cabecalho Bearer.

## Por que existe

Medido em 26/09/2026: o vault desta maquina tem ZERO segredos, varridos por
dez padroes em 10.567 notas. Este modulo nao existe por dor medida, e sim por
tres portas que ja estao abertas e so nao foram usadas para isso ainda:

- a transcricao bruta de sessao vai inteira para `Sessions/`, e uma sessao em
  que alguem cola um token leva o token para o vault, indexado e buscavel
- a ferramenta de ler log (`registros.py`) devolve linhas de log para o
  agente, e log de cliente HTTP pode ter `Authorization: Bearer ...`
- o daemon tem um `server_token` que da acesso a tudo, e ja saiu por HTTP
  sem autenticacao uma vez (defeito corrigido em 04/09)

O desenho vem do openclaw (`src/logging/redact*.ts`, com padroes e limite de
tamanho) e do hermes (`agent/redact.py`).

## Regra de cobertura

O segredo vira `[REDIGIDO:<tipo>:<4 ultimos>]`. Os quatro ultimos caracteres
ficam para que duas ocorrencias do mesmo segredo possam ser reconhecidas como
a mesma, sem revelar nada util. Chave privada inteira vira uma linha so.

## Criterio de lego

So `re`. Recebe texto, devolve texto e contagem. Nao sabe o que e vault.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Padrao:
    tipo: str
    regex: re.Pattern
    grupo: int = 0
    # Recebe o match e diz se o valor tem cara de credencial. So o padrao por atribuicao usa:
    # o nome do campo (`password`, `senha`) aparece em texto comum e em codigo, o valor decide.
    valida: Callable[[re.Match], bool] | None = None


# ── atribuicao generica: `password: <valor>`, `"api_key": "<valor>"`, `SENHA=<valor>` ──
#
# O nome do campo sozinho nao diz nada ("a senha: do wifi mudou", `password = input()`,
# `api_key = os.environ[...]`), e esta redacao roda em toda nota gravada e em toda transcricao.
# Por isso o valor so e coberto quando tem cara de credencial, por uma de duas regras:
#
# A. Senha escrita por gente: 8 ou mais caracteres com letra, digito e um simbolo que nao seja
#    separador de identificador (`-_./:`). O digito e exigido porque sem ele a regra cobria prosa
#    ("Senha: Incorreta!", "Password: Required*") e tipo de codigo (`Option<String>`).
# B. Token gerado: um trecho alfanumerico corrido de 16 ou mais, com letra e digito, que tem 6 ou
#    mais viradas entre letra e digito, ou cujas fichas (palavra, sigla, numero) tem em media 3
#    caracteres ou menos. Identificador comum nao passa: tem trecho corrido curto
#    (`postgres-credentials-v2`, `gpt-4o-mini-2024-07-18`) ou fichas longas
#    (`MyVeryLongCamelCaseName2`, media 3,43; `Primavera2019Relatorio`, 7,33).
# C. UUID inteiro com letra e digito (chave de API e segredo de cliente tem esse formato em varios
#    servicos); o UUID so de zeros, que e marcador, fica.
#
# Cobertura medida em 29/12/2026, 20 mil sorteios por formato em `API_KEY=<sorteio>`: base62 de 16
# caracteres 92,3%, de 20 96,3%, de 32 99,5%; hexadecimal de 32 99,9%; base64 de 44 99,9%;
# minusculas e digitos de 32 99,0%. Falso positivo medido no proprio repositorio (1.200 arquivos de
# codigo, teste e documentacao, 12,1 MB): nenhum.
#
# Ficam de fora, de proposito: marcador de lugar e variavel (`<sua-chave>`, `${VAR}`, `$VAR`,
# `{{ x }}`, `%(x)s`, f-string), expressao de codigo sem aspas (`input()`, `os.environ[...]`,
# `Promise<Uint8Array>`, `process.env.API_KEY_V2!`), URL (senha em URL tem padrao proprio) e
# valor so de palavras (`ver-no-cofre`, `changeme`).
# O que escapa: senha fraca sem simbolo (`Primavera2019`), senha sem digito, frase-senha so de
# letras, e o valor depois de anotacao de tipo (`password: str = "..."`).
_NOME_DE_SEGREDO = r"(?:password|passwd|senha|secret(?:[_-]?key)?|api[_-]?key|token)"
_ATRIBUICAO = re.compile(
    r"(?i)" + _NOME_DE_SEGREDO
    + r"[\"'`*]{0,3}[ \t]*(?:=>|:=|[:=])\*{0,2}[ \t]*"
    + r"([\"'`]?)([^\s\"'`,;]{8,})"
)
_FICHA = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
_CORRIDO = re.compile(r"[A-Za-z0-9]{16,}")
_VIRADA = re.compile(r"(?<=[A-Za-z])[0-9]|(?<=[0-9])[A-Za-z]")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_SEPARADOR_DE_NOME = frozenset("-_./:")
_SO_EM_CODIGO = frozenset("([{<>|")
_CADEIA_DE_NOMES = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+[!?]*")


def _token_gerado(trecho: str) -> bool:
    if not (any(c.isdigit() for c in trecho) and any(c.isalpha() for c in trecho)):
        return False
    if len(_VIRADA.findall(trecho)) >= 6:
        return True
    fichas = _FICHA.findall(trecho)
    return bool(fichas) and sum(map(len, fichas)) / len(fichas) <= 3.0


def _cara_de_credencial(m: re.Match) -> bool:
    aspas, v = m.group(1), m.group(2)
    if m.group(0)[:5].lower() == "token":
        # `token` e palavra comum (caminho, cor, pagina): simbolo com digito e letra nao basta, como basta para senha.
        return "://" not in v and (bool(_UUID.fullmatch(v)) or any(_token_gerado(t) for t in _CORRIDO.findall(v))
                                   ) and v[0] not in "<$%" and "{" not in v
    if v[0] in "<$%" or "{" in v or "://" in v:
        return False
    if not aspas and (any(c in _SO_EM_CODIGO for c in v) or _CADEIA_DE_NOMES.fullmatch(v)):
        return False
    if any(_token_gerado(t) for t in _CORRIDO.findall(v)):
        return True
    if _UUID.fullmatch(v):
        return any(c.isdigit() for c in v) and any(c.isalpha() for c in v)
    simbolo = any(not c.isalnum() and c not in _SEPARADOR_DE_NOME for c in v)
    return simbolo and any(c.isdigit() for c in v) and any(c.isalpha() for c in v)


def _sessao_no_cookie(m: re.Match) -> bool:
    valores = [par.partition("=")[2] for par in m.group(1).split(";")]
    return any(_token_gerado(t) for v in valores for t in _CORRIDO.findall(v)) or any(map(_UUID.search, valores))


def _usuario_e_senha(m: re.Match) -> bool:
    """`Basic <base64 de usuario:senha>`. `Basic authentication is required` nao decodifica em par nenhum."""
    v = m.group(1).rstrip("=")
    try:
        par = base64.b64decode(v + "=" * (-len(v) % 4), validate=True)
    except ValueError:
        return False
    return b":" in par and all(b >= 32 for b in par)


# Texto que so cita os dois marcadores nao e chave: tres palavras seguidas no meio dizem isso. Ate 30/12/2026 a nota que
# explicava onde a chave comeca e onde termina perdia tudo entre as duas citacoes. Uma linha so de base64 com 40 ou mais
# caracteres desfaz a duvida: e chave, com o que estiver anotado no meio. A ultima parte e a chave cortada antes
# do fim. O `hooks/session_export.py` tem copia desta expressao, porque roda sem o pacote.
_PEM = (r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
       r"(?:(?=(?:(?!-----(?:BEGIN|END) )[\s\S])*?(?:\n|\\[nr])[ \t>|]*[A-Za-z0-9+/=]{40,}[ \t\r]*(?:\n|\\[nr]))"
       r"(?:(?!-----BEGIN )[\s\S])*?-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
       r"|(?:Comment: [^\n]*\n|(?!-----BEGIN |Comment: |[ \t][^\W\d_]+[ \t]+[^\W\d_]+[ \t]+[^\W\d_]+)[\s\S])*?"
       r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
       r"|(?:\s|\\[nr])*[A-Za-z0-9+/=]{40,}(?:(?:\s|\\[nr])+[A-Za-z0-9+/=]{40,})*)")

PADROES: tuple[Padrao, ...] = (
    Padrao("chave_privada", re.compile(_PEM)),
    Padrao("anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    Padrao("openai", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    Padrao("github", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    Padrao("github_fino", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}")),
    Padrao("google", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    # Segredo de cliente OAuth do Google (o client_secret do .json baixado do console). Achado no indice
    # do servidor gss em 09/12/2026, num arquivo ingerido: nenhum padrao daqui o cobria.
    Padrao("google_oauth", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    Padrao("aws", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    # A metade secreta do par da AWS nao tem prefixo: so o nome do campo a identifica.
    Padrao("aws_secreto", re.compile(
        r"(?i)aws_secret_access_key[\"']?[ \t]*[:=][ \t]*[\"']?([A-Za-z0-9/+]{40})(?![A-Za-z0-9/+=])"), grupo=1),
    # Azure, medido em 25/12/2026: `redigir` devolvia {} para cada um destes quatro.
    # Connection string do Storage (AccountKey) e do Service Bus (SharedAccessKey): base64 depois do `=`.
    Padrao("azure_storage", re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey)=([A-Za-z0-9+/]{40,}={0,2})"), grupo=1),
    Padrao("azure_openai", re.compile(
        r"(?i)AZURE_OPENAI(?:_API)?_KEY[\"']?[ \t]*[:=][ \t]*[\"']?([0-9a-f]{32})(?![0-9a-z])"), grupo=1),
    Padrao("azure_apim", re.compile(
        r"(?i)\bOcp-Apim-Subscription-Key[\"']?[ \t]*[:=][ \t]*[\"']?([0-9a-f]{32})(?![0-9a-z])"), grupo=1),
    # Client secret do Entra: tres caracteres, um digito, `Q~` e mais 31 a 34 (hoje o digito e 8).
    Padrao("entra", re.compile(r"(?<![A-Za-z0-9_~.-])[A-Za-z0-9_~.]{3}[0-9]Q~[A-Za-z0-9_~.-]{31,34}(?![A-Za-z0-9_~-])")),
    Padrao("stripe", re.compile(r"\b(?:[sr]k_(?:live|test)|whsec)_[A-Za-z0-9]{20,}")),
    Padrao("slack", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    Padrao("clickup", re.compile(r"\bpk_[0-9]+_[A-Z0-9]{20,}")),
    Padrao("gitlab", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    Padrao("npm", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    Padrao("sendgrid", re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}")),
    Padrao("digitalocean", re.compile(r"\bdo[opr]_v1_[0-9a-f]{64}")),
    Padrao("google_acesso", re.compile(r"\bya29\.[A-Za-z0-9_-]{30,}")),
    Padrao("telegram", re.compile(r"(?<![0-9])[0-9]{8,10}:AA[A-Za-z0-9_-]{33}(?![A-Za-z0-9_-])")),
    Padrao("azure_sas", re.compile(r"[?&]sig=([A-Za-z0-9%+/]{40,}=?)"), grupo=1),
    Padrao("huggingface", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    Padrao("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    Padrao("bearer", re.compile(r"(?i)\b(?:authorization:\s*)?bearer\s+([A-Za-z0-9._~+/=-]{20,})"), grupo=1),
    Padrao("basic", re.compile(r"(?i)\bauthorization[\"']?[ \t]*[:=][ \t]*[\"']?basic[ \t]+([A-Za-z0-9+/]{8,}={0,2})"), grupo=1,
           valida=_usuario_e_senha),
    # A linha inteira do cabecalho, e so quando algum valor dela tem cara de sessao (`cookie: theme=dark` fica).
    Padrao("cookie", re.compile(r"(?i)(?<![\w-])(?:set-)?cookie[\"']?[ \t]*:[ \t]*[\"']?([^\r\n\"'`]{20,})"), grupo=1,
           valida=_sessao_no_cookie),
    Padrao("senha_em_url", re.compile(r"://[^/\s:@]+:([^/\s@]{6,})@"), grupo=1),
    # Por ultimo: o que um padrao de cima ja cobriu chega aqui como `[REDIGIDO...` e nao e contado de novo.
    Padrao("atribuicao", _ATRIBUICAO, grupo=2, valida=_cara_de_credencial),
)


# `atribuicao` pode ser senha escrita por gente: nenhum caractere dela fica na marca.
_SEM_SUFIXO = frozenset({"chave_privada", "senha_em_url", "atribuicao", "basic", "cookie"})


def _cobrir(tipo: str, segredo: str) -> str:
    # Sufixo so para token longo e aleatorio (20+): quatro caracteres de uma
    # senha de 13 revelam quase um terco dela. Pego pelo teste da URL.
    fim = segredo[-4:] if tipo not in _SEM_SUFIXO and len(segredo) >= 20 else ""
    return f"[REDIGIDO:{tipo}{':' + fim if fim else ''}]"


def redigir(texto: str, extras: tuple[str, ...] = ()) -> tuple[str, dict[str, int]]:
    """(texto coberto, contagem por tipo). `extras` sao segredos literais conhecidos (o server_token)."""
    contagem: dict[str, int] = {}
    saida = texto or ""
    for s in extras:
        if s and len(s) >= 12 and s in saida:
            contagem["conhecido"] = contagem.get("conhecido", 0) + saida.count(s)
            saida = saida.replace(s, _cobrir("conhecido", s))
    for p in PADROES:
        def troca(m, p=p):
            alvo = m.group(p.grupo)
            if alvo.startswith("[REDIGIDO"):
                return m.group(0)
            if p.valida is not None and not p.valida(m):
                return m.group(0)
            contagem[p.tipo] = contagem.get(p.tipo, 0) + 1
            inteiro = m.group(0)
            return inteiro.replace(alvo, _cobrir(p.tipo, alvo)) if p.grupo else _cobrir(p.tipo, alvo)
        saida = p.regex.sub(troca, saida)
    return saida, contagem


def proteger(cfg, texto: str) -> tuple[str, dict[str, int]]:
    """`redigir` com o que a config manda: nada se `redigir_segredos` estiver desligado, e o
    `server_token` como segredo conhecido. Le o cfg por getattr para o pacote seguir sem
    importar nada do nucleo (a ingestao e a escrita de nota chamam daqui)."""
    if not getattr(cfg, "redigir_segredos", True):
        return texto, {}
    token = getattr(cfg, "server_token", "") or ""
    return redigir(texto, (token,) if token else ())


def proteger_trecho(cfg, texto: str, ini: int, fim: int) -> tuple[str, dict[str, int]]:
    """`proteger` so do que toca `texto[ini:fim]`, procurado no texto inteiro.

    Quem troca um trecho de uma nota nao mexe no resto dela, e o segredo pode se formar com as linhas em volta: o
    corpo de uma chave privada, o bearer com o valor na linha de baixo."""
    if not getattr(cfg, "redigir_segredos", True):
        return texto, {}
    contagem: dict[str, int] = {}
    token = getattr(cfg, "server_token", "") or ""
    padroes = [Padrao("conhecido", re.compile(re.escape(token)))] if len(token) >= 12 else []
    for p in (*padroes, *PADROES):
        for m in reversed(list(p.regex.finditer(texto))):
            alvo = m.group(p.grupo)
            if (m.start() >= max(fim, ini + 1) or m.end() <= ini or not alvo or alvo.startswith("[REDIGIDO")
                    or (p.valida is not None and not p.valida(m))):
                continue
            a, b = m.span(p.grupo)
            capa = _cobrir(p.tipo, alvo)
            texto = texto[:a] + capa + texto[b:]
            contagem[p.tipo] = contagem.get(p.tipo, 0) + 1
            muda = len(capa) - (b - a)
            ini, fim = min(ini, a), max(fim + muda, a + len(capa))
    return texto, contagem


def achar(texto: str, extras: tuple[str, ...] = ()) -> dict[str, int]:
    """So a contagem, sem montar o texto novo."""
    return redigir(texto, extras)[1]
