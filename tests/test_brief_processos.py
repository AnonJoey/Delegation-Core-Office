"""Processos abertos no brief do SessionStart.

A queixa (reuniao de 05/12/2026): o Delegation Core "esquece um processo, esquece que a gente estava fazendo tal
coisa". O mecanismo medido: o hook do SessionStart, que o Claude Code roda tambem depois de resumir o contexto,
so listava notas mexidas no vault, e o guia curto nao mandava ler os processos no inicio. Os processos abertos
so voltavam se alguem pedisse process_list.
"""
from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "hooks" / "session_start_brief.py"


@pytest.fixture
def hook():
    spec = importlib.util.spec_from_file_location("session_start_brief_processos", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _proc(pid, nome, status="active", updated="2026-12-05T10:00:00", passos=((), ())):
    feitos, abertos = passos
    steps = [{"index": i, "description": d, "done": True, "completed_at": updated} for i, d in enumerate(feitos)]
    steps += [{"index": len(steps) + i, "description": d, "done": False, "completed_at": None}
              for i, d in enumerate(abertos)]
    return {"id": pid, "name": nome, "description": "", "status": status, "created": updated,
            "updated": updated, "steps": steps, "notes": []}


def _rodar(hook, tmp_path, capsys, monkeypatch, processos=None, claude_json=None, notas_novas=False,
           processos_brutos=None):
    vault = tmp_path / "vault"
    (vault / "Reference").mkdir(parents=True)
    if notas_novas:
        (vault / "Reference" / "nova.md").write_text("x", encoding="utf-8")
    estado = tmp_path / "brief.json"
    estado.write_text(json.dumps({"last_check": time.time() - 3600}), encoding="utf-8")
    cfg = tmp_path / "config.json"
    # Sem limite de dias: estes testes conferem a lista, e as datas fixas de dezembro passariam do padrao (30 dias)
    # conforme o relogio anda.
    cfg.write_text(json.dumps({"vault_path": str(vault), "vault_folders": ["Reference"],
                               "brief_processos_max_dias": 0}), encoding="utf-8")
    reg = tmp_path / "processes.json"
    if processos_brutos is not None:
        reg.write_text(processos_brutos, encoding="utf-8")
    elif processos is not None:
        reg.write_text(json.dumps(processos), encoding="utf-8")
    cj = tmp_path / "claude.json"
    if claude_json is not None:
        cj.write_text(json.dumps(claude_json), encoding="utf-8")
    monkeypatch.setattr(hook, "STATE_PATH", estado)
    monkeypatch.setattr(hook, "CONFIG_PATH", cfg)
    monkeypatch.setattr(hook, "ATENCAO_PATH", tmp_path / "sem-atencao.json")
    monkeypatch.setattr(hook, "PROCESSOS_PATH", reg)
    monkeypatch.setattr(hook, "CLAUDE_JSON_PATH", cj)
    monkeypatch.setattr(hook, "_trigger_reindex", lambda: False)
    monkeypatch.setattr(hook, "_trigger_maintenance", lambda: False)
    hook.main()
    return capsys.readouterr().out


def test_lista_o_processo_ativo_com_o_proximo_passo(hook, tmp_path, capsys, monkeypatch):
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[
        _proc("proc_aaaaaa", "Backlog da GSS no ClickUp", passos=(("criar",), ("tirar os 10 itens", "conferir"))),
    ])
    assert "## Open processes" in out
    assert "`proc_aaaaaa` Backlog da GSS no ClickUp (1/3 steps, updated 2026-12-05); next: tirar os 10 itens" in out


def test_aparece_sem_nenhuma_nota_nova(hook, tmp_path, capsys, monkeypatch):
    """O caso do resumo de contexto: vault parado e processo aberto. Antes o hook retornava calado."""
    out = _rodar(hook, tmp_path, capsys, monkeypatch, notas_novas=False,
                 processos=[_proc("proc_bbbbbb", "Investigar o esquecimento")])
    assert "proc_bbbbbb" in out
    assert "Vault activity" not in out


def test_feito_cancelado_e_pausado_nao_entram_na_lista(hook, tmp_path, capsys, monkeypatch):
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[
        _proc("proc_ativo1", "ativo"),
        _proc("proc_feito1", "feito", status="done"),
        _proc("proc_cance1", "cancelado", status="cancelled"),
        _proc("proc_pausa1", "pausado", status="paused"),
        _proc("proc_pausa2", "pausado 2", status="paused"),
    ])
    assert "proc_ativo1" in out
    for pid in ("proc_feito1", "proc_cance1", "proc_pausa1", "proc_pausa2"):
        assert pid not in out
    assert '- 2 paused: `process_list(status="paused")`' in out


