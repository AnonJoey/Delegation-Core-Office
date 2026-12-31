"""Regressoes que a revisao de 30/12/2026 achou nas proprias correcoes do dia, em busca, renomeacao, PDF e passagem."""
import json
import os
import random
import subprocess
import sys
import threading
import time
import types
from datetime import datetime

import pytest

from delegation_core import doctor, jobs, notewriter, organizer, sonho_vault, vigia
from delegation_core import passagem_vault as pv
from delegation_core.config import Config
from delegation_core.dashboard_api import _build_vault_graph
from delegation_core.extractor import extract, is_no_text_stub
from delegation_core.hooks.session_export import _destino
from delegation_core.index_lock import abrir_cliente
from delegation_core.nome_de_nota import achar_por_nome
from delegation_core.resposta.responder import _norm_pos, janela
from tests._espera import PRAZO_S
from tests.test_ingestao_30_12 import _manter, v  # noqa: F401
from tests.test_rename_note import FakeVault
from tests.test_varredura_indice_saidas_30_12 import _pdf


def _vault(pasta, folders=("Reference", "Decisions")):
    for f in folders:
        (pasta / f).mkdir(parents=True, exist_ok=True)
    return FakeVault(Config(vault_path=str(pasta), vault_folders=list(folders)))


def _janela_direta(texto, termos, tamanho):
    tn = _norm_pos(texto)
    pos = sorted((i, t) for t in set(termos) for i in range(len(tn)) if tn.startswith(t, i))
    melhor, ini = -1, 0
    for i, (p, _) in enumerate(pos):
        dentro = {t for q, t in pos[i:] if q < p + tamanho}
        if len(dentro) > melhor:
            melhor, ini = len(dentro), max(0, p - 200)
    return texto[ini:ini + tamanho]


def test_a_janela_escolhida_e_a_mesma_da_conta_direta():
    sorteio = random.Random(7)
    for _ in range(40):
        texto = " ".join(sorteio.choice(["prazo", "multa", "juros", "nada", "outra coisa"]) for _ in range(400))
        assert janela(texto, ["prazo", "multa", "juros"], 120) == _janela_direta(texto, ["prazo", "multa", "juros"], 120)


def test_o_trabalho_da_janela_cresce_com_o_texto_e_nao_com_o_quadrado():
    def passos(repeticoes):
        conta = 0

        def rastro(quadro, evento, _):
            nonlocal conta
            if quadro.f_code.co_filename.endswith("responder.py") and "norm" not in quadro.f_code.co_name:
                quadro.f_trace_opcodes = True
                conta += evento == "opcode"
                return rastro
            return None

        texto = "o prazo do imposto " * repeticoes
        antes = sys.gettrace()
        sys.settrace(rastro)
        try:
            janela(texto, ["prazo", "imposto"], 1500)
        finally:
            sys.settrace(antes)
        return conta

    assert passos(1600) < 3 * passos(800)


def test_renomear_nao_mexe_fora_do_vault_nem_em_pasta_que_nao_e_do_config(tmp_path):
    raiz = tmp_path / "vault"
    vault = _vault(raiz)
    (raiz / "Reference/2026-08-22-Diag.md").write_text("corpo\n")
    (raiz / "Reference/c.md").write_text("[[2026-08-22-Diag]]\n")
    (raiz / "MEMORY.md").write_text("[[2026-08-22-Diag]]\n")
    fora, pacote = tmp_path / "fora.md", raiz / "node_modules/p/README.md"
    pacote.parent.mkdir(parents=True)
    for p in (fora, pacote):
        p.write_text("[[2026-08-22-Diag]]\n")
    try:
        (raiz / "AGENTS.md").symlink_to(fora)
    except OSError:
        pytest.skip("sem permissao para criar atalho")
    r = notewriter.rename_note(vault, "Reference/2026-08-22-Diag.md", "Novo")
    assert r["status"] == "ok" and sorted(r["referrers"]) == ["MEMORY.md", "Reference/c.md"]
    assert "Diag" in fora.read_text() and "Diag" in pacote.read_text()
    assert "Diag" not in (raiz / "MEMORY.md").read_text()


