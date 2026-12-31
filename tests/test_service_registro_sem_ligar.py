"""`service.install(iniciar=False)`, qual executavel vai na unidade e como o daemon se reconhece."""
import sys

import pytest

from delegation_core import service


@pytest.fixture
def chamadas(tmp_path, monkeypatch):
    feitas = []
    monkeypatch.setattr(service, "SYSTEMD_UNIT", tmp_path / "u" / "d.service")
    monkeypatch.setattr(service, "LAUNCHD_PLIST", tmp_path / "l" / "d.plist")
    monkeypatch.setattr(service, "_run", lambda cmd, **k: (feitas.append(cmd), (0, ""))[1])
    return feitas


@pytest.mark.parametrize("iniciar", [True, False])
def test_linux(chamadas, monkeypatch, iniciar):
    monkeypatch.setattr(service.platform, "system", lambda: "Linux")
    assert service.install(iniciar=iniciar)["status"] == "installed"
    enable = next(c for c in chamadas if "enable" in c)
    assert ("--now" in enable) is iniciar and enable[-1] == service.SERVICE_NAME


@pytest.mark.skipif(sys.platform == "win32", reason="os.getuid")
@pytest.mark.parametrize("iniciar", [True, False])
def test_mac(chamadas, monkeypatch, iniciar):
    monkeypatch.setattr(service.platform, "system", lambda: "Darwin")
    assert service.install(iniciar=iniciar)["status"] == "installed"
    assert any("load" in c for c in chamadas) is iniciar
    assert service.LAUNCHD_PLIST.exists()


def test_o_executavel_do_ambiente_vence_o_do_path(tmp_path, monkeypatch):
    bin_ = tmp_path / "venv" / "bin"
    bin_.mkdir(parents=True)
    (bin_ / service.SERVICE_NAME).write_text("")
    monkeypatch.setattr(service.sys, "executable", str(bin_ / "python"))
    monkeypatch.setattr(service.shutil, "which", lambda n: "/outra/instalacao/delegation-core")
    assert service._executable() == str(bin_ / service.SERVICE_NAME)
    (bin_ / service.SERVICE_NAME).unlink()
    assert service._executable() == "/outra/instalacao/delegation-core"


def test_console_script_com_shebang_e_reconhecido():
    assert service._e_o_daemon(["/v/bin/python", "/v/bin/delegation-core", "run"])
    assert not service._e_o_daemon(["/v/bin/python", "/v/bin/delegation-core", "status"])
    assert not service._e_o_daemon(["vim", "/v/bin/outro", "run"])