def test_sem_processo_ativo_nao_ha_secao(hook, tmp_path, capsys, monkeypatch):
    out = _rodar(hook, tmp_path, capsys, monkeypatch,
                 processos=[_proc("proc_feito1", "feito", status="done")])
    assert "Open processes" not in out


def test_mais_recente_primeiro_e_corta_no_maximo(hook, tmp_path, capsys, monkeypatch):
    n = hook.PROCESSOS_MAX + 3
    procs = [_proc(f"proc_{i:06d}", f"p{i}", updated=f"2026-12-{i + 1:02d}T09:00:00") for i in range(n)]
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=procs)
    listados = [l for l in out.splitlines() if l.startswith("- `proc_")]
    assert len(listados) == hook.PROCESSOS_MAX
    assert listados[0].startswith(f"- `proc_{n - 1:06d}`")
    assert "proc_000000" not in out
    assert f"- ...and 3 more: `process_list(status=\"active\")`" in out


def test_daemon_em_outra_maquina_nao_lista_o_arquivo_local(hook, tmp_path, capsys, monkeypatch):
    """Depois da troca para o servidor, o processes.json local para de mudar: lista-lo mostraria lixo como aberto."""
    out = _rodar(hook, tmp_path, capsys, monkeypatch,
                 processos=[_proc("proc_velho1", "velho")],
                 claude_json={"mcpServers": {"delegation-core": {"type": "http",
                                                                 "url": "http://192.168.68.111:8787/mcp"}}})
    assert "proc_velho1" not in out
    assert "192.168.68.111" in out
    assert 'process_list(status="active")' in out


@pytest.mark.parametrize("url", ["http://127.0.0.1:8787/mcp", "http://localhost:8787/mcp", ""])
def test_daemon_local_lista_o_arquivo(hook, tmp_path, capsys, monkeypatch, url):
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[_proc("proc_local1", "local")],
                 claude_json={"mcpServers": {"delegation-core": {"type": "http", "url": url}}})
    assert "proc_local1" in out


@pytest.mark.parametrize("bruto", ["{nao e json", "{}", "[1, 2, null]"])
def test_registro_estragado_nao_derruba_o_hook(hook, tmp_path, capsys, monkeypatch, bruto):
    out = _rodar(hook, tmp_path, capsys, monkeypatch, notas_novas=True, processos_brutos=bruto)
    assert "Open processes" not in out
    assert "Vault activity" in out


def test_nome_com_quebra_de_linha_fica_numa_linha_e_curto(hook, tmp_path, capsys, monkeypatch):
    nome = "linha um\nlinha dois " + "x" * 300
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[_proc("proc_nome01", nome)])
    linha = next(l for l in out.splitlines() if "proc_nome01" in l)
    assert "linha um linha dois" in linha
    assert len(linha) < 200


def test_a_secao_nao_tem_travessao(hook, tmp_path, capsys, monkeypatch):
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[
        _proc("proc_aaaaaa", "a", passos=(("x",), ("y",))), _proc("proc_pausa1", "p", status="paused")])
    secao = out.split("## Open processes", 1)[1]
    assert chr(0x2014) not in secao and chr(0x2013) not in secao


# ── daemon em outra maquina: a lista vem dele (12/12/2026) ────────────────────

_REMOTO = {"mcpServers": {"delegation-core": {"type": "http", "url": "http://127.0.0.1:{porta}/mcp",
                                              "headers": {"Authorization": "Bearer segredo-de-teste"}}}}


