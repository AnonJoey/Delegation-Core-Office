"""Transcricao que falha sozinha na fila, e transcricao regravada sem mudar.

Relatorio de um Mac de 15/12/2026: 4 transcricoes foram tentadas de hora em hora, das 09h29 as 13h27, e
falharam todas as vezes (21 falhas). Dois motivos somados:

1. a falha so contava quando outra transcricao dava certo na mesma execucao, e a fila so tinha as 4;
2. a rotina diaria regravou 79 de 1.634 transcricoes, e essas 4 ficaram com o mesmo tamanho e outro mtime. A
   assinatura era tamanho:mtime, e duas que ja estavam fora da fila voltaram.
"""

import json
import os

import pytest

from delegation_core import digestao_vault
from delegation_core.config import Config
from delegation_core.digestao.resumo import REDUZIR
from delegation_core.hooks import session_export

NOME = "transcript-573703eb-parte-01.md"
FALA = "### You\n\nconsertar o crash do palworld\n\n### Claude\n\nentao movi a dll e o jogo abriu.\n"


class _Vault:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import config, notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "estado")
    (tmp_path / "estado").mkdir()
    raiz = tmp_path / "vault"
    (raiz / "Sessions").mkdir(parents=True)
    return _Vault(Config(vault_path=str(raiz), vault_folders=["Sessions"], engine_mode="local"))


def _nota(vault, nome=NOME, marca="QUEBRA", exportada="2026-12-13T07:11:00"):
    p = vault.cfg.vault / "Sessions" / nome
    p.write_text(f"---\ntitle: \"Raw transcript - x\"\nexported_at: {exportada}\n---\n\n{FALA}\n{marca}\n",
                 encoding="utf-8")
    return p


def _modelo(quebra_em="QUEBRA", chamadas=None):
    def perguntar(system, prompt):
        if chamadas is not None:
            chamadas.append(prompt)
        if quebra_em in prompt:
            raise RuntimeError("the local model answered with a tool call instead of text: Bash({})")
        return "## Resumo\nx" if system == REDUZIR else "- fato"
    return perguntar


def _adiantar_mtime(p):
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 86_400 * 10**9))


# ── a falha conta quando o modelo esta no ar, mesmo sem nenhuma que deu certo ──

def test_fila_so_de_transcricoes_que_falham_se_esvazia(vault):
    p = _nota(vault)
    for i in range(digestao_vault.LIMITE_FALHAS):
        assert p in digestao_vault.pendentes(vault.cfg), f"saiu antes da hora, na volta {i}"
        r = digestao_vault.digerir(vault, perguntar=_modelo())
        assert r["feitos"] == [] and len(r["falhas"]) == 1
    assert digestao_vault.pendentes(vault.cfg) == []
    assert digestao_vault.travadas(vault.cfg) == [NOME]


def test_modelo_que_nao_responde_nem_ao_pedido_de_prova_nao_conta_falha(vault):
    """Servidor no ar com o modelo quebrado (resposta vazia a tudo): a culpa nao e da transcricao."""
    _nota(vault)

    def mudo(system, prompt):
        raise RuntimeError("llama.cpp answered with an empty message (finish_reason='stop')")
    for _ in range(digestao_vault.LIMITE_FALHAS + 1):
        digestao_vault.digerir(vault, perguntar=mudo)
    assert digestao_vault._falhas_conhecidas(vault.cfg) == {}


def test_pedido_de_prova_com_resposta_em_branco_nao_vale(vault):
    _nota(vault)

    def em_branco(system, prompt):
        if "QUEBRA" in prompt:
            raise RuntimeError("falhou")
        return "  \n"
    digestao_vault.digerir(vault, perguntar=em_branco)
    assert digestao_vault._falhas_conhecidas(vault.cfg) == {}


def test_o_pedido_de_prova_so_sai_quando_tudo_falhou(vault):
    _nota(vault)
    _nota(vault, "transcript-boa.md", marca="")
    chamadas = []
    digestao_vault.digerir(vault, perguntar=_modelo(chamadas=chamadas))
    assert digestao_vault._PROVA not in chamadas, "outra deu certo: nao precisava perguntar"
    assert digestao_vault._falhas_conhecidas(vault.cfg)[NOME]["n"] == 1
    chamadas.clear()
    digestao_vault.digerir(vault, perguntar=_modelo(chamadas=chamadas))
    assert chamadas.count(digestao_vault._PROVA) == 1


def test_servidor_travado_nao_recebe_o_pedido_de_prova(vault):
    """Com o servidor travado a prova esperaria o prazo inteiro de novo."""
    from delegation_core.engine import ServidorTravado
    _nota(vault, "transcript-b.md")
    _nota(vault, "transcript-a.md", marca="TRAVA")
    # a fila vai da mais nova para a mais velha: a que falha vem antes da que trava
    _adiantar_mtime(vault.cfg.vault / "Sessions" / "transcript-b.md")
    chamadas = []

    def perguntar(system, prompt):
        chamadas.append(prompt)
        if "TRAVA" in prompt:
            raise ServidorTravado("parou")
        raise RuntimeError("falhou")
    r = digestao_vault.digerir(vault, perguntar=perguntar)
    assert r["servidor_travado"] == "parou" and len(r["falhas"]) == 1
    assert digestao_vault._PROVA not in chamadas
    assert digestao_vault._falhas_conhecidas(vault.cfg) == {}


# ── regravar sem mudar o conteudo nao e mudar ──────────────────────────────

