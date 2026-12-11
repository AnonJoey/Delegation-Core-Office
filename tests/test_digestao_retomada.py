"""Transcricao grande nao recomeca do zero: o map guarda cada pedaco e a execucao seguinte continua dali.

No Mac com mlx_lm.server de 11/12/2026 a primeira da fila tinha 3.605 KB (a mediana da fila era 39 KB),
uns 370 pedidos ao modelo antes de gravar o resumo. O servidor travou no meio, a digestao parou, e na
execucao seguinte a mesma transcricao comecava do primeiro pedaco. O prazo da tarefa horaria (900 s) so
era conferido entre uma transcricao e outra, entao tambem nao a interrompia.
"""

from __future__ import annotations

import json
import logging
import re

import pytest

from delegation_core import digestao_vault
from delegation_core.config import Config
from delegation_core.digestao import resumir
from delegation_core.digestao.resumo import MAPA, REDUZIR
from delegation_core.engine import ServidorTravado

N = 6
NOME = "2026-06-24-transcript-grande.md"


def _transcricao(n=N, marca=""):
    # cada turno passa de metade do ALVO: um turno por pedaco
    turnos = [f"### You\n\npedido {i}{marca} " + "x" * 6_000 + "\n\n" for i in range(n)]
    return "---\ntitle: grande\n---\n\n" + "".join(turnos)


class _Vault:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    (tmp_path / "Sessions").mkdir()
    (tmp_path / "Sessions" / NOME).write_text(_transcricao(), encoding="utf-8")
    return _Vault(Config(vault_path=str(tmp_path), vault_folders=["Sessions"], engine_mode="local"))


class _Relogio:
    """time falso para o digestao_vault: cada pedido ao modelo anda `passo` segundos."""

    def __init__(self):
        self.agora = 0.0

    def monotonic(self):
        return self.agora


@pytest.fixture
def relogio(monkeypatch):
    r = _Relogio()
    monkeypatch.setattr(digestao_vault, "time", r)
    return r


def _modelo(pedidos, relogio=None, passo=10.0, travar_em=None):
    def perguntar(system, prompt):
        if system == REDUZIR:
            pedidos.append("reduce")
            feitos = sorted(set(re.findall(r"DONE: pedido (\d+)", prompt)), key=int)
            return "## Resumo\npedidos " + ",".join(feitos)
        i = int(re.search(r"pedido (\d+)", prompt).group(1))
        if travar_em is not None and i == travar_em:
            raise ServidorTravado("the local model server is stuck")
        pedidos.append(i)
        if relogio is not None:
            relogio.agora += passo
        return f"- DONE: pedido {i}"
    return perguntar


def _progresso(nome=NOME):
    return digestao_vault._arquivo_de_progresso(digestao_vault.Path(nome))


def test_prazo_interrompe_no_meio_e_a_proxima_execucao_continua(vault, relogio):
    pedidos = []
    r = digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, relogio), prazo_s=25)
    # 10 s por pedaco: os pedacos 0, 1 e 2 levam o relogio a 30, e o prazo (25) para antes do 3
    assert pedidos == [0, 1, 2]
    assert r["feitos"] == [] and r["falhas"] == []
    assert r["interrompida_pelo_prazo"] == {"transcricao": NOME, "pedacos_feitos": 3, "pedacos": N}
    assert _progresso().is_file()

    pedidos.clear()
    r = digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, relogio), prazo_s=1_000)
    assert pedidos == [3, 4, 5, "reduce"]
    assert len(r["feitos"]) == 1 and r["feitos"][0]["pedacos_de_execucao_anterior"] == 3
    nota = (vault.cfg.vault / r["feitos"][0]["resumo"]).read_text(encoding="utf-8")
    assert "pedidos 0,1,2,3,4,5" in nota
    assert not _progresso().exists()


def test_servidor_travado_no_meio_guarda_o_que_ja_foi_respondido(vault):
    pedidos = []
    r = digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, travar_em=4))
    assert pedidos == [0, 1, 2, 3] and "servidor_travado" in r

    pedidos.clear()
    r = digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos))
    assert pedidos == [4, 5, "reduce"] and len(r["feitos"]) == 1


