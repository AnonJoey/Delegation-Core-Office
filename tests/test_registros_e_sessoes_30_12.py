"""Estado que o usuario perdia sem aviso: registros em JSON, transcricoes, historico, export e filas (30/12/2026)."""
import json
import os
import time
import zipfile

import pytest

from delegation_core import restaurar_nota
from delegation_core import (
    config, dag_runner, digestao_vault, fatos_vault, historico_vault, memoria, perguntas, portabilidade, standup, windows,
)
from delegation_core.arquivos_json import ArquivoIlegivel
from delegation_core.governanca.aprovacoes import Aprovacoes
from delegation_core.hooks import session_export as se
from tests.test_ingestao_30_12 import v  # noqa: F401

so_posix = pytest.mark.skipif(os.name == "nt", reason="modo e grupo de processos do POSIX")
TOKEN = "ghp_" + "a1B2" * 9


# ── registros em JSON ────────────────────────────────────────────────────────

def test_perguntas_cortadas_nao_sao_gravadas_por_cima(v):
    for i in range(3):
        perguntas.registrar(v.cfg.vault, f"pergunta {i}")
    a = config.CONFIG_DIR / "open_questions.json"
    a.write_bytes(a.read_bytes()[:-3])
    antes = a.read_bytes()
    with pytest.raises(ArquivoIlegivel, match="nothing was written"):
        perguntas.registrar(v.cfg.vault, "nova")
    assert a.read_bytes() == antes and perguntas.listar("all") == []


def test_propostas_cortadas_nao_sao_gravadas_por_cima(v):
    (v.cfg.vault / "Reference/n.md").write_text("x\n")
    ps = memoria.propostas()
    ps.propor(v, "Reference/n.md", "t")
    ps.caminho.write_bytes(ps.caminho.read_bytes()[:-3])
    antes = ps.caminho.read_bytes()
    with pytest.raises(ArquivoIlegivel):
        ps.propor(v, "Reference/n.md", "nova")
    assert ps.caminho.read_bytes() == antes


def test_aprovacoes_ilegiveis_nao_viram_lista_vazia(tmp_path):
    a = Aprovacoes(tmp_path / "a.json")
    a.consumir_ou_pedir("c", "t", {})
    a.caminho.write_bytes(a.caminho.read_bytes()[:-3])
    antes = a.caminho.read_bytes()
    with pytest.raises(ArquivoIlegivel):
        a.consumir_ou_pedir("c", "t", {"x": 1})
    assert a.caminho.read_bytes() == antes


