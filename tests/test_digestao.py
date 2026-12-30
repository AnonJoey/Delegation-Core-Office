"""Digestao: pedacos por turno, map-reduce com modelo falso, conferencia de lastro, e a escolha das pendentes."""

from __future__ import annotations

from types import SimpleNamespace

from pathlib import Path

import pytest

from delegation_core import digestao_vault
from delegation_core.digestao import citacoes_sem_lastro, pedacos, resumir
from delegation_core.digestao.resumo import MAPA, REDUZIR

TRANS = """---
title: Raw transcript — consertar o crash do palworld
date: 2026-06-18
type: session-transcript
---

# Session transcript

### You *(2026-06-18 10:00)*

o jogo crasha com UE4SS

### Claude *(2026-06-18 10:01)*

Vou ver o `UE4SS-settings.ini` e o `dwmapi.dll`.

### You *(2026-06-18 10:05)*

deu certo
"""


def test_pedacos_cortam_em_turno_e_tiram_frontmatter():
    ps = pedacos(TRANS, alvo=80)
    assert len(ps) >= 2 and all("type: session-transcript" not in p for p in ps)
    assert all(p.lstrip().startswith(("### You", "### Claude", "# Session")) for p in ps)
    assert "".join(ps).count("### ") == 3


def test_linha_maior_que_o_alvo_e_dividida_e_nada_se_perde():
    """O contexto do modelo manda mais que a integridade do turno: turno acima de
    1,5x o alvo e recortado, por linha. A linha que sozinha passa do alvo (saida de
    ferramenta numa linha so) tambem e dividida (30/12/2026): inteira, nao cabia no contexto."""
    linha = "x" * 500
    t = "### You\n" + linha + "\n### Claude\nok\n"
    ps = pedacos(t, alvo=100)
    assert max(len(p) for p in ps) <= 150 and "".join(ps) == t


def test_citacao_sem_lastro():
    assert citacoes_sem_lastro("usei `dwmapi.dll` e `inventado.exe`", TRANS) == ["inventado.exe"]


def _modelo(mapa="- DONE: trocado `dwmapi.dll`", reduzir="## Resumo\nConsertado com `dwmapi.dll`."):
    chamadas = []

    def p(system, prompt):
        chamadas.append(system)
        return reduzir if system == REDUZIR else mapa
    p.chamadas = chamadas
    return p


def test_resumir_faz_map_e_reduce():
    m = _modelo()
    r = resumir(TRANS, m, alvo=80)
    assert r["resumo"].startswith("## Resumo") and r["sem_lastro"] == [] and not r["vazio"]
    assert m.chamadas.count(MAPA) == r["partes"] and m.chamadas.count(REDUZIR) == 1


def _transcricao_longa(n_turnos=36, tamanho=9_000):
    falas = []
    for i in range(n_turnos):
        falas.append(f"### You *(2026-12-03 10:{i % 60:02d})*\n\n" + f"pedido {i} " + "x" * tamanho + "\n\n")
    return "---\ntitle: longa\n---\n\n" + "".join(falas)


def test_reduce_nunca_pede_mais_que_um_pedaco():
    """36 pedacos como a transcricao do servidor (03 a 08/12/2026): o reduce de uma vez so passava do slot."""
    pedidos = []

    def modelo(system, prompt):
        pedidos.append((system, len(prompt)))
        return ("- DONE: " + "y" * 1_400) if system == MAPA else ("## Resumo\n" + "z" * 3_000)

    r = resumir(_transcricao_longa(), modelo)
    assert r["partes"] == 36 and r["resumo"].startswith("## Resumo")
    reduces = [n for s_, n in pedidos if s_ == REDUZIR]
    assert len(reduces) > 1
    assert max(reduces) <= 10_000
    assert max(n for _, n in pedidos) <= 10_000


