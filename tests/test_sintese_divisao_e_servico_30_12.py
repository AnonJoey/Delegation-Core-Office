"""Achados de 30/12/2026 no test-drive, na divisao por titulos, na limpeza da sintese e na unidade do servico."""

from __future__ import annotations

import plistlib
import shlex
from types import SimpleNamespace

import pytest

from delegation_core import service, splitter, synthesizer, test_drive, wizard

FM = '---\ntitle: "x"\n---\n\n'


@pytest.fixture
def sem_daemon(monkeypatch, tmp_path):
    monkeypatch.setattr("delegation_core.config.CONFIG_DIR", tmp_path / "real" / ".delegation_core")
    monkeypatch.setattr(test_drive.subprocess, "call", lambda *a, **k: 0)


def _args(pasta, keep=False):
    return SimpleNamespace(dir=str(pasta), source="", port=1, prepare_only=False, keep=keep)


def test_test_drive_nao_apaga_a_pasta_que_ja_existia(sem_daemon, tmp_path, capsys):
    pasta = tmp_path / "meus documentos"
    pasta.mkdir()
    (pasta / "tese.docx").write_text("x")
    assert test_drive.cmd_test_drive(_args(pasta)) == 0
    assert (pasta / "tese.docx").read_text() == "x"
    assert "kept" in capsys.readouterr().out


def test_test_drive_ainda_remove_a_que_ele_criou(sem_daemon, tmp_path):
    assert test_drive.cmd_test_drive(_args(tmp_path / "nova")) == 0
    assert not (tmp_path / "nova").exists()


def test_comentario_de_script_nao_vira_secao():
    md = "# Guia\n\ntexto\n\n```bash\n# instala\npip install x\n# roda\n```\n\n~~~\n## nada\n```\n~~~\n\n## Fim\nfim\n"
    secoes = splitter._split_by_headings(md)
    assert [t for t, _ in secoes] == ["Guia", "Fim"]
    assert "# roda\n```" in secoes[0][1]
    # a cerca que nao fecha nao engole os titulos seguintes
    assert [t for t, _ in splitter._split_by_headings("# A\n```\nx\n## B\ny\n")] == ["A", "B"]


@pytest.mark.parametrize("corpo", [
    "## Resumo\nabc\n\nThis is a second paragraph.\n\n## Acoes\n- pagar 10",
    "## Resumo\nabc\nFile: config.py muda\n\n## Acoes\n- pagar 10",
    "## Resumo\nabc\n\nRules:\n- uma\n\n## Acoes\n- pagar 10",
    "## Resumo\nabc\n\n## Metadados\nx: 1\n\n## Acoes\n- pagar 10",
    "## Resumo\nabc\n[Page 2] diz\n\n## Acoes\n- pagar 10",
])
def test_paragrafo_da_nota_nao_corta_o_resto(corpo):
    assert synthesizer.sanitize_note(FM + corpo).endswith("## Acoes\n- pagar 10")


@pytest.mark.parametrize("sobra", [
    "\n\nThis is the note you asked for.\n\nLet me know.", "\n\nRULES:\n- Preserve ALL numbers",
    "\n\nFile: a.pdf\nFormat: pdf\nIngestion date: 2026-01-01\n\nSource text:\nabc", "\n[Page 1] abc\ndef",
])
def test_sobra_do_modelo_no_fim_ainda_sai(sobra):
    nota = FM + "## Resumo\nabc"
    assert synthesizer.sanitize_note(nota + sobra) == nota


def test_titulo_que_so_tem_subsecoes_fica():
    nota = FM + "## Decisoes\n\n### Financeiro\n- pagar 10\n\n## Pessoas\n\n### Papeis\n(a definir)"
    limpa = synthesizer.sanitize_note(nota)
    assert "## Decisoes\n\n### Financeiro\n- pagar 10" in limpa
    assert "Pessoas" not in limpa and "Papeis" not in limpa


CODIGO = "## Uso\n```bash\n# instala\npip install x\n```"


@pytest.mark.parametrize("bruta", [
    FM + CODIGO, f"```markdown\n{FM}{CODIGO}\n```", f"```\n{FM}{CODIGO}\n```\n\nThis is the note.",
    f"Claro, segue:\n\n```md\n{FM}{CODIGO}\n```".replace("Claro, segue:\n\n", ""),
    f"```yaml\n{FM.strip()}\n```\n\n{CODIGO}",
])
def test_sai_a_cerca_da_nota_e_fica_o_codigo(bruta):
    assert synthesizer.sanitize_note(bruta) == FM + CODIGO


def test_unidade_e_plist_com_caminho_que_o_formato_interpreta(monkeypatch):
    caminho = "/home/a b/50% R&D/$x/delegation-core"
    monkeypatch.setattr(service, "_executable", lambda: caminho)
    linha = next(l for l in service.systemd_unit_text().splitlines() if l.startswith("ExecStart="))
    assert linha == 'ExecStart="/home/a b/50%% R&D/$$x/delegation-core" run'
    assert len(shlex.split(linha.split("=", 1)[1])) == 2
    assert plistlib.loads(service.launchd_plist_text().encode())["ProgramArguments"] == [caminho, "run"]
    monkeypatch.setattr(service, "_executable", lambda: "/opt/x/delegation-core")
    assert "ExecStart=/opt/x/delegation-core run" in service.systemd_unit_text()


def test_assistente_aceita_caminho_entre_aspas_e_mostra_as_opcoes(monkeypatch, tmp_path, capsys):
    respostas = iter([f'"{tmp_path / "Meu Vault"}"', "y"])
    monkeypatch.setattr(wizard.console, "input", lambda *a, **k: next(respostas))
    assert wizard._step_vault()[0] == (tmp_path / "Meu Vault").resolve()
    vistos = []
    monkeypatch.setattr(wizard.console, "input", lambda p, **k: vistos.append(p) or "")
    wizard._pedir_modelo_mlx()
    from rich.text import Text
    assert wizard.MODELO_MLX_PADRAO in Text.from_markup(vistos[0]).plain


@pytest.mark.parametrize("codigo", [0, 1])
def test_tarefa_do_windows_sem_o_prazo_de_72_horas(monkeypatch, tmp_path, codigo):
    """Com o Agendador falso: confere o que e pedido, e nao o efeito num Windows."""
    pedidos = []

    def rodar(cmd, timeout=30):
        pedidos.append(cmd)
        return (codigo if cmd[0] == "powershell" else 0), "x"
    monkeypatch.setattr(service.platform, "system", lambda: "Windows")
    monkeypatch.setattr(service, "_run", rodar)
    monkeypatch.setattr(service, "WIN_STARTUP_CMD", tmp_path / "a")
    monkeypatch.setattr(service, "WIN_STARTUP_VBS", tmp_path / "b")
    r = service.install()
    assert r["status"] == "installed" and ("72 hours" in r["hint"]) is bool(codigo)
    assert "'delegation-core'" in pedidos[1][-1] and "ExecutionTimeLimit ([TimeSpan]::Zero)" in pedidos[1][-1]