def test_travada_regravada_com_o_mesmo_corpo_continua_fora_da_fila(vault):
    p = _nota(vault)
    for _ in range(digestao_vault.LIMITE_FALHAS):
        digestao_vault.digerir(vault, perguntar=_modelo())
    _nota(vault, exportada="2026-12-15T07:11:00")
    _adiantar_mtime(p)
    assert digestao_vault.pendentes(vault.cfg) == []
    _nota(vault, marca="QUEBRA e cresceu")
    assert p in digestao_vault.pendentes(vault.cfg), "o corpo mudou: tem que voltar"


def test_a_contagem_continua_depois_de_regravada(vault):
    p = _nota(vault)
    digestao_vault.digerir(vault, perguntar=_modelo())
    _nota(vault, exportada="2026-12-15T07:11:00")
    _adiantar_mtime(p)
    digestao_vault.digerir(vault, perguntar=_modelo())
    assert digestao_vault._falhas_conhecidas(vault.cfg)[NOME]["n"] == 2


def test_a_contagem_recomeca_quando_o_corpo_muda(vault):
    _nota(vault)
    for _ in range(digestao_vault.LIMITE_FALHAS - 1):
        digestao_vault.digerir(vault, perguntar=_modelo())
    _nota(vault, marca="QUEBRA e cresceu")
    digestao_vault.digerir(vault, perguntar=_modelo())
    assert digestao_vault._falhas_conhecidas(vault.cfg)[NOME]["n"] == 1


def test_vazia_regravada_com_o_mesmo_corpo_nao_volta(vault):
    p = _nota(vault, marca="")
    r = digestao_vault.digerir(vault, perguntar=lambda s, t: "NOTHING")
    assert r["vazias"] == [NOME]
    _nota(vault, marca="", exportada="2026-12-15T07:11:00")
    _adiantar_mtime(p)
    assert digestao_vault.pendentes(vault.cfg) == []


def test_progresso_de_transcricao_regravada_e_aproveitado(vault):
    p = _nota(vault, marca="")
    digestao_vault._guardador(p, digestao_vault._assinatura(p), 1)(0, "- fato guardado")
    _nota(vault, marca="", exportada="2026-12-15T07:11:00")
    _adiantar_mtime(p)
    assert digestao_vault._progresso(p) == {0: "- fato guardado"}
    _nota(vault, marca="outro corpo")
    assert digestao_vault._progresso(p) == {}


def test_reexportar_pelo_gancho_nao_muda_o_corpo(vault, monkeypatch):
    """O gancho do repositorio poe a hora do export no frontmatter E numa linha do corpo."""
    from datetime import datetime as _dt
    msgs = [{"role": "user", "text": "oi QUEBRA", "ts": "2026-12-01T14:00:00"}]
    hashes = []
    for quando in (_dt(2026, 12, 13, 7, 11), _dt(2026, 12, 15, 9, 30)):
        class _Relogio(_dt):
            @classmethod
            def now(cls, tz=None, _q=quando):
                return _q
        monkeypatch.setattr(session_export, "datetime", _Relogio)
        texto = session_export._format_markdown(msgs, "573703eb-x", "/x")
        assert f"{quando:%Y-%m-%d %H:%M}" in texto, "o teste tem que ver a hora mudar"
        hashes.append(digestao_vault._hash_do_corpo(texto))
    assert hashes[0] == hashes[1]


# ── o que ja estava gravado no formato antigo, tamanho:mtime ───────────────

def test_estado_antigo_vale_enquanto_o_arquivo_nao_for_regravado(vault):
    p = _nota(vault)
    st = p.stat()
    antiga = f"{st.st_size}:{st.st_mtime_ns}"
    digestao_vault._lembrar_falhas(vault.cfg, {NOME: {"assinatura": antiga, "n": 3, "erro": "x"}})
    assert digestao_vault.pendentes(vault.cfg) == []
    digestao_vault._lembrar_falhas(vault.cfg, {NOME: {"assinatura": antiga, "n": 1, "erro": "x"}})
    digestao_vault.digerir(vault, perguntar=_modelo())
    gravada = json.loads((vault.cfg.vault / ".digestao" / "falhas.json").read_text(encoding="utf-8"))[NOME]
    assert gravada["n"] == 2 and gravada["assinatura"].startswith(antiga + ":"), gravada


def test_estado_antigo_deixa_de_valer_quando_o_arquivo_e_regravado(vault):
    """Sem hash guardado nao da para saber se o corpo mudou: a transcricao volta e e contada de novo."""
    p = _nota(vault)
    st = p.stat()
    digestao_vault._lembrar_falhas(vault.cfg, {NOME: {"assinatura": f"{st.st_size}:{st.st_mtime_ns}", "n": 3,
                                                       "erro": "x"}})
    _adiantar_mtime(p)
    assert p in digestao_vault.pendentes(vault.cfg)


def test_arquivo_intocado_nao_e_relido_para_conferir(vault, monkeypatch):
    """Tamanho e mtime iguais bastam; o corpo so e lido quando eles mudam."""
    _nota(vault)
    for _ in range(digestao_vault.LIMITE_FALHAS):
        digestao_vault.digerir(vault, perguntar=_modelo())

    def _nao(texto):
        raise AssertionError("leu o corpo sem precisar")
    monkeypatch.setattr(digestao_vault, "_hash_do_corpo", _nao)
    assert digestao_vault.pendentes(vault.cfg) == []