@pytest.fixture
def daemon_falso():
    """Um /api/processes de verdade, em 127.0.0.1, que so responde com o token certo."""
    import http.server
    import threading

    pedidos = []
    processos = {"active": [_proc("proc_remoto1", "do servidor", passos=(("a",), ("b",)))],
                 "paused": [_proc("proc_pausa1", "parado", status="paused")]}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            pedidos.append((self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != "Bearer segredo-de-teste":
                self.send_response(401); self.end_headers(); return
            status = self.path.split("status=")[-1]
            corpo = json.dumps({"count": 1, "processes": processos.get(status, [])}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], pedidos
    srv.shutdown()


def _cj(porta, token="Bearer segredo-de-teste"):
    cj = json.loads(json.dumps(_REMOTO).replace("{porta}", str(porta)))
    cj["mcpServers"]["delegation-core"]["headers"]["Authorization"] = token
    return cj


def test_daemon_remoto_lista_os_processos_dele(hook, tmp_path, capsys, monkeypatch, daemon_falso):
    porta, pedidos = daemon_falso
    monkeypatch.setenv("DELEGATION_CORE_BRIEF_REMOTO", "1")
    monkeypatch.setattr(hook, "_daemon_remoto", lambda: "100.0.0.9")   # 127.0.0.1 conta como local
    out = _rodar(hook, tmp_path, capsys, monkeypatch, processos=[_proc("proc_velho1", "velho")],
                 claude_json=_cj(porta))
    assert "proc_remoto1" in out and "next: b" in out and "1 paused" in out
    assert "proc_velho1" not in out and "process registry is not on this machine" not in out
    assert [p for p, _ in pedidos] == ["/api/processes?status=active", "/api/processes?status=paused"]


def test_registro_desligado_no_daemon_tira_a_secao(hook, tmp_path, capsys, monkeypatch, daemon_falso):
    """A chave esta no config do daemon, e nao no desta maquina: a secao mandava usar process_update,
    que la nao existe."""
    porta, _ = daemon_falso
    monkeypatch.setenv("DELEGATION_CORE_BRIEF_REMOTO", "1")
    monkeypatch.setattr(hook, "_daemon_remoto", lambda: "100.0.0.9")
    real = json.dumps
    monkeypatch.setattr(json, "dumps", lambda o, *a, **k: real(
        {**o, "registry_enabled": False} if isinstance(o, dict) and "processes" in o else o, *a, **k))
    out = _rodar(hook, tmp_path, capsys, monkeypatch, claude_json=_cj(porta))
    assert "Open processes" not in out and "process_update" not in out


def test_token_recusado_volta_ao_aviso(hook, tmp_path, capsys, monkeypatch, daemon_falso):
    porta, _ = daemon_falso
    monkeypatch.setenv("DELEGATION_CORE_BRIEF_REMOTO", "1")
    monkeypatch.setattr(hook, "_daemon_remoto", lambda: "100.0.0.9")
    out = _rodar(hook, tmp_path, capsys, monkeypatch, claude_json=_cj(porta, token="Bearer errado"))
    assert "process registry is not on this machine" in out and "proc_remoto1" not in out


def test_desligado_pela_variavel_nao_pede_nada(hook, tmp_path, capsys, monkeypatch, daemon_falso):
    porta, pedidos = daemon_falso
    monkeypatch.setenv("DELEGATION_CORE_BRIEF_REMOTO", "0")
    monkeypatch.setattr(hook, "_daemon_remoto", lambda: "100.0.0.9")
    out = _rodar(hook, tmp_path, capsys, monkeypatch, claude_json=_cj(porta))
    assert pedidos == [] and "process registry is not on this machine" in out


def test_redirecionamento_nao_leva_o_token_a_outro_host(hook, tmp_path, capsys, monkeypatch):
    """O urllib repassa o Authorization ao host do redirecionamento (medido em 12/12/2026): o brief
    recusa o 3xx, o outro host nao recebe pedido nenhum e a secao volta ao aviso."""
    import http.server
    import threading

    recebidos = []

    class Outro(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            recebidos.append(self.headers.get("Authorization"))
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"processes": [_proc("proc_outro1", "do outro host")]}).encode())

        def log_message(self, *a):
            pass

    outro = http.server.HTTPServer(("127.0.0.1", 0), Outro)

    class Redireciona(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{outro.server_address[1]}{self.path}")
            self.end_headers()

        def log_message(self, *a):
            pass

    primeiro = http.server.HTTPServer(("127.0.0.1", 0), Redireciona)
    for s in (outro, primeiro):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("DELEGATION_CORE_BRIEF_REMOTO", "1")
        monkeypatch.setattr(hook, "_daemon_remoto", lambda: "100.0.0.9")
        out = _rodar(hook, tmp_path, capsys, monkeypatch, claude_json=_cj(primeiro.server_address[1]))
    finally:
        primeiro.shutdown(); outro.shutdown()
    assert recebidos == []
    assert "process registry is not on this machine" in out and "proc_outro1" not in out


def test_a_suite_roda_com_o_pedido_desligado():
    import os
    assert os.environ.get("DELEGATION_CORE_BRIEF_REMOTO") == "0"


# ── processos_enabled e brief_processos_max_dias (23/12/2026) ───────────────
# Instalacao medida em 23/12/2026: 12 de 18 processos parados ha mais de 50 dias abriam toda sessao
# como se fossem o estado atual; e a instalacao que desliga o registro nao deve ver a secao.

from datetime import datetime  # noqa: E402

AGORA = datetime(2026, 12, 23, 12, 0, 0)


def _abertos(hook, tmp_path, monkeypatch, processos, config):
    reg = tmp_path / "processes.json"
    reg.write_text(json.dumps(processos), encoding="utf-8")
    monkeypatch.setattr(hook, "PROCESSOS_PATH", reg)
    monkeypatch.setattr(hook, "_daemon_remoto", lambda: "")
    return "\n".join(hook._processos_abertos(config, agora=AGORA))


def test_registro_desligado_tira_a_secao(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_cccccc", "Qualquer")], {"processos_enabled": False})
    assert out == ""


def test_registro_desligado_tira_a_secao_no_main(hook, tmp_path, capsys, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "Reference").mkdir(parents=True)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"vault_path": str(vault), "vault_folders": ["Reference"],
                               "processos_enabled": False}), encoding="utf-8")
    reg = tmp_path / "processes.json"
    reg.write_text(json.dumps([_proc("proc_dddddd", "Nao deve aparecer")]), encoding="utf-8")
    estado = tmp_path / "brief.json"
    estado.write_text(json.dumps({"last_check": time.time() - 3600}), encoding="utf-8")
    monkeypatch.setattr(hook, "STATE_PATH", estado)
    monkeypatch.setattr(hook, "CONFIG_PATH", cfg)
    monkeypatch.setattr(hook, "ATENCAO_PATH", tmp_path / "sem-atencao.json")
    monkeypatch.setattr(hook, "PROCESSOS_PATH", reg)
    monkeypatch.setattr(hook, "CLAUDE_JSON_PATH", tmp_path / "claude.json")
    monkeypatch.setattr(hook, "_trigger_reindex", lambda: False)
    monkeypatch.setattr(hook, "_trigger_maintenance", lambda: False)
    hook.main()
    out = capsys.readouterr().out
    assert "proc_dddddd" not in out and "Open processes" not in out