def test_reduce_que_cabe_continua_um_pedido_so_com_as_listas_inteiras():
    pedidos = []

    def modelo(system, prompt):
        pedidos.append((system, prompt))
        return "- DONE: algo" if system == MAPA else "## Resumo\nok"

    resumir(_transcricao_longa(n_turnos=3, tamanho=500), modelo, alvo=1_000, teto_reduce=1_000)
    reduces = [p for s_, p in pedidos if s_ == REDUZIR]
    assert len(reduces) == 1 and reduces[0].count("(parte ") == 3


def test_reduce_em_etapas_para_mesmo_com_fato_maior_que_o_alvo():
    """Um fato sozinho maior que o alvo nao cabe em grupo nenhum: o laco tem que terminar."""
    chamadas = []

    def modelo(system, prompt):
        chamadas.append(system)
        assert len(chamadas) < 100, "o reduce em etapas nao terminou"
        return ("- DONE: " + "y" * 3_000) if system == MAPA else ("## Resumo\n" + "z" * 3_000)

    r = resumir(_transcricao_longa(n_turnos=4, tamanho=2_000), modelo, alvo=2_500, teto_reduce=2_500)
    assert r["resumo"].startswith("## Resumo") and chamadas.count(REDUZIR) <= 4 * 6 + 1


def test_nada_a_resumir_nao_chama_o_reduce():
    m = _modelo(mapa="NOTHING")
    r = resumir(TRANS, m, alvo=80)
    assert r["vazio"] and REDUZIR not in m.chamadas


# ── escolha das pendentes e escrita ────────────────────────────────────────

class VaultFalso:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter
    from delegation_core.config import Config
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    s = tmp_path / "Sessions"
    s.mkdir()
    (s / "2026-06-18-transcript-aaaa.md").write_text(TRANS)
    (s / "2026-06-19-transcript-bbbb.md").write_text(TRANS)
    (s / "2026-06-19-Sessao curada do dia.md").write_text("---\ntitle: curada\n---\nx")
    (s / "transcript-semdata.md").write_text(TRANS.replace("date: 2026-06-18\n", ""))  # sem data em lugar nenhum
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Sessions"])
    return VaultFalso(cfg)


def test_pendentes_pula_dia_com_sessao_curada(vault):
    nomes = [p.name for p in digestao_vault.pendentes(vault.cfg)]
    assert nomes == ["2026-06-18-transcript-aaaa.md", "transcript-semdata.md"]


def test_digerir_escreve_resumo_ligado_a_fonte_e_nao_repete(vault):
    r = digestao_vault.digerir(vault, maximo=1, perguntar=_modelo())
    assert r["pendentes_antes"] == 2 and len(r["feitos"]) == 1 and r["restam"] == 1
    nota = vault.cfg.vault / r["feitos"][0]["resumo"]
    texto = nota.read_text()
    assert "gerado_por: digestao" in texto and "digere: 2026-06-18-transcript-aaaa" in texto
    assert "[[2026-06-18-transcript-aaaa]]" in texto and "consertar o crash do palworld" in texto
    # a data do nome e a da SESSAO, nao a de hoje (facetas e boletim leem pelo nome)
    assert nota.name.startswith("2026-06-18-Resumo da sessao")
    assert "—" not in texto
    # o resumo nao conta como sessao curada do dia, e a transcricao ja feita sai da fila
    assert [p.name for p in digestao_vault.pendentes(vault.cfg)] == ["transcript-semdata.md"]


def test_transcricao_sem_data_no_nome_usa_a_do_frontmatter(vault):
    """O exportador grava `transcript-<id>.md` com a data so no frontmatter (305 de 677 brutas no
    vault do servidor, 13/12/2026). Antes, o resumo de uma sessao de 23/11 feito em 12/12 saia como
    nota de 2026-12-12, e a fila punha essas transcricoes atras de todas as datadas."""
    s = vault.cfg.vault / "Sessions"
    (s / "2026-06-18-transcript-aaaa.md").unlink()
    (s / "transcript-2c9f.md").write_text(TRANS.replace("2026-06-18", "2026-11-23"))
    assert [p.name for p in digestao_vault.pendentes(vault.cfg)] == ["transcript-2c9f.md", "transcript-semdata.md"]
    r = digestao_vault.digerir(vault, maximo=1, perguntar=_modelo())
    assert Path(r["feitos"][0]["resumo"]).name.startswith("2026-11-23-Resumo da sessao")


