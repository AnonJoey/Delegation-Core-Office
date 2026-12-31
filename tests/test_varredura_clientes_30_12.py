"""Arquivos de configuracao dos clientes (30/12/2026): o token so para o dono, e nada do usuario perdido."""

import json
import os
import re
import tomllib
from types import SimpleNamespace as N

import pytest

from delegation_core import clientes_extra, clients, windows, wizard

CFG = N(server_url="http://127.0.0.1:8797/mcp", server_token="tok-1")
so_posix = pytest.mark.skipif(os.name == "nt", reason="modo e atalho do POSIX")


@pytest.fixture(autouse=True)
def _casa(tmp_path, monkeypatch):
    monkeypatch.setattr(clients, "ANTIGRAVITY_CONFIG", tmp_path / "gemini/mcp_config.json")
    monkeypatch.setattr(clients, "CODEX_CONFIG", tmp_path / "codex/config.toml")
    monkeypatch.setattr(windows, "CLIENT_CONFIG", tmp_path / ".claude.json")
    monkeypatch.setattr(clientes_extra, "cursor_config", lambda: tmp_path / "cursor/mcp.json")
    monkeypatch.setattr(clientes_extra, "opencode_config", lambda: tmp_path / "opencode/opencode.json")
    (tmp_path / "codex").mkdir()


INSTALAR = {
    "antigravity": (clients.install_antigravity, lambda: clients.ANTIGRAVITY_CONFIG),
    "cursor": (clientes_extra.install_cursor, lambda: clientes_extra.cursor_config()),
    "opencode": (clientes_extra.install_opencode, lambda: clientes_extra.opencode_config()),
}


@so_posix
@pytest.mark.parametrize("cliente", INSTALAR)
def test_o_arquivo_com_o_token_so_o_dono_le(cliente):
    instalar, onde = INSTALAR[cliente]
    assert instalar(CFG)["status"] == "installed"
    assert onde().stat().st_mode & 0o077 == 0
    onde().chmod(0o644)  # como uma versao anterior deixou
    assert instalar(CFG)["status"] == "already-configured"
    assert onde().stat().st_mode & 0o077 == 0


@so_posix
def test_atalho_continua_atalho(tmp_path):
    alvo = tmp_path / "dotfiles.json"
    alvo.write_text('{"outro": 1}')
    clients.ANTIGRAVITY_CONFIG.parent.mkdir()
    clients.ANTIGRAVITY_CONFIG.symlink_to(alvo)
    clients.install_antigravity(CFG)
    assert clients.ANTIGRAVITY_CONFIG.is_symlink() and json.loads(alvo.read_text())["outro"] == 1
    s = tmp_path / "settings.json"
    real = tmp_path / "s-real.json"
    real.write_text('{"model": "x"}')
    s.symlink_to(real)
    clients.register_session_hooks(s)
    assert s.is_symlink() and json.loads(real.read_text())["model"] == "x"


@pytest.mark.parametrize("bruto", [b"[1, 2]", b'{"mcpServers": [1]}', b'{"a": "\xe7"}', b"{"])
def test_arquivo_que_nao_se_entende_fica_como_esta(tmp_path, bruto):
    for instalar, onde in [
        *((i, o()) for i, o in list(INSTALAR.values())[:2]),
        (lambda c: clients.install_claude_desktop(c, tmp_path / "desk/d.json"), tmp_path / "desk/d.json"),
        (lambda c: clients.install_chrome_antigravity(tmp_path / "chrome/c.json"), tmp_path / "chrome/c.json"),
        (clients.install_claude_code, windows.CLIENT_CONFIG),
        (lambda c: clients.install_chrome_claude_code(), windows.CLIENT_CONFIG),
    ]:
        onde.parent.mkdir(exist_ok=True)
        onde.write_bytes(bruto)
        r = instalar(CFG)
        assert r["status"] == "error" and re.search("not touching it|nothing was written", r["detail"]), r
        assert onde.read_bytes() == bruto


def test_chrome_guarda_copia_antes_de_mudar(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"mcpServers": {"x": {}}}')
    clients.install_chrome_antigravity(p)
    assert json.loads(p.with_suffix(".json.dc-backup").read_text()) == {"mcpServers": {"x": {}}}


@pytest.mark.parametrize("valor", [{"matcher": "x"}, "texto"])
def test_ganchos_em_formato_que_nao_e_lista_ficam(tmp_path, valor):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"hooks": {"SessionStart": valor}}))
    for f in (clients.register_session_hooks, clients.register_codex_session_hook,
              clients.unregister_session_hooks, clients.unregister_codex_session_hook):
        assert f(p)["status"] in ("error", "absent")
        assert json.loads(p.read_text())["hooks"] == {"SessionStart": valor}


