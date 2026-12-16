"""Os padroes do humanizer (SKILL.md), como dado, para o sanitizer marcar no texto.

Origem: https://github.com/blader/humanizer, commit 225a6f3 (225a6f39ac85, 2026-09-27), arquivo SKILL.md (versao
3.1.0 do skill, sha256 0612f1df...). Licenca MIT, Copyright (c) 2025 Siqi Chen, em
THIRD_PARTY_LICENSES/humanizer-LICENSE-MIT.

O que veio do original, sem mudanca (tests/test_sanitizer_humanizer.py confere cada um contra o SKILL.md):
- `observar`: a linha "Watch for:" de cada secao que tem uma, byte a byte;
- `titulo`: o titulo da secao;
- `fraco_sozinho`: verdadeiro quando o texto da secao diz "weak alone" (o original manda agir num sinal fraco so
  quando ha outros sinais no mesmo trecho);
- `sinais`: os caracteres que as secoes 8 (travessoes e hifen duplo) e 21 (aspas curvas) nomeiam, escritos aqui por
  escape.

O que e deste projeto: a divisao de cada linha em itens, a escolha de cada item (`literais` ou `fora`) e `marcar`.
Cada item da linha esta em uma das duas:
- `literais`: os trechos que se procuram no texto. Sao o proprio item ou palavras dele, na mesma ordem, quando o item
  traz reticencias ("Would you like..."), alternativa ("a pivotal or crucial moment" vira "a pivotal moment" e
  "a crucial moment"), barra ("intricate/intricacies"), palavra opcional entre parenteses ou lista entre colchetes;
  nenhuma palavra que nao esteja no item;
- `fora`: o item que nao vira busca literal, com o motivo. Descricao em prosa de uma forma (a secao 26 inteira, quase
  toda a 1) nao e dado copiavel; detectar essas formas seria regra reescrita, e isso aqui nao foi feito.

`marcar` so marca, como o passo 1 do original ("Mark the tells"); quem decide o que conta e `PromptSanitizer.audit`.
Nada aqui reescreve o texto: o original pede reescrever a frase inteira, nao remendar o trecho marcado.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

_PEDACO = "pedaco do molde not just/not only X, but Y: sozinho casa com frase comum"
_MOLDE = "molde com lacuna (X, Y, N ou colchetes): o que casa depende do que preenche a lacuna"
_PROSA = "descricao em prosa de uma forma, nao frase literal"
_USO = "o original pede juizo sobre o uso (figurado, verbo, adjetivo, substantivo abstrato), que um literal nao separa"
_FORMA = "exemplo de uma forma (fragmentos em fila, pontos entre palavras), nao frase a vigiar"
_POSICAO = "o sinal e a posicao (depois do substantivo); antes dele o hifen esta certo, e um literal nao ve a posicao"
_LOOK = "o original diz que look no meio da frase e comum; o sinal e a abertura sozinha, que um literal nao separa"
_SUBST = "palavra comum como substantivo; o original a vigia como verbo no lugar de is ou has"
_LISTA = "so e sinal com a lista de veiculos que vem depois ([a list of outlets])"


@dataclass(frozen=True)
class Padrao:
    secao: int
    titulo: str
    fraco_sozinho: bool
    observar: str = ""
    literais: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    fora: Dict[str, str] = field(default_factory=dict)
    sinais: Tuple[str, ...] = ()

    def trechos(self) -> List[str]:
        return [t for ts in self.literais.values() for t in ts]


PADROES: Tuple[Padrao, ...] = (
    Padrao(
        secao=1, titulo='Not X but Y', fraco_sozinho=False,
        observar=(
            "not X but Y; not just, not only, or not merely X, but Y; it's not X, it's Y; the reversed form X "
            'rather than Y; the same contrast split across sentences ("This does not mean X. It means Y."); a '
            'clipped negative tail ("..., no guessing"). The formula appears in every language; treat the '
            'equivalent construction the same way.'
        ),
        fora={
            'not X but Y': _MOLDE,
            'not just': _PEDACO,
            'not only': _PEDACO,
            'not merely X': _MOLDE,
            'but Y': _MOLDE,
            "it's not X": _MOLDE,
            "it's Y": _MOLDE,
            'the reversed form X rather than Y': _MOLDE,
            'the same contrast split across sentences ("This does not mean X. It means Y.")': _MOLDE,
            'a clipped negative tail ("..., no guessing"). The formula appears in every language': _PROSA,
            'treat the equivalent construction the same way.': _PROSA,
        },
    ),
    Padrao(
        secao=2, titulo='One-line closers and dramatic fragments', fraco_sozinho=False,
        observar=(
            'a one-sentence paragraph that restates the paragraph before it; "That is the real win."; "That '
            'distinction matters."; "Read that again."; "Let that sink in."; the same closer after several '
            'sections; a sentence after an example, scene, or number that names what it showed ("This shows the '
            'importance of...", "The message was clear:", "It was a lesson in patience."); a row of fragments '
            '("No aesthetic prior. No nostalgia."); one word in ALL CAPS or with periods between words (every. '
            'single. day.).'
        ),
        literais={
            '"That is the real win."': ('That is the real win.',),
            '"That distinction matters."': ('That distinction matters.',),
            '"Read that again."': ('Read that again.',),
            '"Let that sink in."': ('Let that sink in.',),
            ('number that names what it showed '
             '("This shows the importance of...", "The message was clear:", "It was a lesson in patience.")'):
                ('This shows the importance of', 'The message was clear:', 'It was a lesson in patience.'),
        },
        fora={
            'a one-sentence paragraph that restates the paragraph before it': _PROSA,
            'the same closer after several sections': _PROSA,
            'a sentence after an example': _PROSA,
            'scene': _PROSA,
            'a row of fragments ("No aesthetic prior. No nostalgia.")': _FORMA,
            'one word in ALL CAPS or with periods between words (every. single. day.).': _FORMA,
        },
    ),
    Padrao(
        secao=3, titulo='Sayings that sound deep', fraco_sozinho=False,
        observar=(
            'the real question is, at its core, in reality, what really matters, fundamentally, the deeper '
            'issue, the heart of the matter, X is the Y of Z, X becomes a trap, X is not a tool but a mirror, '
            'the language of, the currency of, the architecture of'
        ),
        literais={
            'the real question is': ('the real question is',),
            'at its core': ('at its core',),
            'in reality': ('in reality',),
            'what really matters': ('what really matters',),
            'fundamentally': ('fundamentally',),
            'the deeper issue': ('the deeper issue',),
            'the heart of the matter': ('the heart of the matter',),
            'the language of': ('the language of',),
            'the currency of': ('the currency of',),
            'the architecture of': ('the architecture of',),
        },
        fora={
            'X is the Y of Z': _MOLDE,
            'X becomes a trap': _MOLDE,
            'X is not a tool but a mirror': _MOLDE,
        },
    ),
    Padrao(
        secao=4, titulo='Staged run-up before the point', fraco_sozinho=False,
        observar=(
            "Let's dive in, let's explore, let's break this down, here's what you need to know, now let's look "
            "at, without further ado, heads up, quick note, Honestly?, Look, Here's the thing, The thing is, "
            'Let\'s be honest, Real talk, and casual versions such as "one thing that bit me, so pay attention"'
        ),
        literais={
            "Let's dive in": ("Let's dive in",),
            "let's explore": ("let's explore",),
            "let's break this down": ("let's break this down",),
            "here's what you need to know": ("here's what you need to know",),
            "now let's look at": ("now let's look at",),
            'without further ado': ('without further ado',),
            'heads up': ('heads up',),
            'quick note': ('quick note',),
            'Honestly?': ('Honestly?',),
            "Here's the thing": ("Here's the thing",),
            'The thing is': ('The thing is',),
            "Let's be honest": ("Let's be honest",),
            'Real talk': ('Real talk',),
            'casual versions such as "one thing that bit me, so pay attention"':
                ('one thing that bit me, so pay attention',),
        },
        fora={
            'Look': _LOOK,
        },
    ),
    Padrao(
        secao=5, titulo='Arguing with no one', fraco_sozinho=False,
        observar=(
            "This isn't (mainly) about, I'm not saying, To be clear, Don't get me wrong, This is not to say, "
            'Some might say... but, A tempting approach would be, One might be tempted to, An obvious approach '
            'would be, You might think... but, It would be easy to just'
        ),
        literais={
            "This isn't (mainly) about": ("This isn't about", "This isn't mainly about"),
            "I'm not saying": ("I'm not saying",),
            'To be clear': ('To be clear',),
            "Don't get me wrong": ("Don't get me wrong",),
            'This is not to say': ('This is not to say',),
            'Some might say... but': ('Some might say',),
            'A tempting approach would be': ('A tempting approach would be',),
            'One might be tempted to': ('One might be tempted to',),
            'An obvious approach would be': ('An obvious approach would be',),
            'You might think... but': ('You might think',),
            'It would be easy to just': ('It would be easy to just',),
        },
    ),
    Padrao(
        secao=8, titulo='Dashes as the universal connector', fraco_sozinho=True,
        sinais=("\u2014", "\u2013", " -- ",),
    ),
    Padrao(
        secao=9, titulo='Stacked qualifiers', fraco_sozinho=True,
        observar=(
            "to be fair, it's also possible, could potentially, might arguably, in some cases it may, this is an "
            'inference'
        ),
        literais={
            'to be fair': ('to be fair',),
            "it's also possible": ("it's also possible",),
            'could potentially': ('could potentially',),
            'might arguably': ('might arguably',),
            'in some cases it may': ('in some cases it may',),
            'this is an inference': ('this is an inference',),
        },
    ),
    Padrao(
        secao=10, titulo='Hyphenated pairs everywhere', fraco_sozinho=True,
        observar=(
            'high-quality, well-known, well-documented, long-term, real-time, client-facing after the noun they '
            'describe'
        ),
        fora={
            'high-quality': _POSICAO,
            'well-known': _POSICAO,
            'well-documented': _POSICAO,
            'long-term': _POSICAO,
            'real-time': _POSICAO,
            'client-facing after the noun they describe': _POSICAO,
        },
    ),
    Padrao(
        secao=12, titulo='Overused AI words', fraco_sozinho=False,
        observar=(
            'Actually, additionally, align with, bolstered, crucial, deep dive, delve, enduring, enhance, '
            'garner, gate/gated/gating (figurative; keep technical uses), highlight (verb), interplay, '
            'intricate/intricacies, key (adjective), landscape (abstract noun), meticulous/meticulously, '
            'pivotal, quietly, robust (figurative; keep technical uses), showcase, tapestry (abstract noun), '
            'testament, underscore (verb), valuable, vibrant'
        ),
        literais={
            'Actually': ('Actually',),
            'additionally': ('additionally',),
            'align with': ('align with',),
            'bolstered': ('bolstered',),
            'crucial': ('crucial',),
            'deep dive': ('deep dive',),
            'delve': ('delve',),
            'enduring': ('enduring',),
            'enhance': ('enhance',),
            'garner': ('garner',),
            'interplay': ('interplay',),
            'intricate/intricacies': ('intricate', 'intricacies'),
            'meticulous/meticulously': ('meticulous', 'meticulously'),
            'pivotal': ('pivotal',),
            'quietly': ('quietly',),
            'showcase': ('showcase',),
            'testament': ('testament',),
            'valuable': ('valuable',),
            'vibrant': ('vibrant',),
        },
        fora={
            'gate/gated/gating (figurative; keep technical uses)': _USO,
            'highlight (verb)': _USO,
            'key (adjective)': _USO,
            'landscape (abstract noun)': _USO,
            'robust (figurative; keep technical uses)': _USO,
            'tapestry (abstract noun)': _USO,
            'underscore (verb)': _USO,
        },
    ),
    Padrao(
        secao=13, titulo='Inflated significance', fraco_sozinho=False,
        observar=(
            'stands as a testament, a pivotal or crucial moment, plays a key role, marking or shaping the, '
            'underscores its importance, reflects a broader, enduring or lasting legacy, setting the stage for, '
            'evolving landscape, indelible mark; Despite these challenges... continues to thrive, Challenges and '
            'Legacy, Future Outlook, Awards and recognition; the future looks bright, exciting times ahead, a '
            'step in the right direction'
        ),
        literais={
            'stands as a testament': ('stands as a testament',),
            'a pivotal or crucial moment': ('a pivotal moment', 'a crucial moment'),
            'plays a key role': ('plays a key role',),
            'marking or shaping the': ('marking the', 'shaping the'),
            'underscores its importance': ('underscores its importance',),
            'reflects a broader': ('reflects a broader',),
            'enduring or lasting legacy': ('enduring legacy', 'lasting legacy'),
            'setting the stage for': ('setting the stage for',),
            'evolving landscape': ('evolving landscape',),
            'indelible mark': ('indelible mark',),
            'Despite these challenges... continues to thrive': ('Despite these challenges', 'continues to thrive'),
            'Challenges and Legacy': ('Challenges and Legacy',),
            'Future Outlook': ('Future Outlook',),
            'Awards and recognition': ('Awards and recognition',),
            'the future looks bright': ('the future looks bright',),
            'exciting times ahead': ('exciting times ahead',),
            'a step in the right direction': ('a step in the right direction',),
        },
    ),
    Padrao(
        secao=14, titulo='Vague connection or association', fraco_sozinho=False,
        observar=(
            'associated with, in association with, connected to, in connection with, linked to, tied to'
        ),
        literais={
            'associated with': ('associated with',),
            'in association with': ('in association with',),
            'connected to': ('connected to',),
            'in connection with': ('in connection with',),
            'linked to': ('linked to',),
            'tied to': ('tied to',),
        },
    ),
    Padrao(
        secao=15, titulo='Shallow -ing riders', fraco_sozinho=False,
        observar=(
            'highlighting, underscoring, emphasizing, ensuring, reflecting, symbolizing, contributing to, '
            'cultivating, fostering, encompassing, showcasing'
        ),
        literais={
            'highlighting': ('highlighting',),
            'underscoring': ('underscoring',),
            'emphasizing': ('emphasizing',),
            'ensuring': ('ensuring',),
            'reflecting': ('reflecting',),
            'symbolizing': ('symbolizing',),
            'contributing to': ('contributing to',),
            'cultivating': ('cultivating',),
            'fostering': ('fostering',),
            'encompassing': ('encompassing',),
            'showcasing': ('showcasing',),
        },
    ),
    Padrao(
        secao=16, titulo='Sales language', fraco_sozinho=False,
        observar=(
            'rich (figurative), profound, exemplifies, commitment to, natural beauty, nestled, in the heart of, '
            'groundbreaking (figurative), renowned, featuring, diverse array, breathtaking, must-visit, stunning'
        ),
        literais={
            'profound': ('profound',),
            'exemplifies': ('exemplifies',),
            'commitment to': ('commitment to',),
            'natural beauty': ('natural beauty',),
            'nestled': ('nestled',),
            'in the heart of': ('in the heart of',),
            'renowned': ('renowned',),
            'featuring': ('featuring',),
            'diverse array': ('diverse array',),
            'breathtaking': ('breathtaking',),
            'must-visit': ('must-visit',),
            'stunning': ('stunning',),
        },
        fora={
            'rich (figurative)': _USO,
            'groundbreaking (figurative)': _USO,
        },
    ),
    Padrao(
        secao=17, titulo='Borrowed authority', fraco_sozinho=False,
        observar=(
            'experts argue, observers have cited, industry reports, some critics, several publications; cited, '
            'featured, or profiled in [a list of outlets], trade publications, independent coverage; active '
            'social media presence, over N followers'
        ),
        literais={
            'experts argue': ('experts argue',),
            'observers have cited': ('observers have cited',),
            'industry reports': ('industry reports',),
            'some critics': ('some critics',),
            'several publications': ('several publications',),
            'trade publications': ('trade publications',),
            'independent coverage': ('independent coverage',),
            'active social media presence': ('active social media presence',),
        },
        fora={
            'cited': _LISTA,
            'featured': _LISTA,
            'profiled in [a list of outlets]': _LISTA,
            'over N followers': _MOLDE,
        },
    ),
    Padrao(
        secao=18, titulo='Avoiding is, are, and has', fraco_sozinho=False,
        observar=(
            'serves as, stands as, functions as, operates as, marks, represents [a]; boasts, features, offers, '
            'maintains [a]; refers to'
        ),
        literais={
            'serves as': ('serves as',),
            'stands as': ('stands as',),
            'functions as': ('functions as',),
            'operates as': ('operates as',),
            'represents [a]': ('represents a',),
            'boasts': ('boasts',),
            'maintains [a]': ('maintains a',),
            'refers to': ('refers to',),
        },
        fora={
            'marks': _SUBST,
            'features': _SUBST,
            'offers': _SUBST,
        },
    ),
    Padrao(
        secao=21, titulo='Curly quotation marks', fraco_sozinho=True,
        sinais=("\u201c", "\u201d",),
    ),
    Padrao(
        secao=22, titulo='Chatbot residue', fraco_sozinho=False,
        observar=(
            "I hope this helps, Of course!, Certainly!, Great question!, You're absolutely right, Would you "
            'like..., Want me to...?, Should I continue?, let me know, here is a...'
        ),
        literais={
            'I hope this helps': ('I hope this helps',),
            'Of course!': ('Of course!',),
            'Certainly!': ('Certainly!',),
            'Great question!': ('Great question!',),
            "You're absolutely right": ("You're absolutely right",),
            'Would you like...': ('Would you like',),
            'Want me to...?': ('Want me to',),
            'Should I continue?': ('Should I continue?',),
            'let me know': ('let me know',),
            'here is a...': ('here is a',),
        },
    ),
    Padrao(
        secao=23, titulo='Knowledge-limit disclaimers and guesses', fraco_sozinho=False,
        observar=(
            'as of [date], up to my last training update, while specific details are limited, based on available '
            'information, not publicly available, not widely documented or disclosed, in the provided or '
            'available sources, maintains a low profile, keeps personal details private, likely [grew up, '
            'studied, began], it is believed that'
        ),
        literais={
            'up to my last training update': ('up to my last training update',),
            'while specific details are limited': ('while specific details are limited',),
            'based on available information': ('based on available information',),
            'not publicly available': ('not publicly available',),
            'not widely documented or disclosed': ('not widely documented', 'not widely disclosed'),
            'in the provided or available sources': ('in the provided sources', 'in the available sources'),
            'maintains a low profile': ('maintains a low profile',),
            'keeps personal details private': ('keeps personal details private',),
            'likely [grew up, studied, began]': ('likely grew up', 'likely studied', 'likely began'),
            'it is believed that': ('it is believed that',),
        },
        fora={
            'as of [date]': _MOLDE,
        },
    ),
    Padrao(
        secao=25, titulo='Writing about the document instead of its subject', fraco_sozinho=True,
        observar=(
            'what the text replaced ("was added to replace"); how it was assembled or sourced ("generated from", '
            '"compiled from", "anything unconfirmed is flagged rather than guessed"); a legend, layout, or order '
            'the reader can already see ("the table below compares", "this section is organized by owner").'
        ),
        literais={
            'what the text replaced ("was added to replace")': ('was added to replace',),
            ('how it was assembled or sourced '
             '("generated from", "compiled from", "anything unconfirmed is flagged rather than guessed")'):
                ('generated from', 'compiled from', 'anything unconfirmed is flagged rather than guessed'),
            'order the reader can already see ("the table below compares", "this section is organized by owner").':
                ('the table below compares', 'this section is organized by owner'),
        },
        fora={
            'a legend': _PROSA,
            'layout': _PROSA,
        },
    ),
    Padrao(
        secao=26, titulo='Re-explaining what the reader knows', fraco_sozinho=False,
        observar=(
            'a short reply that restates the problem, walks through the diagnosis, and lays out the evidence '
            'before it reaches the decision; a query, command, or set of numbers included to prove a plan will '
            'work; background the other person wrote or already agreed to; the answer itself sitting in the last '
            'line.'
        ),
        fora={
            'a short reply that restates the problem': _PROSA,
            'walks through the diagnosis': _PROSA,
            'lays out the evidence before it reaches the decision': _PROSA,
            'a query': _PROSA,
            'command': _PROSA,
            'set of numbers included to prove a plan will work': _PROSA,
            'background the other person wrote or already agreed to': _PROSA,
            'the answer itself sitting in the last line.': _PROSA,
        },
    ),
)


def _pedaco_de_busca(trecho: str) -> str:
    """O trecho como expressao: espaco casa com qualquer espaco em branco, e a borda de palavra so vale onde o trecho
    comeca ou acaba em letra ou digito ("Honestly?" e "Of course!" acabam em pontuacao)."""
    corpo = r"\s+".join(re.escape(p) for p in trecho.split(" "))
    inicio = r"(?<!\w)" if trecho[0].isalnum() else ""
    fim = r"(?!\w)" if trecho[-1].isalnum() else ""
    return inicio + corpo + fim


def _chave(trecho: str) -> str:
    return " ".join(trecho.lower().split())


_DO_TRECHO: Dict[str, Padrao] = {}
for _p in PADROES:
    for _t in _p.trechos():
        _DO_TRECHO[_chave(_t)] = _p
_BUSCA = re.compile(
    "|".join(_pedaco_de_busca(t) for t in sorted({t for p in PADROES for t in p.trechos()}, key=len, reverse=True)),
    re.IGNORECASE,
)
_DO_SINAL: Dict[str, Padrao] = {s: p for p in PADROES for s in p.sinais}
_BUSCA_SINAL = re.compile("|".join(re.escape(s) for s in sorted(_DO_SINAL, key=len, reverse=True)))


@dataclass(frozen=True)
class Marca:
    secao: int
    padrao: str
    trecho: str
    fraco_sozinho: bool
    inicio: int
    fim: int


def marcar(texto: str) -> List[Marca]:
    """Cada ocorrencia de um trecho literal ou de um sinal das secoes acima, na ordem do texto."""
    marcas = []
    for m in _BUSCA.finditer(texto or ""):
        p = _DO_TRECHO[_chave(m.group(0))]
        marcas.append(Marca(p.secao, p.titulo, m.group(0), p.fraco_sozinho, m.start(), m.end()))
    for m in _BUSCA_SINAL.finditer(texto or ""):
        p = _DO_SINAL[m.group(0)]
        marcas.append(Marca(p.secao, p.titulo, m.group(0), p.fraco_sozinho, m.start(), m.end()))
    return sorted(marcas, key=lambda x: x.inicio)