def test_data_da_sessao_so_vale_no_frontmatter():
    assert digestao_vault._data_da_sessao("transcript-x.md", "---\ntitle: t\n---\ndate: 2026-01-01\n") is None
    assert digestao_vault._data_da_sessao("transcript-x.md", "---\ndate: '2026-01-02'\n---\n") == "2026-01-02"
    assert digestao_vault._data_da_sessao("2026-01-03-transcript.md", "---\ndate: 2026-01-04\n---\n") == "2026-01-03"


def test_citacao_sem_lastro_vai_para_o_rodape(vault):
    m = _modelo(reduzir="## Resumo\nUsou `inventado.exe`.")
    r = digestao_vault.digerir(vault, maximo=1, perguntar=m)
    texto = (vault.cfg.vault / r["feitos"][0]["resumo"]).read_text()
    assert "a conferir: `inventado.exe`" in texto


def test_falha_de_uma_nao_para_a_fila(vault):
    def quebra(system, prompt):
        raise ConnectionError("llama fora")
    r = digestao_vault.digerir(vault, maximo=5, perguntar=quebra)
    assert len(r["falhas"]) == 2 and "llama fora" in r["falhas"][0]["erro"] and r["feitos"] == []


def test_desligado(vault):
    vault.cfg.digestao_enabled = False
    assert digestao_vault.digerir(vault) == {"desligado": True}


def test_resumo_de_uma_nao_esconde_a_outra_do_mesmo_dia(vault):
    """Se o resumo contasse como sessao curada, o dia 18/06 ficaria 'curado' e a
    segunda transcricao desse dia nunca seria resumida."""
    (vault.cfg.vault / "Sessions" / "2026-06-18-transcript-cccc.md").write_text(TRANS)
    digestao_vault.digerir(vault, maximo=1, perguntar=_modelo())
    restantes = [p.name for p in digestao_vault.pendentes(vault.cfg)]
    # uma das duas de 18/06 foi resumida; a outra TEM que continuar na fila
    assert sum(1 for n in restantes if n.startswith("2026-06-18-transcript")) == 1


def test_reuniao_sem_marca_de_turno_e_recortada_por_linha():
    """Transcricao do Teams nao tem '### You'; sem o recorte, 181 KB iam num pedaco so."""
    t = "---\ntitle: reuniao\n---\n" + "".join(f"[{i // 60}:{i % 60:02d}] Fulano: fala numero {i}\n" for i in range(3000))
    ps = pedacos(t, alvo=10_000)
    assert len(ps) > 5 and all(len(p) <= 10_000 + 60 for p in ps)
    assert "".join(ps).count("Fulano:") == 3000


def test_assunto_pula_marcacao_do_claude_code():
    from delegation_core.digestao_vault import _assunto
    bruto = ('---\ntitle: "Raw transcript - <local-command-caveat>Caveat: The messages below"\n---\n\n'
             "### You *(2026-08-27 19:36)*\n\n<local-command-caveat>Caveat: nao responda</local-command-caveat>\n\n---\n\n"
             "### You *(2026-08-27 19:37)*\n\n<command-name>/model</command-name>\n\n---\n\n"
             "### Claude *(2026-08-27 19:37)*\n\nok\n\n### You *(2026-08-27 19:38)*\n\n"
             "palworld crashed after our <b>previous</b> modifications\nmais texto\n")
    assert _assunto(bruto, "2026-08-28-transcript-x") == "palworld crashed after our previous modifications"
    normal = '---\ntitle: "Raw transcript - Instalar o soteria-pmo"\n---\n### You\n\nqualquer'
    assert _assunto(normal, "stem") == "Instalar o soteria-pmo"
    assert _assunto("---\ntitle: \"<x>\"\n---\n### You\n\n<y>\n", "stem") == "stem"
