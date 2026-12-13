"""Hooks em Python, um por host: reescrevem so comando conhecido e simples, nunca concedem permissao."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core.hooks_agentes import HOSTS, decidir, responder
from delegation_core.hooks_agentes.cli import cmd_rewrite

SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "hooks_agentes" / "scripts"


def test_decisao():
    assert decidir("terraform plan") == "delegation-core shell 'terraform plan'"
    assert decidir("pytest -x") == "delegation-core shell 'pytest -x'", "modulo Rust anotado tambem"
    for c in ("ls | head", "git status && ls", "echo $(date)", "comando-desconhecido", "delegation-core shell x", ""):
        assert decidir(c) is None, c


def _resp(host, payload):
    s = responder(host, json.dumps(payload))
    return None if s is None else json.loads(s)


def test_formato_de_cada_host():
    c = {"command": "terraform plan", "description": "d"}
    r = _resp("claude", {"tool_name": "Bash", "tool_input": c})["hookSpecificOutput"]
    assert r["updatedInput"]["command"].startswith("delegation-core shell") and r["updatedInput"]["description"] == "d"
    assert _resp("codex", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": c})
    assert _resp("vscode", {"tool_name": "run_in_terminal", "tool_input": c})
    cli = _resp("copilot-cli", {"toolName": "bash", "toolArgs": json.dumps(c)})
    assert cli["modifiedArgs"]["command"].startswith("delegation-core") and "permissionDecision" not in cli
    ide = _resp("copilot-ide", {"toolName": "run_in_terminal", "toolArgs": json.dumps(c)})
    assert ide["permissionDecision"] == "deny" and "re-run" in ide["permissionDecisionReason"]
    g = _resp("gemini", {"tool_name": "run_shell_command", "tool_input": c})
    assert g["decision"] == "ask_user" and g["hookSpecificOutput"]["tool_input"]["command"].startswith("delegation-core")
    a = _resp("antigravity", {"toolCall": {"name": "run_command", "args": {"CommandLine": "terraform plan"}}})
    assert a["overwrite"]["CommandLine"].startswith("delegation-core")
    assert _resp("vibe", {"tool_name": "bash", "tool_input": c})["hook_specific_output"]
    assert _resp("trae", {"tool_name": "RunCommand", "tool_input": c})["hookSpecificOutput"]["updatedInput"]
    assert _resp("droid", {"tool_name": "Execute", "tool_input": c})
    cur = _resp("cursor", {"tool_input": c})
    assert cur["permission"] == "ask" and cur["updated_input"]["command"].startswith("delegation-core")


def test_nunca_concede_permissao():
    c = {"command": "terraform plan"}
    payloads = {"claude": {"tool_name": "Bash", "tool_input": c},
                "codex": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": c},
                "vscode": {"tool_name": "Bash", "tool_input": c}, "trae": {"tool_name": "RunCommand", "tool_input": c},
                "droid": {"tool_name": "Bash", "tool_input": c},
                "copilot-cli": {"toolName": "bash", "toolArgs": json.dumps(c)}}
    for host, p in payloads.items():
        texto = responder(host, json.dumps(p))
        assert '"allow"' not in texto, host


def test_entrada_ruim_falha_aberto():
    for host in HOSTS:
        for entrada in ("", "nao e json", "[1,2]", json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls | wc"}})):
            s = responder(host, entrada)
            assert s is None or json.loads(s) in ({}, {"decision": "allow"}), (host, entrada)


def test_rewrite_codigos_de_saida(capsys):
    assert cmd_rewrite(SimpleNamespace(comando="helm list")) == 3
    assert capsys.readouterr().out.strip() == "delegation-core shell 'helm list'"
    assert cmd_rewrite(SimpleNamespace(comando="comando-desconhecido")) == 1


def test_script_python_de_verdade():
    """O script do Claude, executado como o Claude Code executaria."""
    p = subprocess.run([sys.executable, str(SCRIPTS / "claude.py")], capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "helm list"}}), timeout=30)
    assert json.loads(p.stdout)["hookSpecificOutput"]["updatedInput"]["command"] == "delegation-core shell 'helm list'"
    assert sorted(f.stem for f in SCRIPTS.glob("*.py")) == sorted(h.replace("-", "_") for h in HOSTS)


def test_plugin_hermes():
    import importlib.util
    spec = importlib.util.spec_from_file_location("plugin_hermes", SCRIPTS / "hermes" / "__init__.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    registrados = {}
    m.register(SimpleNamespace(register_hook=lambda nome, f: registrados.setdefault(nome, f)))
    args = {"command": "helm list"}
    registrados["pre_tool_call"](tool_name="terminal", args=args)
    assert args["command"] == "delegation-core shell 'helm list'"


# ── UTF-8 nos dois lados do pipe ─────────────────────────────────────────────
#
# Todo host manda e le o JSON em UTF-8. No Windows o Python abre um pipe na
# pagina ANSI (doc de `sys.stdin`), com erro estrito; PYTHONIOENCODING=cp1252
# reproduz isso aqui. Medido em 13/12/2026: "Á" no comando (0x81 em UTF-8,
# indefinido em cp1252) saia com rc=1 e UnicodeDecodeError, sem resposta;
# "ação" passava so porque ler e escrever em cp1252 se desfazem.

_COMANDO_COM_ACENTO = "helm list --namespace Ávila “x”"


def _rodar_script(script, payload, env_extra, *args):
    """O ambiente do teste menos PYTHON*, LC_* e LANG. Um ambiente minimo nao
    serve: no Windows o filho precisa do USERPROFILE, porque o config chama
    Path.home() no import, e sem ele o hook falhava aberto e nao respondia
    (CI do Office no Windows, 13/12/2026)."""
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "LC_")) and k != "LANG"}
    env.update({"PYTHONIOENCODING": "cp1252", **env_extra})
    return subprocess.run([sys.executable, *args, str(script)], input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          capture_output=True, env=env, timeout=30)


def _payload_do_host(host: str) -> dict:
    """O formato de cada host, o mesmo de `test_formato_de_cada_host`."""
    c = {"command": _COMANDO_COM_ACENTO, "description": "lista"}
    return {
        "claude": {"tool_name": "Bash", "tool_input": c},
        "codex": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": c},
        "vscode": {"tool_name": "run_in_terminal", "tool_input": c},
        "copilot_cli": {"toolName": "bash", "toolArgs": json.dumps(c)},
        "copilot_ide": {"toolName": "run_in_terminal", "toolArgs": json.dumps(c)},
        "gemini": {"tool_name": "run_shell_command", "tool_input": c},
        "antigravity": {"toolCall": {"name": "run_command", "args": {"CommandLine": _COMANDO_COM_ACENTO}}},
        "vibe": {"tool_name": "bash", "tool_input": c},
        "trae": {"tool_name": "RunCommand", "tool_input": c},
        "droid": {"tool_name": "Execute", "tool_input": c},
        "cursor": {"tool_input": c},
    }[host]


@pytest.mark.parametrize("script", sorted(SCRIPTS.glob("*.py")), ids=lambda p: p.stem)
def test_cada_script_le_e_escreve_utf8_mesmo_com_o_pipe_em_cp1252(script):
    """Cada script, com o payload do seu host, devolve o comando com acento.
    Exigir a resposta e o que pega o hook que falha aberto: saida vazia tambem
    e UTF-8 valido, e foi assim que um ambiente quebrado passou no Windows."""
    p = _rodar_script(script, _payload_do_host(script.stem), {"PYTHONPATH": str(SCRIPTS.parents[2])}, "-P")
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-600:]
    resposta = json.loads(p.stdout.decode("utf-8"))
    assert _COMANDO_COM_ACENTO in json.dumps(resposta, ensure_ascii=False)


def test_o_script_do_claude_devolve_o_comando_com_acento_intacto():
    payload = {"tool_name": "Bash", "tool_input": {"command": _COMANDO_COM_ACENTO, "description": "lista"}}
    p = _rodar_script(SCRIPTS / "claude.py", payload, {"PYTHONPATH": str(SCRIPTS.parents[2])}, "-P")
    novo = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"]["updatedInput"]["command"]
    assert novo == f"delegation-core shell '{_COMANDO_COM_ACENTO}'"


@pytest.mark.skipif(sys.platform == "win32", reason="o duble do comando e um script com shebang")
def test_sem_o_pacote_o_script_repassa_ao_comando_em_utf8(tmp_path):
    """Sem `delegation_core` importavel, o script chama `delegation-core hook`.
    O filho e Python: sem PYTHONIOENCODING=utf-8 ele herdaria o cp1252 e o pai,
    lendo UTF-8, trocaria o acento por U+FFFD; num locale que nao e UTF-8 (LC_ALL=C
    com PYTHONUTF8=0), o pai sem `encoding=` estouraria UnicodeDecodeError."""
    duble = tmp_path / "delegation-core"
    duble.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "cmd = json.loads(sys.stdin.read())['tool_input']['command']\n"
        "print(json.dumps({'eco': cmd, 'arg': sys.argv[1:]}, ensure_ascii=False))\n",
        encoding="utf-8")
    duble.chmod(0o755)
    payload = {"tool_name": "Bash", "tool_input": {"command": _COMANDO_COM_ACENTO}}
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    p = _rodar_script(SCRIPTS / "claude.py", payload, env, "-S")
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-600:]
    assert json.loads(p.stdout.decode("utf-8")) == {"eco": _COMANDO_COM_ACENTO, "arg": ["hook", "claude"]}