def test_falha_da_transcricao_tambem_guarda_o_que_ja_foi_respondido(vault):
    pedidos = []

    def ruim(system, prompt):
        if "pedido 2" in prompt and system == MAPA:
            raise RuntimeError("resposta vazia")
        return _modelo(pedidos)(system, prompt)

    r = digestao_vault.digerir(vault, maximo=3, perguntar=ruim)
    assert pedidos == [0, 1] and len(r["falhas"]) == 1
    pedidos.clear()
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos))
    assert pedidos == [2, 3, 4, 5, "reduce"]


def test_transcricao_que_mudou_descarta_o_progresso(vault):
    pedidos = []
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, travar_em=3))
    assert pedidos == [0, 1, 2]
    (vault.cfg.vault / "Sessions" / NOME).write_text(_transcricao(marca="b"), encoding="utf-8")
    pedidos.clear()
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos))
    assert pedidos == [0, 1, 2, 3, 4, 5, "reduce"]


def test_linha_cortada_por_uma_queda_so_perde_aquele_pedaco(vault):
    pedidos = []
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, travar_em=2))
    assert pedidos == [0, 1]
    arq = _progresso()
    bruto = arq.read_bytes()
    arq.write_bytes(bruto[:-8])  # a resposta do pedaco 1 ficou pela metade, sem a quebra de linha

    pedidos.clear()
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, travar_em=3))
    assert pedidos == [1, 2]

    pedidos.clear()
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos))
    # o pedaco 1 refeito foi gravado numa linha propria, e nao colado na linha cortada
    assert pedidos == [3, 4, 5, "reduce"]


def test_prazo_ja_vencido_ainda_anda_um_pedaco_por_execucao(vault, relogio):
    """Sem isto, uma execucao que comeca com o prazo quase no fim nao faria nada, e a seguinte tambem."""
    rodadas = 0
    pedidos = []
    while True:
        rodadas += 1
        assert rodadas <= N + 1, "a digestao parou de andar"
        r = digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, relogio, passo=100.0),
                                   prazo_s=1)
        if r["feitos"]:
            break
    assert [p for p in pedidos if p != "reduce"] == list(range(N))
    assert pedidos.count("reduce") == 1


def test_o_log_diz_qual_transcricao_comecou_e_quantos_pedacos_tem(vault, caplog):
    pedidos = []
    with caplog.at_level(logging.INFO, logger="digestao"):
        digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos, travar_em=3))
        digestao_vault.digerir(vault, maximo=3, perguntar=_modelo(pedidos))
    linhas = [r.getMessage() for r in caplog.records if r.name == "digestao"]
    assert any(f"comeca {NOME}" in l and f"{N} pedacos)" in l for l in linhas), linhas
    assert any("3 ja feitos numa execucao anterior" in l for l in linhas), linhas
    assert any("servidor travado" in l for l in linhas), linhas
    assert any("resumida" in l for l in linhas), linhas


def test_cabecalho_do_progresso_diz_arquivo_e_corte(vault):
    digestao_vault.digerir(vault, maximo=3, perguntar=_modelo([], travar_em=1))
    cab = json.loads(_progresso().read_text(encoding="utf-8").splitlines()[0])
    assert cab["alvo"] == digestao_vault.ALVO
    assert cab["assinatura"] == digestao_vault._assinatura(vault.cfg.vault / "Sessions" / NOME)


# --- o resumir sozinho, sem vault ---

def test_resumir_nao_pede_o_que_ja_esta_feito_e_guarda_o_que_pede():
    pedidos, guardados = [], []
    r = resumir(_transcricao(), _modelo(pedidos), feitas={0: "- DONE: pedido 0", 2: "NOTHING"},
                guardar=lambda i, resp: guardados.append(i))
    assert pedidos == [1, 3, 4, 5, "reduce"]
    assert guardados == [1, 3, 4, 5]
    assert r["resumo"] == "## Resumo\npedidos 0,1,3,4,5"


def test_resumir_com_tudo_feito_faz_o_reduce_mesmo_com_parar_verdadeiro():
    """O reduce nao e interrompido: nada dele fica guardado, e interromper o faria recomecar sempre."""
    pedidos = []
    feitas = {i: f"- DONE: pedido {i}" for i in range(N - 1)}
    r = resumir(_transcricao(), _modelo(pedidos), feitas=feitas, parar=lambda: True)
    assert pedidos == [N - 1, "reduce"]
    assert not r.get("interrompido") and r["resumo"].startswith("## Resumo")