@pytest.mark.parametrize("antes,status", [
    ('[mcp_servers."delegation-core"]\nurl = "http://velho"\n', "already_present"),
    ('mcp_servers.delegation-core.url = "http://velho"\n', "already_present"),
    ("# [mcp_servers.delegation-core]\nmodel = 'x'\n", "appended"),
    ("mcp_servers = { outro = { command = 'a' } }\n", "error"),
    ("model = \n", "error"),
    ('model = "x"\r\n', "appended"),
])
def test_codex_nunca_sai_com_toml_invalido(antes, status):
    clients.CODEX_CONFIG.write_bytes(antes.encode())
    r = clients.install_codex(CFG)
    assert r["status"] == status and r["block"]
    depois = clients.CODEX_CONFIG.read_bytes().decode()
    if status == "appended":
        assert status in wizard.STATUS_CLIENTE_OK
        assert tomllib.loads(depois)["mcp_servers"]["delegation-core"]["url"] == CFG.server_url
    else:
        assert depois == antes


def test_codex_ja_igual_nao_pede_troca_a_mao():
    clients.install_codex(CFG)
    r = clients.install_codex(CFG)
    assert r["status"] == "already_present" and "note" not in r


def test_claude_code_igual_nao_regrava(tmp_path):
    clients.install_claude_code(CFG)
    antes = windows.CLIENT_CONFIG.stat().st_mtime_ns
    assert clients.install_claude_code(CFG)["status"] == "already-configured"
    assert windows.CLIENT_CONFIG.stat().st_mtime_ns == antes


@pytest.mark.parametrize("bruto", [b"{", b"[1]", b'{"mcpServers": [1]}', b'{"a": "\xe7"}'])
def test_janelas_com_o_arquivo_do_cliente_ilegivel(tmp_path, monkeypatch, bruto):
    monkeypatch.setattr(windows, "REGISTRY", tmp_path / "ws.json")
    windows.CLIENT_CONFIG.write_bytes(bruto)
    for f in (windows.list_windows, lambda: windows.open_window("rea"), lambda: windows.close_window("x"),
              lambda: windows.save_workspace("w"), lambda: windows.apply_workspace("w")):
        assert "nothing was written" in json.dumps(f())
    assert windows.CLIENT_CONFIG.read_bytes() == bruto and not windows.REGISTRY.exists()


@so_posix
def test_a_copia_e_o_claude_json_com_token_so_o_dono_le(tmp_path):
    """O arquivo de uma versao anterior: 0644 com o token, e a copia sai dele."""
    alvo = clients.ANTIGRAVITY_CONFIG
    alvo.parent.mkdir()
    antiga = clients.antigravity_entry(N(server_url="http://127.0.0.1:1/mcp", server_token="tok-1"))
    alvo.write_text(json.dumps({"mcpServers": {"delegation-core": antiga}}))
    alvo.chmod(0o644)
    assert clients.install_antigravity(CFG)["status"] == "updated"
    copia = alvo.with_suffix(".json.dc-backup")
    assert "tok-1" in copia.read_text()
    assert [p.stat().st_mode & 0o077 for p in (alvo, copia)] == [0, 0]
    windows.CLIENT_CONFIG.write_text(json.dumps({"mcpServers": {"delegation-core": clients.claude_code_entry(CFG)}}))
    windows.CLIENT_CONFIG.chmod(0o644)
    assert clients.install_claude_code(CFG)["status"] == "already-configured"
    assert windows.CLIENT_CONFIG.stat().st_mode & 0o077 == 0


def test_meio_emoji_no_arquivo_do_cliente(tmp_path):
    bruto = r'{"a": "\ud83d x"}'
    for instalar, onde in ((clients.install_antigravity, clients.ANTIGRAVITY_CONFIG),
                           (clients.install_claude_code, windows.CLIENT_CONFIG)):
        onde.parent.mkdir(exist_ok=True)
        onde.write_text(bruto)
        assert instalar(CFG)["status"] in ("installed", "updated")
        lido = json.loads(onde.read_text())
        assert lido["a"] == json.loads(bruto)["a"] and lido["mcpServers"]


@so_posix
def test_atalho_que_nao_da_para_seguir_vira_erro(tmp_path):
    clients.ANTIGRAVITY_CONFIG.parent.mkdir()
    s = tmp_path / "settings.json"
    for p in (clients.ANTIGRAVITY_CONFIG, windows.CLIENT_CONFIG, s):
        p.symlink_to(tmp_path / "nao-existe" / p.name)
    for r in (clients.install_antigravity(CFG), clients.install_claude_code(CFG), clients.register_session_hooks(s),
              clients.register_codex_session_hook(s)):
        assert r["status"] == "error" and "cannot be written" in r["detail"]


def test_o_bloco_do_codex_sai_com_o_cabecalho(tmp_path, monkeypatch, capsys):
    """Colado sem `[mcp_servers.delegation-core]`, o bloco caia dentro da tabela anterior."""
    from delegation_core import cli
    clients.CODEX_CONFIG.write_text('mcp_servers = {o = {command = "x"}}\n')
    antes = clients.CODEX_CONFIG.read_text()
    monkeypatch.setattr("delegation_core.config.Config.load", classmethod(lambda cls, *a, **k: N(
        server_url=CFG.server_url, server_token="tok-1", ensure_server_token=lambda: "tok-1")))
    cli.cmd_clients(N(show=False, claude_code=False, claude_desktop=False, codex=True, antigravity=False))
    saida = capsys.readouterr().out
    assert "[mcp_servers.delegation-core]" in saida and clients.CODEX_CONFIG.read_text() == antes