def test_sem_limite_mostra_o_parado(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_eeeeee", "Velho", updated="2026-10-01T09:00:00")],
                   {"brief_processos_max_dias": 0})
    assert "proc_eeeeee" in out and "not updated in more than" not in out


def test_sem_a_chave_vale_o_padrao_de_30_dias(hook, tmp_path, monkeypatch):
    """28/12/2026: config sem a chave deixava todo processo velho no brief (8 processos, passos de agosto)."""
    out = _abertos(hook, tmp_path, monkeypatch, [
        _proc("proc_nnnnnn", "Recente", updated="2026-12-20T09:00:00"),
        _proc("proc_oooooo", "Velho", updated="2026-08-31T09:00:00"),
    ], {})
    assert "proc_nnnnnn" in out and "proc_oooooo" not in out
    assert "- 1 active but not updated in more than 30 days" in out


def test_padrao_do_hook_igual_ao_do_config(hook):
    import dataclasses

    from delegation_core.config import Config
    campo = next(c for c in dataclasses.fields(Config) if c.name == "brief_processos_max_dias")
    assert hook.BRIEF_PROCESSOS_MAX_DIAS_PADRAO == campo.default == 30.0


def test_limite_troca_o_parado_por_contagem(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [
        _proc("proc_ffffff", "Recente", updated="2026-12-20T09:00:00"),
        _proc("proc_gggggg", "Velho", updated="2026-10-01T09:00:00"),
        _proc("proc_hhhhhh", "Velho tambem", updated="2026-11-01T09:00:00"),
    ], {"brief_processos_max_dias": 30})
    assert "proc_ffffff" in out
    assert "proc_gggggg" not in out and "proc_hhhhhh" not in out
    assert "- 2 active but not updated in more than 30 days" in out


def test_limite_na_fronteira_fica(hook, tmp_path, monkeypatch):
    """Exatamente 30 dias nao passa do limite."""
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_iiiiii", "No limite", updated="2026-11-23T12:00:00")],
                   {"brief_processos_max_dias": 30})
    assert "proc_iiiiii" in out


def test_data_ilegivel_fica_na_lista(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_jjjjjj", "Sem data", updated="ontem")],
                   {"brief_processos_max_dias": 30})
    assert "proc_jjjjjj" in out


def test_limite_invalido_vale_sem_limite(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_kkkkkk", "Velho", updated="2026-10-01T09:00:00")],
                   {"brief_processos_max_dias": "trinta"})
    assert "proc_kkkkkk" in out



def test_registro_desligado_com_valor_falso_qualquer(hook, tmp_path, monkeypatch):
    """0 e null desligam como no Config e na CLI, nao so o false literal."""
    for valor in (0, None):
        out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_llllll", "X")], {"processos_enabled": valor})
        assert out == ""


def test_todos_parados_sem_frase_de_retomar(hook, tmp_path, monkeypatch):
    out = _abertos(hook, tmp_path, monkeypatch, [_proc("proc_mmmmmm", "Velho", updated="2026-10-01T09:00:00")],
                   {"brief_processos_max_dias": 30})
    assert "- 1 active but not updated in more than 30 days" in out
    assert "Resume from" not in out and "proc_mmmmmm" not in out


def test_limite_nan_ou_booleano_vale_sem_limite(hook, tmp_path, monkeypatch):
    for valor in (float("nan"), True, float("inf")):
        out = _abertos(hook, tmp_path, monkeypatch,
                       [_proc("proc_nnnnnn", "Velho", updated="2026-10-01T09:00:00")],
                       {"brief_processos_max_dias": valor})
        assert "proc_nnnnnn" in out
