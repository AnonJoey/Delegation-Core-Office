"""Corte da nota em fim de linha (`chunk_text_em_linha`, `vault_chunk_at_line_end`).

`chunk_text` corta a cada `max_chars - overlap` caracteres contados do comeco:
uma edicao no meio de uma nota grande muda o texto de todo trecho depois dela, e
o reaproveitamento de vetor do `index_note` so salva os de antes. Medido em
10/12/2026 numa nota de 2,07 milhoes de caracteres editada a 39,4%: 436 de 719
trechos a reembutir. O corte em fim de linha decide onde cortar pelo texto em
volta, e a mesma edicao muda um trecho.

A troca de corte nao pode reembutir o vault: a nota guardada no corte antigo
segue valendo para o `_indexada_igual` enquanto o texto dela nao mudar.
"""

import os
import subprocess
import sys
from types import SimpleNamespace

from delegation_core.embeddings import (
    _trechos_proprios_em_linha,
    chunk_text,
    chunk_text_em_linha,
)

MAX, OV = 3072, 200


def _nota(linhas=4000, semente=0):
    import random
    r = random.Random(semente)
    palavras = "vault nota trecho busca indice daemon servidor reuniao cliente projeto".split()
    return "".join(
        " ".join(r.choice(palavras) for _ in range(r.randint(1, 18))) + "\n" for _ in range(linhas)
    )


def test_texto_que_cabe_volta_inteiro_como_no_corte_fixo():
    t = "uma linha\noutra linha\n"
    assert chunk_text_em_linha(t, MAX, OV) == [t] == chunk_text(t, MAX, OV)


def test_trechos_proprios_juntos_sao_o_texto_e_cada_trecho_cabe():
    t = _nota()
    proprios = _trechos_proprios_em_linha(t, MAX - OV)
    assert "".join(proprios) == t
    trechos = chunk_text_em_linha(t, MAX, OV)
    assert len(trechos) == len(proprios) > 10
    assert all(len(c) <= MAX for c in trechos)
    for i, (c, p) in enumerate(zip(trechos, proprios)):
        assert c.endswith(p)
        cauda = c[: len(c) - len(p)]
        assert len(cauda) <= OV
        if i:
            assert proprios[i - 1].endswith(cauda)


def test_todo_trecho_fecha_em_fim_de_linha_e_a_sobreposicao_comeca_numa():
    trechos = chunk_text_em_linha(_nota(), MAX, OV)
    assert all(c.endswith("\n") for c in trechos)
    # A sobreposicao comeca num comeco de linha: o trecho anterior tem "\n" logo antes.
    proprios = _trechos_proprios_em_linha(_nota(), MAX - OV)
    for i in range(1, len(trechos)):
        cauda = trechos[i][: len(trechos[i]) - len(proprios[i])]
        if cauda:
            antes = proprios[i - 1][: len(proprios[i - 1]) - len(cauda)]
            assert antes.endswith("\n")


def test_edicao_no_meio_muda_poucos_trechos_e_o_corte_fixo_muda_todos_depois():
    t = _nota(6000)
    meio = t.index("\n", len(t) * 2 // 5) + 1
    editado = t[:meio] + "uma linha nova no meio da nota\n" + t[meio:]

    def mudam(cortar):
        velhos = set(cortar(t, MAX, OV))
        novos = cortar(editado, MAX, OV)
        return sum(1 for c in novos if c not in velhos), len(novos)

    linha, total = mudam(chunk_text_em_linha)
    fixo, total_fixo = mudam(chunk_text)
    assert linha <= 3, (linha, total)
    assert fixo > total_fixo // 2, (fixo, total_fixo)


def test_linha_maior_que_o_teto_vira_pedacos_e_nada_se_perde():
    t = "curta\n" + "x" * (3 * MAX) + "\nfim\n"
    proprios = _trechos_proprios_em_linha(t, MAX - OV)
    assert "".join(proprios) == t
    assert all(len(c) <= MAX for c in chunk_text_em_linha(t, MAX, OV))


def test_tamanhos_de_config_absurdos_nao_travam():
    assert chunk_text_em_linha("abc\n" * 50, 0, 10) == ["abc\n" * 50]
    trechos = chunk_text_em_linha("abcdefgh\n" * 200, 40, 40)
    assert trechos and all(len(c) <= 40 for c in trechos)


def test_o_corte_e_o_mesmo_em_todo_processo():
    """O daemon e o reindex da noite precisam cortar no mesmo lugar: `hash()` de
    str muda com o PYTHONHASHSEED, entao o sorteio da linha nao pode usa-lo."""
    codigo = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from delegation_core.embeddings import chunk_text_em_linha;"
        "import hashlib, random;"
        "r = random.Random(7);"
        "t = ''.join(' '.join(str(r.random()) for _ in range(r.randint(1, 9))) + '\\n' for _ in range(3000));"
        "print(hashlib.sha256(repr(chunk_text_em_linha(t, 3072, 200)).encode()).hexdigest())"
    )
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    saidas = set()
    for semente in ("1", "2", "3"):
        env = {**os.environ, "PYTHONHASHSEED": semente}
        saidas.add(subprocess.run([sys.executable, "-c", codigo, src], env=env,
                                  capture_output=True, text=True, check=True).stdout)
    assert len(saidas) == 1


class _Colecao:
    def __init__(self, linhas):
        self.linhas = linhas

    def get(self, where=None, include=None):
        return {"ids": list(self.linhas), "documents": list(self.linhas.values())}


def _vault(em_linha=True):
    from delegation_core.vault import VaultManager
    v = VaultManager.__new__(VaultManager)
    v._ensure_ready = lambda: None
    v.cfg = SimpleNamespace(bge_model="BAAI/bge-m3", vault_chunk_size=MAX,
                            embed_max_seq_length=2048, vault_chunk_overlap=OV,
                            vault_chunk_at_line_end=em_linha)
    return v


def test_nota_guardada_no_corte_antigo_segue_igual_e_nao_e_reembutida():
    from delegation_core.embeddings import texto_indexavel
    t = _nota()
    v = _vault()
    antigos = chunk_text(texto_indexavel(t), MAX, OV)
    novos = chunk_text_em_linha(texto_indexavel(t), MAX, OV)
    assert antigos != novos
    v.collection = _Colecao({f"n.md::chunk_{i}": c for i, c in enumerate(antigos)})
    assert v._indexada_igual("n.md", t)
    v.collection = _Colecao({f"n.md::chunk_{i}": c for i, c in enumerate(novos)})
    assert v._indexada_igual("n.md", t)
    # Texto mudou: nenhum dos dois cortes bate, e a nota e reindexada.
    assert not v._indexada_igual("n.md", t + "linha nova\n")


def test_a_nota_e_cortada_pelo_corte_da_config():
    from delegation_core.embeddings import texto_indexavel
    t = texto_indexavel(_nota())
    assert _vault(True)._pedacos_da_nota(t) == chunk_text_em_linha(t, MAX, OV)
    assert _vault(False)._pedacos_da_nota(t) == chunk_text(t, MAX, OV)
