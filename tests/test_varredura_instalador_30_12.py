"""Instalador (30/12/2026): pacote certo, copia inteira, e a desinstalacao diz o que fez."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from delegation_core import cli, clients, config, installer, service


@pytest.fixture
def casa(tmp_path, monkeypatch):
    cfg = tmp_path / ".delegation_core"
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda c: tmp_path))
    monkeypatch.setattr(installer, "CONFIG_DIR", cfg)
    monkeypatch.setattr(config, "CONFIG_DIR", cfg)
    return tmp_path


def test_o_pacote_local_e_o_ultimo_construido(tmp_path):
    pasta = tmp_path / "dashboard/src-tauri/target/release/bundle/deb"
    pasta.mkdir(parents=True)
    for i, nome in enumerate(("p_0.9.0.deb", "p_0.17.0.deb", "p_0.18.1.deb")):
        (pasta / nome).write_text("x")
        os.utime(pasta / nome, (1000 + i, 1000 + i))
    assert installer._dashboard_artifact(tmp_path, "deb", ".deb").name == "p_0.18.1.deb"
    assert installer._dashboard_artifact(tmp_path, "rpm", ".rpm") is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ETXTBSY do Linux")
def test_appimage_troca_com_o_painel_aberto(casa):
    velho = installer.CONFIG_DIR / "app" / "delegation-core-dashboard.AppImage"
    velho.parent.mkdir()
    shutil.copy(shutil.which("sleep"), velho)
    p = subprocess.Popen([str(velho), "30"])
    try:
        time.sleep(0.2)
        novo = casa / "novo.AppImage"
        novo.write_text("novo")
        installer._install_appimage(casa, novo)
        assert velho.read_text() == "novo" and os.access(velho, os.X_OK)
        assert [x.name for x in velho.parent.iterdir()] == [velho.name]
    finally:
        p.kill()
        p.wait()


@pytest.mark.parametrize("instalar,onde", [(installer.install_skills, ".claude"), (installer.install_codex_skills, ".agents")])
def test_skill_copiada_pela_metade_nao_fica(casa, monkeypatch, instalar, onde):
    origem = casa / "repo" / "skills" / "delegation-core"
    origem.mkdir(parents=True)
    for n in ("SKILL.md", "a.md", "b.md"):
        (origem / n).write_text(n)
    real, copias = shutil.copy2, []

    def copia(a, b, **k):
        copias.append(a)
        if len(copias) == 2:
            raise OSError(28, "No space left on device")
        return real(a, b, **k)

    monkeypatch.setattr(shutil, "copy2", copia)
    monkeypatch.setattr(shutil.copytree, "__defaults__",
                        tuple(copia if d is real else d for d in shutil.copytree.__defaults__))
    r = instalar(casa / "repo")
    assert r["errors"] and list((casa / onde / "skills").iterdir()) == []
    assert instalar(casa / "repo")["installed"] == ["delegation-core"]
    assert len(list((casa / onde / "skills" / "delegation-core").iterdir())) == 3


@pytest.mark.parametrize("bruto", [b"[1]", b'{"mcpServers": 3}', b"\xe7{", b"{"])
def test_config_torta_do_claude_desktop_nao_derruba_o_pos_instalacao(casa, monkeypatch, bruto):
    alvo = casa / "desk.json"
    alvo.write_bytes(bruto)
    monkeypatch.setattr(clients, "claude_desktop_config_path", lambda: alvo)
    monkeypatch.setattr(clients, "install_claude_code", lambda c: {"status": "updated"})
    assert installer.repair_client_configs()["claude_desktop"]["status"] == "not_configured"


def _desinstalar(monkeypatch, **k):
    for nome in ("stop", "uninstall", "uninstall_llama_autostart"):
        monkeypatch.setattr(service, nome, lambda: {"status": "stopped"})
    monkeypatch.setattr(service, "wait_until_down", lambda **_: True)
    for nome in ("unregister_session_hooks", "unregister_codex_session_hook"):
        monkeypatch.setattr(clients, nome, lambda: {"status": "absent"})
    return cli.cmd_uninstall(N(dry_run=False, yes=True))


def test_desinstalar_recusado_nao_diz_uninstalled(casa, monkeypatch, capsys):
    (installer.CONFIG_DIR / "config.json").write_text("{")
    assert _desinstalar(monkeypatch) == 1
    saida = capsys.readouterr().out
    assert "Uninstalled" not in saida and "refused_config_unreadable" in saida


def test_desinstalar_diz_o_que_ficou_e_tira_o_atalho(casa, monkeypatch, capsys):
    (installer.CONFIG_DIR / "config.json").write_text("{}")
    (installer.CONFIG_DIR / "fatos.sqlite3").write_text("x")
    apps = casa / ".local/share/applications"
    apps.mkdir(parents=True)
    atalho = apps / "delegation-core-dashboard.desktop"
    atalho.write_text(f"Exec={installer.CONFIG_DIR / 'app' / 'x.AppImage'}\n")
    assert _desinstalar(monkeypatch) == 0
    saida = " ".join(capsys.readouterr().out.split())
    assert "fatos.sqlite3" in saida and "keep their delegation-core entry" in saida
    assert not atalho.exists()