@pytest.mark.parametrize("paginas", [
    [["Recebido no protocolo geral em 12 de dezembro de 2026, via 1"] if i % 6 == 0 else None for i in range(60)],
    [["Contrato de prestacao de servicos entre as partes abaixo assinadas"] * 3] + [None] * 59,
], ids=["carimbos", "capa"])
def test_pdf_escaneado_com_carimbo_ou_capa_nao_vai_ao_modelo(v, monkeypatch, paginas):  # noqa: F811
    p = _pdf(v.cfg.vault / "_inbox" / "e.pdf", paginas)
    assert is_no_text_stub(extract(p))
    v.cfg.synthesis_enabled = True
    chamadas = []

    async def sintetizar(engine, sc, raw, *a):
        chamadas.append(raw)
        return "---\ntitle: x\n---\n## Summary\ninventado\n"

    monkeypatch.setattr(organizer, "synthesize", sintetizar)
    r = _manter(v)
    assert chamadas == [] and len(r["stubs"]) == 1


# ── passagem ─────────────────────────────────────────────────────────────────

@pytest.fixture
def passagem(tmp_path):
    yield {"passagem_enabled": True, "passagem_path": str(tmp_path / "p.db")}
    pv.fechar_todos()


def test_passagem_com_projeto_escolhido_vale_em_qualquer_pasta(tmp_path, passagem):
    a, b = tmp_path / "a/web", tmp_path / "b/api"
    for x in (a, b):
        (x / ".git").mkdir(parents=True)
    pv.criar_manual(passagem, "resumo", projeto="loja", cwd=str(a))
    assert pv.pegar(passagem, projeto="loja", cwd=str(b))["handoff"]
    pv.criar_manual(passagem, "resumo", projeto="api", cwd=str(a))
    assert pv.ao_comecar(passagem, {"session_id": "s", "cwd": str(b)})


def test_passagem_vale_entre_worktrees_do_mesmo_repositorio(tmp_path, passagem):
    a, wt = tmp_path / "api", tmp_path / "wt/api"
    a.mkdir()
    for x in (["init"], ["commit", "--allow-empty", "-m", "x"], ["worktree", "add", str(wt)]):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", "-C", str(a), *x], check=True, capture_output=True)
    for de, para in ((a, wt), (wt, a)):
        pv.criar_manual(passagem, "resumo", cwd=str(de))
        assert pv.pegar(passagem, cwd=str(para))["handoff"]


# ── doctor, painel, indice e nomes ───────────────────────────────────────────

@pytest.mark.parametrize("sub", ["", "src"])
def test_doctor_ve_o_grafo_atrasado_por_merge(tmp_path, sub):
    r = tmp_path / "r"
    (r / "src").mkdir(parents=True)

    def g(*x, d="2026-01-01"):
        env = dict(os.environ, GIT_COMMITTER_DATE=d + "T12:00:00", GIT_AUTHOR_DATE=d + "T12:00:00")
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", "-C", str(r), *x],
                       check=True, capture_output=True, env=env)

    g("init", "-b", "main")
    (r / "src/a.py").write_text("1")
    g("add", ".")
    g("commit", "-m", "a")
    g("checkout", "-b", "f")
    (r / "src/b.py").write_text("2")
    g("add", ".")
    g("commit", "-m", "b", d="2026-01-05")
    g("checkout", "main")
    g("merge", "--no-ff", "-m", "m", "f", d="2026-01-20")
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"g": {"source_path": str(r / sub), "built_at": "2026-01-10T00:00:00"}}))
    assert "2026-01-20" in doctor.check_grafo_desatualizado(types.SimpleNamespace(graphs_registry_path=reg))["detail"]


