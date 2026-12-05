"""Achados da auditoria do ramo fix/vault-na-nuvem-e-busca (04/12/2026).

Cada teste aqui falha contra o codigo de antes do conserto que ele cobre.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import zlib
from types import SimpleNamespace

from delegation_core import jobs


# ── reindex: aceitar o sumico nao pode se perder num job ja rodando ───────────

def test_reindex_com_aceite_nao_some_no_incremental_que_ja_roda(monkeypatch):
    from delegation_core import server

    solta = threading.Event()
    chamadas = []

    def reindex_vault(**kw):
        chamadas.append(kw)
        solta.wait(5)
        return 0

    monkeypatch.setattr(server, "_vault", SimpleNamespace(reindex_vault=reindex_vault))
    a = json.loads(server.vault_reindex_bg())["job_id"]
    b = json.loads(server.vault_reindex_bg(accept_mass_removal=True))["job_id"]
    c = json.loads(server.vault_reindex_bg())["job_id"]
    try:
        assert b != a, "o pedido com aceite foi absorvido pelo incremental sem aceite"
        assert c == a, "dois incrementais iguais deixaram de se juntar"
    finally:
        solta.set()
    for jid in (a, b):
        for _ in range(200):
            if jobs.get(jid)["status"] in ("done", "error"):
                break
            threading.Event().wait(0.02)
    assert {"force": False, "aceitar_sumico": True} in chamadas


# ── resgate: bytes como guardados, titulo + data, lixeira, so vault na nuvem ──

def _blob(historico, dados: bytes) -> str:
    sha = hashlib.sha256(dados).hexdigest()
    arq = historico / "objetos" / sha[:2] / sha[2:]
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_bytes(zlib.compress(dados))
    return sha


def _cena(tmp_path):
    vault = tmp_path / "OneDrive - Empresa" / "vault"
    vault.mkdir(parents=True)
    (vault / "viva.md").write_bytes(b"# Viva\n\nainda aqui\n")
    historico = tmp_path / "historico"
    historico.mkdir()
    return vault, historico


def test_resgate_grava_os_bytes_como_estavam(tmp_path):
    """CRLF virava \\r\\r\\n no Windows; nota que nao era UTF-8 nunca era resgatada."""
    from delegation_core.historico.resgate import resgatar

    vault, historico = _cena(tmp_path)
    crlf = b"# Nota windows\r\n\r\nlinha um\r\nlinha dois\r\n"
    latin1 = "# Reuniao de marco\n\nAcao: revisar orcamento\n".replace("c", "\xe7", 1).encode("latin-1")
    _blob(historico, crlf)
    _blob(historico, latin1)
    destino = tmp_path / "fora"
    r = resgatar([historico], destino=destino, vault=vault, gravar=True)
    assert r["gravadas"] == 2 and r["ilegiveis"] == 0
    gravados = sorted(p.read_bytes() for p in destino.rglob("*.md"))
    assert sorted([crlf, latin1]) == gravados


def test_notas_diferentes_com_o_mesmo_titulo_e_datas_diferentes_nao_viram_uma(tmp_path):
    from delegation_core.historico.resgate import resgatar

    vault, historico = _cena(tmp_path)
    for dia in ("2026-11-20", "2026-11-21", "2026-11-22"):
        _blob(historico, f"---\ndate: {dia}\n---\n# Boletim\n\nconteudo de {dia}\n".encode())
    r = resgatar([historico], vault=vault)
    assert r["sem_caminho"] == 3


def test_nota_na_lixeira_nao_e_nota_perdida(tmp_path):
    """vault_forget_note move para .lixeira/<data>/<caminho>; o resgate a dava como sumida."""
    from delegation_core.historico.resgate import resgatar
    from delegation_core.historico import Historico

    vault, _ = _cena(tmp_path)
    historico = tmp_path / "historico-db"
    h = Historico(historico)
    h.registrar("Decisions/velha.md", "# Velha\n\nprimeira\n")
    h.registrar("Decisions/velha.md", "# Velha\n\nsegunda\n")
    h.fechar()
    lixo = vault / ".lixeira" / "2026-12-01" / "Decisions"
    lixo.mkdir(parents=True)
    (lixo / "velha.md").write_text("# Velha\n\nsegunda\n", encoding="utf-8")
    r = resgatar([historico], vault=vault)
    assert r["com_caminho"] == 0, r


def test_resgate_automatico_so_roda_em_vault_na_nuvem(tmp_path, monkeypatch):
    from delegation_core import resgate_automatico

    vault = tmp_path / "local" / "vault"
    vault.mkdir(parents=True)
    historico = tmp_path / "historico"
    _blob(historico, b"# Perdida\n\ntexto\n")
    cfg = SimpleNamespace(vault=str(vault), historico_path=str(historico))
    assert resgate_automatico.rodar(cfg, destino_base=tmp_path / "fora") is None
    assert not (tmp_path / "fora").exists()


# ── digestao: uma por vez, e a horaria nao segura a agenda ────────────────────

def test_segunda_digestao_volta_na_hora_com_outra_em_andamento(tmp_path):
    from delegation_core import digestao_vault

    dentro, solta = threading.Event(), threading.Event()
    vault = SimpleNamespace(cfg=SimpleNamespace(vault=str(tmp_path), digestao_enabled=True))
    resultados = []

    def lenta(*a, **k):
        dentro.set()
        solta.wait(5)
        return {"feitos": [1]}

    orig = digestao_vault._digerir
    digestao_vault._digerir = lenta
    try:
        t = threading.Thread(target=lambda: resultados.append(digestao_vault.digerir(vault)))
        t.start()
        assert dentro.wait(5)
        assert digestao_vault.digerir(vault).get("em_andamento") is True
        solta.set()
        t.join(5)
    finally:
        digestao_vault._digerir = orig
    assert resultados == [{"feitos": [1]}]


def test_digestao_continua_roda_fora_da_agenda():
    from delegation_core import vigia

    t = next(t for t in vigia.TAREFAS_PADRAO if t["nome"] == "digestao-continua")
    assert t["argumentos"].get("em_segundo_plano") is True


# ── kompress: "auto" nao escolhe o MPS ───────────────────────────────────────

def test_kompress_em_auto_nao_vai_para_o_mps():
    import inspect
    from delegation_core.compressao.headroom_py.transforms import kompress_compressor as kc

    fonte = inspect.getsource(kc._load_kompress_pytorch)
    trecho = fonte[fonte.index('if device == "auto"'):fonte.index("model.to(device)")]
    codigo = [linha.split("#")[0] for linha in trecho.splitlines()]
    assert not any('"mps"' in linha for linha in codigo)


# ── historico: banco antigo ilegivel nao e banco danificado ──────────────────

def _banco_com(pasta, linhas):
    from delegation_core.historico import Historico

    h = Historico(pasta)
    for caminho, texto in linhas:
        h.registrar(caminho, texto)
    h.fechar()


def test_banco_antigo_que_nao_deu_para_ler_e_juntado_depois_na_ordem(tmp_path, monkeypatch):
    from delegation_core import historico_vault

    antiga, nova = tmp_path / "antiga", tmp_path / "nova"
    _banco_com(antiga, [("a.md", "v1\n"), ("a.md", "v2\n")])
    real = historico_vault._estado_do_banco
    monkeypatch.setattr(historico_vault, "_estado_do_banco", lambda b: "ilegivel")
    r = historico_vault.trazer_da_pasta_antiga(antiga, nova)
    assert r["banco"].startswith("ilegivel")
    assert historico_vault._precisa_trazer(antiga, nova)
    # entre uma abertura e outra o banco novo nasce e ganha uma versao nova
    _banco_com(nova, [("a.md", "v3\n")])
    monkeypatch.setattr(historico_vault, "_estado_do_banco", real)
    r = historico_vault.trazer_da_pasta_antiga(antiga, nova)
    assert r["banco"] == "juntado: 2 versoes"
    con = sqlite3.connect(nova / "versoes.sqlite3")
    shas = [s for (s,) in con.execute("SELECT sha FROM versoes WHERE caminho='a.md' ORDER BY id")]
    con.close()
    esperado = [hashlib.sha256(t.encode()).hexdigest() for t in ("v1\n", "v2\n", "v3\n")]
    assert shas == esperado
    assert not historico_vault._precisa_trazer(antiga, nova)


def test_banco_que_nao_e_sqlite_continua_danificado(tmp_path):
    from delegation_core import historico_vault

    b = tmp_path / "versoes.sqlite3"
    b.write_bytes(b"isto nao e um banco" * 10)
    assert historico_vault._estado_do_banco(b) == "danificado"