@pytest.fixture
def w(v, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(windows, "CLIENT_CONFIG", tmp_path / ".claude.json")
    monkeypatch.setattr(windows, "REGISTRY", config.CONFIG_DIR / "mcp_workspaces.json")
    windows.CLIENT_CONFIG.write_text(json.dumps({"mcpServers": {
        "delegation-core": {"url": "x"},
        "gh": {"command": "npx", "args": ["--token", TOKEN], "env": {"GITHUB_TOKEN": TOKEN}}}}))
    windows.CLIENT_CONFIG.chmod(0o600)
    return windows


def test_registro_com_bom_mantem_a_janela_fechada(w):
    w.save_workspace("t")
    w.close_window("gh")
    w.REGISTRY.write_bytes(b"\xef\xbb\xbf" + w.REGISTRY.read_bytes())
    w.list_windows()
    assert w.open_window("gh")["status"] == "opened"


def test_registro_ilegivel_nao_e_regravado(w):
    w.close_window("gh")
    w.REGISTRY.write_bytes(w.REGISTRY.read_bytes()[:-3])
    antes = w.REGISTRY.read_bytes()
    assert "nothing was written" in w.list_windows()["registry_error"]
    for r in (w.open_window("gh"), w.close_window("gh"), w.save_workspace("t"), w.apply_workspace("t")):
        assert "nothing was written" in r["error"]
    assert w.REGISTRY.read_bytes() == antes


@so_posix
def test_config_do_cliente_mantem_o_modo_e_o_atalho(w, tmp_path):
    real = tmp_path / "dotfiles.json"
    w.CLIENT_CONFIG.rename(real)
    w.CLIENT_CONFIG.symlink_to(real)
    w.close_window("gh")
    assert w.CLIENT_CONFIG.is_symlink() and "gh" not in json.loads(real.read_text())["mcpServers"]
    assert real.stat().st_mode & 0o777 == 0o600 and w.REGISTRY.stat().st_mode & 0o777 == 0o600


# ── transcricoes ─────────────────────────────────────────────────────────────

def _m(t):
    return {"type": "user", "message": {"role": "user", "content": t}, "timestamp": "2026-12-30T10:00:00Z"}


def _hook(tmp_path, v, monkeypatch, sid, linhas):
    monkeypatch.setattr(se, "CONFIG_PATH", tmp_path / "c.json")
    monkeypatch.setattr(se, "_trigger_reindex", lambda: False)
    (tmp_path / "c.json").write_text(json.dumps({"vault_path": str(v.cfg.vault), "vault_folders": ["Sessions"]}))
    t = tmp_path / "t.jsonl"
    t.write_bytes(b"\n".join(x if isinstance(x, bytes) else json.dumps(x).encode() for x in linhas) + b"\n")
    se.main(json.dumps({"transcript_path": str(t), "session_id": sid, "cwd": "/x"}), client="codex")
    return {p.name: p.read_text("utf-8") for p in (v.cfg.vault / "Sessions").glob("transcript-*.md")}


def test_duas_sessoes_do_mesmo_minuto_tem_duas_notas(v, tmp_path, monkeypatch):
    a, b = "01a01553-8ef3-7abc-8000-000000000001", "01a01553-f0a1-7def-8000-000000000002"
    _hook(tmp_path, v, monkeypatch, a, [_m("texto da A")])
    _hook(tmp_path, v, monkeypatch, b, [_m("texto da B")])
    notas = _hook(tmp_path, v, monkeypatch, b, [_m("texto da B"), _m("mais B")])
    assert set(notas) == {"transcript-01a01553.md", f"transcript-{b}.md"}
    assert "texto da A" in notas["transcript-01a01553.md"] and "mais B" in notas[f"transcript-{b}.md"]


@pytest.mark.parametrize("ruim", [
    {"type": "user", "message": None}, [1], b'{"type":"user","message":{"role":"user","content":"\xe7"}}'],
    ids=["nulo", "lista", "byte"])
def test_uma_linha_ruim_nao_encolhe_a_transcricao(v, tmp_path, monkeypatch, ruim):
    linhas = [_m(f"fala-{i}.") for i in range(10)]
    _hook(tmp_path, v, monkeypatch, "aaaaaaaa-1", linhas)
    notas = _hook(tmp_path, v, monkeypatch, "aaaaaaaa-1", linhas[:2] + [ruim] + linhas[2:])
    assert all(f"fala-{i}." in notas["transcript-aaaaaaaa.md"] for i in range(10))


# ── historico, export, standup ───────────────────────────────────────────────

def test_restaurar_nota_em_cp1252_mantem_os_acentos(v):
    p = v.cfg.vault / "Reference/n.md"
    p.write_bytes("A função.\n".encode("cp1252"))
    memoria.esquecer(v, "Reference/n.md")
    restaurar_nota.restaurar(v, "Reference/n.md", 1)
    assert "função" in p.read_text("utf-8")


def test_export_nao_leva_token_e_o_import_mantem_o_daqui(w, tmp_path):
    w.close_window("gh")
    r = portabilidade.exportar(tmp_path / "e.zip")
    with zipfile.ZipFile(tmp_path / "e.zip") as z:
        assert not any(TOKEN.encode() in z.read(n) for n in z.namelist())
    assert "mcp_workspaces.json:gh.env.GITHUB_TOKEN" in r["scrubbed_keys"]
    portabilidade.importar(tmp_path / "e.zip", aplicar=True)
    assert json.loads(w.REGISTRY.read_text())["servers"]["gh"]["env"]["GITHUB_TOKEN"] == TOKEN
    assert json.loads(w.REGISTRY.read_text())["servers"]["gh"]["args"] == ["--token", TOKEN]


def test_atalho_quebrado_nao_derruba_standup_nem_export(v, tmp_path, monkeypatch):
    (v.cfg.vault / "Reference/boa.md").write_text("x\n")
    try:
        (v.cfg.vault / "Reference/quebrada.md").symlink_to(tmp_path / "nada.md")
    except OSError:
        pytest.skip("sem permissao para criar atalho")
    assert standup.montar(v.cfg, None)["notes"]["created_count"] + \
        standup.montar(v.cfg, None)["notes"]["modified_count"] >= 1
    monkeypatch.setattr(config, "CONFIG_FILE", config.CONFIG_DIR / "config.json")
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config.CONFIG_FILE.write_text(json.dumps({"vault_path": str(v.cfg.vault)}))
    r = portabilidade.exportar(tmp_path / "e.zip", com_vault=True)
    assert r["vault_notes"] >= 1 and r["vault_unreadable"][0].startswith("Reference/quebrada.md")


# ── filas ────────────────────────────────────────────────────────────────────

def test_digestao_que_nao_grava_e_falha_e_guarda_o_trabalho(v, monkeypatch):
    from delegation_core import notes
    pasta = v.cfg.vault / "Sessions"
    pasta.mkdir(exist_ok=True)
    (pasta / "transcript-abc.md").write_text(
        "---\ntype: session-transcript\ndate: 2026-12-30\n---\n\n" + "### You\n\nfala longa aqui.\n\n" * 400)

    def cheio(*a, **k):
        raise OSError(28, "cheio")

    criar = notes.criar_nota
    monkeypatch.setattr(notes, "criar_nota", cheio)
    r = digestao_vault.digerir(v, 5, lambda s, p: "- DONE: x")
    assert [f["transcricao"] for f in r["falhas"]] == ["transcript-abc.md"] and not r["feitos"]
    monkeypatch.setattr(notes, "criar_nota", criar)
    r = digestao_vault.digerir(v, 5, lambda s, p: "- DONE: x")
    assert r["feitos"][0]["pedacos_de_execucao_anterior"] >= 1


def test_nota_que_falha_sempre_nao_segura_a_fila_de_fatos(v):
    v.cfg.fatos_pastas = ["Reference"]
    for i in range(5):
        p = v.cfg.vault / f"Reference/2026-12-0{i + 1}-n{i}.md"
        p.write_text(f"# n{i}\n\n" + f"O servidor {i} fica em Recife e tem 32 GB de memoria.\n" * 10)
        os.utime(p, (time.time() - 1000 + i, time.time() - 1000 + i))

    def perguntar(sistema, texto):
        if "servidor 3" in texto or "servidor 4" in texto:
            raise RuntimeError("falha sempre")
        return '{"facts": []}'

    lidas = sum(fatos_vault.extrair_pendentes(v, maximo=2, perguntar=perguntar)["extracted_notes"] for _ in range(4))
    assert lidas == 3


# ── dag ──────────────────────────────────────────────────────────────────────

def _rodar(tmp_path, yaml):
    r = dag_runner.DAGRunner(tmp_path / "d.db")
    return r.get_run_status(r.execute_workflow(r.parse_yaml(yaml)))


def test_id_repetido_e_recusado(tmp_path):
    with pytest.raises(dag_runner.DAGExecutionError, match="mais de uma vez"):
        _rodar(tmp_path, "steps:\n  - {id: s, command: 'false'}\n  - {id: s, command: 'true'}\n")


@so_posix
def test_prazo_encerra_o_comando_e_os_filhos(tmp_path):
    f = tmp_path / "f"
    r = _rodar(tmp_path, f"steps:\n  - {{id: s, timeout: 1, command: '(sleep 2; echo x >> {f}) | cat'}}\n")
    assert r["steps"][0]["exit_code"] == 124
    time.sleep(2)
    assert not f.exists()


def test_saida_do_passo_e_coberta(tmp_path):
    r = _rodar(tmp_path, f"steps:\n  - {{id: s, command: 'echo {TOKEN}'}}\n")
    assert r["run"]["status"] == "success" and TOKEN not in r["steps"][0]["output"]


def test_cli_diz_que_o_registro_nao_se_le(v, monkeypatch, capsys):
    from delegation_core import cli
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (config.CONFIG_DIR / "proposals.json").write_text("[{")
    monkeypatch.setattr("sys.argv", ["delegation-core", "proposals", "reject", "prop_1"])
    assert cli.main() == 1 and "nothing was written" in capsys.readouterr().err


def test_um_byte_ruim_nao_estraga_a_nota_utf8_restaurada(v):
    p = v.cfg.vault / "Reference/n.md"
    p.write_bytes("A função é ótima. ".encode() + b"\xff\n")
    memoria.esquecer(v, "Reference/n.md")
    restaurar_nota.restaurar(v, "Reference/n.md", 1)
    assert "A função é ótima." in p.read_text("utf-8")


def test_import_do_rea_com_registro_ilegivel_nao_cria_nota(v, monkeypatch):
    from delegation_core import rea_ponte
    monkeypatch.setattr(rea_ponte, "ler_pacote", lambda c: {"records": [], "unknowns": []})
    monkeypatch.setattr(rea_ponte, "nota_do_pacote", lambda p, t: ("Pac", "corpo\n"))
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (config.CONFIG_DIR / "open_questions.json").write_text("[{")
    with pytest.raises(ArquivoIlegivel):
        rea_ponte.importar(v, "x")
    assert not list((v.cfg.vault / "Reference").glob("*Pac*"))


def test_gravacoes_simultaneas_do_registro_nao_se_atropelam(w):
    from concurrent.futures import ThreadPoolExecutor
    w.REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda i: w._atomic_write(w.REGISTRY, json.dumps({"i": i})), range(200)))
    assert json.loads(w.REGISTRY.read_text()) and not list(w.REGISTRY.parent.glob("*.tmp"))
