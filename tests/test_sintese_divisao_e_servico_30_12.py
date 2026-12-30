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
    assert linha == 'ExecStart="/home/a b/50%% R&D/$x/delegation-core" run'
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


@pytest.mark.parametrize("abre, dentro", [("```text", FM), ("```yml", FM), ("````markdown", FM), ("Here is the note:\n```markdown", "")])
def test_embrulhos_que_o_modelo_usa_saem(abre, dentro):
    corpo = dentro + "## A\ntexto\n\n```bash\nls\n```\nfim\n"
    limpa = synthesizer.sanitize_note(f"{abre}\n{corpo}{'`' * abre.count('`')}")
    assert limpa.count("```") == 2 and "```bash\nls\n```\nfim" in limpa
    assert limpa.startswith("---\n") or not dentro


def test_codigo_da_nota_antes_de_uma_regua_fica_inteiro():
    nota = FM + "## A\n\n```bash\nls\n```\n---\n\n## B\ntexto\n\n```\nx\n```\nfim"
    assert synthesizer.sanitize_note(nota) == nota


def test_nota_embrulhada_e_cortada_no_segundo_bloco():
    limpa = synthesizer.sanitize_note("```markdown\n" + FM + "## A\n```bash\nls\n```\n## B\n```python\nx = 1")
    assert limpa.endswith("## A\n```bash\nls\n```\n## B\n```python\nx = 1")


def test_so_o_frontmatter_cercado_com_bloco_depois():
    limpa = synthesizer.sanitize_note("```yaml\n---\ntitle: x\n---\n\n```\n\n## A\n```\nls\n```\nfim")
    assert limpa.startswith("---\ntitle:") and limpa.endswith("## A\n```\nls\n```\nfim")


def test_titulo_dentro_de_codigo_nao_e_secao_vazia():
    nota = "## A\n\n```\n## passo 1\n## passo 2\n```\nfim"
    assert synthesizer.sanitize_note(nota) == nota


def test_texto_repetido_nao_custa_o_quadrado():
    import time
    t0 = time.perf_counter()
    for trecho in ("\n\nThis is mais uma frase.", "\n[Page 3]\ntexto"):
        assert synthesizer.sanitize_note("## A\n" + trecho * 12000 + "\n## Z\nfim").endswith("## Z\nfim")
    assert time.perf_counter() - t0 < 5


@pytest.mark.parametrize("bloco", ["- ```bash\n  # instala\n  ```", "```npm install```", "1. passo\n\n    ```\n    # x\n    ```"])
def test_cerca_em_lista_e_codigo_na_linha_nao_engolem_as_secoes(bloco):
    texto = f"# A\num\n\n{bloco}\n\n# B\ndois\n\n# C\ntres\n"
    assert [t for t, _ in splitter._split_by_headings(texto)] == ["A", "B", "C"]


def test_pasta_de_outra_instalacao_e_recusada_e_a_nota_do_usuario_fica(tmp_path, monkeypatch):
    from delegation_core import config
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "real")
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "real" / "config.json")
    base = tmp_path / "meu"
    nota = base / "vault" / next(iter(test_drive.AMOSTRAS))
    nota.parent.mkdir(parents=True)
    nota.write_text("minha")
    test_drive.preparar(base)
    test_drive.preparar(base)  # a dele mesmo pode ser refeita
    assert nota.read_text() == "minha"
    arq = base / ".delegation_core" / "config.json"
    arq.write_text('{"vault_path": "/outro"}')
    with pytest.raises(ValueError, match="another install"):
        test_drive.preparar(base)
    assert arq.read_text() == '{"vault_path": "/outro"}'


@pytest.mark.parametrize("nota", [
    "```text\nabc\n```\n\nexplica\n\n```bash\nls\n```",
    "Resumo.\n\n```markdown\n# exemplo\n```\n\nFim.",
])
def test_bloco_da_nota_no_comeco_nao_perde_a_cerca(nota):
    assert synthesizer.sanitize_note(nota) == nota


def test_cerca_markdown_da_nota_sai_com_frase_antes_e_depois():
    from delegation_core.synthesizer import _sem_cerca_da_nota
    limpo = _sem_cerca_da_nota("Aqui esta a nota:\n```markdown\n# T\n\n## D\n- a\n```\nFim.")
    assert "```" not in limpo and "## D" in limpo
    exemplo = "Como escrever:\n```markdown\n# Titulo\n```\n\n## Regras\n- a"
    assert _sem_cerca_da_nota(exemplo) == exemplo
    ponto = "Here is the structured note.\n\n```markdown\n## Summary\n- a\n```\n\nLet me know if you need more."
    assert "```" not in _sem_cerca_da_nota(ponto)
    meio = "Texto da nota, sem titulo.\n\n```markdown\n## Exemplo\n- a\n```\n\nMais texto da nota."
    assert _sem_cerca_da_nota(meio) == meio
