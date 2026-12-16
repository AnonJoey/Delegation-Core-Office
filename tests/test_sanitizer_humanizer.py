"""Humanizer pattern tests for PromptSanitizer (cores/agent_harness/sanitizer/humanizer.py).

Verifies the 18 upstream Watch-for sections by SHA-256 against the MIT-licensed blader/humanizer
SKILL.md (commit 225a6f3), literal consistency, non-overlapping sections, and audit integration.
An optional live check runs if HUMANIZER_SRC points to a local checkout of blader/humanizer.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import pytest

from delegation_core.cores.agent_harness.sanitizer import humanizer
from delegation_core.cores.agent_harness.sanitizer.engine import PromptSanitizer

RAIZ = Path(__file__).resolve().parents[1]
LICENCA = RAIZ / "THIRD_PARTY_LICENSES" / "humanizer-LICENSE-MIT"
SKILL_SHA256 = "0612f1dfb1672b0ea9b97e139bf1f06cabe98d8b27424fe8ff01e1fb4cc99cad"
LINHAS_DO_ORIGINAL = "9c2c95bc40d8c6133b18bb028c3bce9265fe8801cb33fc6425837ea214e9c795"
ROTULO = "**Watch for:** "


def _serializar(secoes):
    return hashlib.sha256("\n".join(f"{n}\t{t}\t{f}\t{o}" for n, t, f, o in secoes).encode("utf-8")).hexdigest()


def _itens(linha: str) -> list[str]:
    pedacos, atual, prof, aspas = [], [], 0, False
    for c in linha:
        if c == '"':
            aspas = not aspas
        elif not aspas and c in "([":
            prof += 1
        elif not aspas and c in ")]":
            prof -= 1
        if c in ",;" and prof == 0 and not aspas:
            pedacos.append("".join(atual))
            atual = []
        else:
            atual.append(c)
    pedacos.append("".join(atual))
    itens = []
    for p in pedacos:
        p = p.strip()
        for conectivo in ("or ", "and "):
            if p.startswith(conectivo):
                p = p[len(conectivo):]
        if p:
            itens.append(p)
    return itens


def _palavras(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", s.lower())


def _subsequencia(curta: list[str], longa: list[str]) -> bool:
    it = iter(longa)
    return all(p in it for p in curta)


def test_as_linhas_sao_as_medidas_no_original():
    assert LICENCA.is_file()
    com_linha = [(p.secao, p.titulo, p.fraco_sozinho, p.observar) for p in humanizer.PADROES if p.observar]
    assert len(com_linha) == 18
    assert _serializar(com_linha) == LINHAS_DO_ORIGINAL


def test_cada_item_do_original_esta_em_literais_ou_em_fora_uma_vez():
    for p in humanizer.PADROES:
        itens = _itens(p.observar) if p.observar else []
        assert sorted(itens) == sorted(list(p.literais) + list(p.fora)), p.secao
        assert not set(p.literais) & set(p.fora), p.secao
        assert all(p.literais.values()) and all(p.fora.values()), p.secao


def test_cada_literal_so_usa_palavras_do_item_na_ordem():
    for p in humanizer.PADROES:
        for item, trechos in p.literais.items():
            for t in trechos:
                assert _subsequencia(_palavras(t), _palavras(item)), (p.secao, item, t)
                pontuacao = {c for c in t if not c.isalnum() and c not in " '"}
                assert pontuacao <= set(item), (p.secao, item, t)


def test_nenhum_trecho_em_duas_secoes():
    todos = [t.lower() for p in humanizer.PADROES for t in p.trechos()]
    assert len(todos) == len(set(todos))


def test_sinais_sao_os_caracteres_das_secoes_8_e_21():
    sinais = {p.secao: p.sinais for p in humanizer.PADROES if p.sinais}
    assert sinais == {8: (chr(0x2014), chr(0x2013), " -- "), 21: (chr(0x201C), chr(0x201D))}


def _clone() -> Path | None:
    src = os.environ.get("HUMANIZER_SRC")
    if src and (Path(src) / "SKILL.md").is_file():
        return Path(src)
    return None


def _secoes_do_original(texto: str) -> dict[int, tuple[str, str]]:
    secoes = {}
    for bloco in re.split(r"(?m)^### ", texto)[1:]:
        m = re.match(r"(\d+)\. (.*)", bloco)
        if m:
            secoes[int(m.group(1))] = (m.group(2), re.split(r"(?m)^#", bloco.split("\n", 1)[1])[0])
    return secoes


def test_o_original_ao_vivo_bate_com_cada_padrao():
    clone = _clone()
    if clone is None:
        pytest.skip("HUMANIZER_SRC not set")
    bruto = (clone / "SKILL.md").read_bytes()
    assert hashlib.sha256(bruto).hexdigest() == SKILL_SHA256
    assert (clone / "LICENSE").read_bytes() == LICENCA.read_bytes()
    secoes = _secoes_do_original(bruto.decode("utf-8"))
    com_linha = {}
    for n, (titulo, corpo) in secoes.items():
        linhas = [l[len(ROTULO):] for l in corpo.splitlines() if l.startswith(ROTULO)]
        if linhas:
            com_linha[n] = (titulo, "weak alone" in corpo.lower(), linhas[0])
    nossos = {p.secao: p for p in humanizer.PADROES}
    assert sorted(com_linha) == sorted(n for n, p in nossos.items() if p.observar)
    for n, (titulo, fraco, linha) in com_linha.items():
        assert (nossos[n].titulo, nossos[n].fraco_sozinho, nossos[n].observar) == (titulo, fraco, linha), n
    for p in humanizer.PADROES:
        titulo, corpo = secoes[p.secao]
        assert p.titulo == titulo and p.fraco_sozinho == ("weak alone" in corpo.lower())
        for s in p.sinais:
            assert s in corpo, (p.secao, s)
    assert _serializar([(n, t, f, o) for n, (t, f, o) in sorted(com_linha.items())]) == LINHAS_DO_ORIGINAL


def test_cada_trecho_e_marcado_com_a_sua_secao():
    for p in humanizer.PADROES:
        for t in p.trechos() + list(p.sinais):
            marcas = humanizer.marcar(f"Antes. {t} depois")
            assert [(m.secao, m.trecho) for m in marcas] == [(p.secao, t)], (p.secao, t)


def test_trecho_nao_casa_dentro_de_outra_palavra():
    assert humanizer.marcar("enhanced, vibrantly, delved") == []
    assert [m.trecho for m in humanizer.marcar("a crucial\n  moment")] == ["a crucial\n  moment"]


def _audit(texto):
    return PromptSanitizer().audit(texto)


def test_marca_do_humanizer_conta_no_audit():
    a = _audit("Great question! The cache is warm.")
    assert a["humanizer"] == [{"secao": 22, "padrao": "Chatbot residue", "trecho": "Great question!",
                               "fraco_sozinho": False}]
    assert a["total_violations"] == 1 and not a["is_clean"] and a["score"] == 0.9


def test_sinal_fraco_sozinho_e_marcado_mas_nao_conta():
    sozinho = _audit(f"The cache could potentially go cold {chr(0x2014)} twice.")
    assert {m["secao"] for m in sozinho["humanizer"]} == {8, 9}
    assert sozinho["total_violations"] == 2
    um = _audit("The cache could potentially go cold.")
    assert [m["secao"] for m in um["humanizer"]] == [9]
    assert um["total_violations"] == 0 and um["is_clean"]
    acompanhado = _audit("The cache could potentially go cold. Let me know.")
    assert acompanhado["total_violations"] == 2


def test_cliche_que_ja_conta_nao_conta_duas_vezes():
    a = _audit("We delve into it.")
    assert a["slop_detected"] == ["delve"] and [m["secao"] for m in a["humanizer"]] == [12]
    assert a["total_violations"] == 1


def test_purify_nao_mexe_nas_marcas():
    texto = "Great question! The cache is warm; let me know."
    assert PromptSanitizer().purify(texto) == texto