def test_pasta_do_config_dentro_de_outra_nao_duplica_a_nota(tmp_path):
    vault = _vault(tmp_path, ("Reference", "Reference/Sub"))
    (tmp_path / "Reference/Sub/n.md").write_text("[[m]]\n")
    (tmp_path / "Reference/m.md").write_text("x\n")
    g = _build_vault_graph(vault.cfg)
    assert g["total_nodes"] == 2 and len(g["edges"]) == 1


def test_indice_de_outro_esquema_se_refaz(v):  # noqa: F811
    import sqlite3
    v.cfg.index_backend = "sqlite"
    abrir_cliente(v.cfg).close()
    con = sqlite3.connect(v.cfg.sqlite_path / "indice.db")
    con.executescript("DROP TABLE esquema; CREATE TABLE esquema(x)")
    con.close()
    abrir_cliente(v.cfg).close()
    assert any("danificado" in p.name for p in v.cfg.sqlite_path.parent.iterdir())


def test_achar_por_nome_so_com_pontuacao_nao_traz_nada(v):  # noqa: F811
    for n in ("a_b", "untitled", "Projeto X", "Plano_ fase 2"):
        (v.cfg.vault / "Reference" / f"{n}.md").write_text("x")
    for q in ("?", "???", "*", ":", "|", "...", "Projeto X" + " " * 60 + "nada a ver com isso"):
        assert achar_por_nome(v, q) == [], q
    assert [x["path"] for x in achar_por_nome(v, "Plano: fase 2")] == ["Reference/Plano_ fase 2.md"]


def test_nota_que_so_cita_a_si_mesma_pelo_alias_e_orfa(v):  # noqa: F811
    nota, texto = v.cfg.vault / "Reference/2026-01-01-Plano.md", "---\ntitle: P\naliases: [Pl]\n---\n\n# P\n\nveja [[Pl]] aqui"
    nota.write_text(texto + "\n")
    assert v.get_health_summary(force=True)["orphans"] == 1
    nota.write_text(texto + " e [[outra]]\n")
    (v.cfg.vault / "Reference/outra.md").write_text("veja [[Pl]]\n")
    assert v.get_health_summary(force=True)["orphans"] == 0


def test_nota_sem_data_citada_pela_homonima_datada_nao_e_orfa(v):  # noqa: F811
    (v.cfg.vault / "Reference/plano.md").write_text("texto\n")
    (v.cfg.vault / "Reference/2026-01-01-plano.md").write_text("veja [[plano]]\n")
    (v.cfg.vault / "Reference/b.md").write_text("veja [[2026-01-01-plano]] e [[b]]\n")
    assert v.get_health_summary(force=True)["orphans"] == 1  # so a `b`


def test_link_curto_de_nota_fora_do_config_fica_como_esta(tmp_path):
    vault = _vault(tmp_path)
    (tmp_path / "Antigas").mkdir()
    (tmp_path / "Antigas/Diag.md").write_text("outra\n")
    (tmp_path / "Reference/2026-08-22-Diag.md").write_text("corpo\n")
    (tmp_path / "Reference/b.md").write_text("[[Diag]] e [[2026-08-22-Diag]]\n")
    notewriter.rename_note(vault, "Reference/2026-08-22-Diag.md", "Laudo")
    assert (tmp_path / "Reference/b.md").read_text() == "[[Diag]] e [[2026-08-22-Laudo]]\n"


def test_credencial_na_lista_de_arquivos_da_passagem_e_coberta(tmp_path, passagem):
    token = "ghp_" + "c1D2" * 9
    pv.criar_manual(passagem, "resumo", projeto="loja", arquivos=[f"https://x:{token}@github.com/a/b"])
    assert token not in pv.pegar(passagem, projeto="loja")["handoff"]


@pytest.mark.parametrize("aspas", ["", '"', "'"])
def test_transcricao_com_o_id_entre_aspas_e_da_mesma_sessao(tmp_path, aspas):
    sessao = "0199f0aa-1111-7000-8000-000000000001"
    nota = tmp_path / "transcript-0199f0aa.md"
    nota.write_text(f"---\ntitle: x\nsession_id: {aspas}{sessao}{aspas}\n---\n")
    assert _destino(tmp_path, sessao) == nota
    assert _destino(tmp_path, sessao[:-1] + "2") != nota


# ── agenda ───────────────────────────────────────────────────────────────────

def _vigia(v, tmp_path, reindex=None):  # noqa: F811
    cfg = types.SimpleNamespace(vault=v.cfg.vault, vault_folders=["Reference"], agenda_tarefas=None, alertas_desktop=False)
    return vigia.Vigia(cfg, types.SimpleNamespace(cfg=cfg, reindex_vault=reindex), config_dir=tmp_path / "conf",
                       submeter=jobs.submit)


@pytest.mark.parametrize("de_fora", [False, True], ids=["job da propria tarefa", "job de outro pedido"])
def test_uma_falha_de_reindex_pedido_duas_vezes_conta_uma(v, tmp_path, de_fora):  # noqa: F811
    solta, comecou = threading.Event(), threading.Event()

    def reindex(force=False):
        comecou.set()
        solta.wait(PRAZO_S)
        raise RuntimeError("disco cheio")

    vg = _vigia(v, tmp_path, reindex)
    try:
        if de_fora:
            jobs.submit("vault_reindex:incremental", reindex, force=False)
            assert comecou.wait(PRAZO_S)
        ids = [vg.rodar("reindex-noturno", agora=datetime(2026, 12, 30, 4, m))["ultimo_resultado"]["job_id"] for m in (1, 2)]
        assert ids[0] == ids[1]
    finally:
        solta.set()
    fim = time.monotonic() + PRAZO_S
    while (jobs._ouvintes or vg.agenda.estado("reindex-noturno")["ultimo_status"] != "erro") and time.monotonic() < fim:
        time.sleep(0.01)
    time.sleep(0.2)
    e = vg.agenda.estado("reindex-noturno")
    assert (e["ultimo_status"], e["falhas_seguidas"]) == ("erro", 1)


def test_noite_de_sonho_com_o_modelo_mudo_conta_falha_na_agenda(v, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sonho_vault, "sonhar_e_registrar", lambda *a, **k: {"pares": 3, "error": "no usable answer"})
    e = _vigia(v, tmp_path).rodar("sonho-noturno", agora=datetime(2026, 12, 30, 4, 10))
    assert (e["ultimo_status"], e["falhas_seguidas"]) == ("erro", 1) and "no usable answer" in e["ultimo_erro"]


def test_link_curto_da_nota_de_pasta_que_e_atalho_fica_como_esta(tmp_path):
    raiz, longe = tmp_path / "v", tmp_path / "longe"
    raiz.mkdir(), longe.mkdir()
    try:
        (raiz / "Ligada").symlink_to(longe, target_is_directory=True)
    except OSError:
        pytest.skip("sem atalho simbolico aqui")
    (longe / "Diag.md").write_text("outra\n")
    vault = _vault(raiz, ("Reference", "Ligada"))
    (raiz / "Reference/2026-08-22-Diag.md").write_text("corpo\n")
    (raiz / "Reference/b.md").write_text("[[Diag]]\n")
    notewriter.rename_note(vault, "Reference/2026-08-22-Diag.md", "Laudo")
    assert (raiz / "Reference/b.md").read_text() == "[[Diag]]\n"


def test_homonima_na_lixeira_do_editor_nao_deixa_o_link_quebrado(tmp_path):
    vault = _vault(tmp_path)
    (tmp_path / ".trash").mkdir()
    (tmp_path / ".trash/Diag.md").write_text("apagada\n")
    (tmp_path / "Reference/2026-08-22-Diag.md").write_text("corpo\n")
    (tmp_path / "Reference/b.md").write_text("[[Diag]]\n")
    notewriter.rename_note(vault, "Reference/2026-08-22-Diag.md", "Laudo")
    assert (tmp_path / "Reference/b.md").read_text() == "[[2026-08-22-Laudo]]\n"
