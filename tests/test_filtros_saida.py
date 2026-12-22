"""Porte do motor TOML do RTK: testes embutidos dele, camada de execucao, hook e CLI.

A paridade com o binario real (408 de 420 saidas iguais, hash incluso)
foi medida por `scripts/paridade_rtk.py` em 05/10/2026 e roda aqui quando
RTK_BIN aponta para um binario. As 12 diferentes sao 6 do dotnet-build e 6 do
uv-sync: no RTK esses dois comandos vao para modulos Rust proprios
(dotnet_cmd.rs, uv_cmd.rs), que tem precedencia sobre o filtro TOML.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core.filtros_saida import execucao, motor
from delegation_core.filtros_saida.cli import reescrever


def test_os_151_testes_embutidos_do_rtk_passam():
    r = motor.verificar()
    assert r["filters"] == 62 and r["total"] == 151
    assert r["failed"] == [], r["failed"][:3]
    assert r["without_tests"] == []


def _filtro(**kw):
    return motor.compilar("t", {"match_command": "^t\\b", **kw})


def test_estagios_que_os_testes_do_rtk_nao_cobrem():
    """Mutacao mostrou que max_lines, truncate, head, strip_ansi e replace passavam sem teste."""
    assert motor.aplicar(_filtro(max_lines=2), "a\nb\nc\nd") == "a\nb\n... (2 lines truncated)"
    assert motor.aplicar(_filtro(truncate_lines_at=6), "abcdefghij") == "abc..."
    assert motor.aplicar(_filtro(head_lines=1), "a\nb\nc") == "a\n... (2 lines omitted)"
    assert motor.aplicar(_filtro(tail_lines=1), "a\nb\nc") == "... (2 lines omitted)\nc"
    assert motor.aplicar(_filtro(head_lines=1, tail_lines=1), "a\nb\nc\nd") == "a\n... (2 lines omitted)\nd"
    assert motor.aplicar(_filtro(strip_ansi=True), "\x1b[31mvermelho\x1b[0m") == "vermelho"
    assert motor.aplicar(_filtro(replace=[{"pattern": "(\\w+)=(\\d+)", "replacement": "$2:${1}"}]), "x=1") == "1:x"
    assert motor.aplicar(_filtro(on_empty="nada"), "\n\n") == "nada"
    assert motor.aplicar(_filtro(), "a\r\nb\r\n") == "a\nb", "str::lines() do Rust tira o \\r"


def test_recusas_de_compilacao():
    with pytest.raises(motor.ErroDeFiltro, match="mutually exclusive"):
        _filtro(strip_lines_matching=["a"], keep_lines_matching=["b"])
    with pytest.raises(motor.ErroDeFiltro, match="unknown fields"):
        _filtro(cor="azul")
    assert not motor.ancorado("liquibase|^x") and motor.ancorado("(?i)^a|^b")


def test_camada_de_execucao_guarda_e_recupera():
    f = _filtro(max_lines=3)
    bruto = "\n".join(f"linha {i} com algum texto" for i in range(50))
    r = execucao.exibir(f, bruto, "t x")
    assert r["lossy"] and r["recall_hint"].startswith("[+47 hidden: delegation-core recall ")
    h = r["recall_hint"].split()[-1].rstrip("]")
    assert execucao.recuperar(h, 4)["output"].startswith("linha 3 ")
    assert execucao.recuperar(h)["total_lines"] == 50


def test_guarda_nunca_pior_e_falha_guardada():
    f = _filtro(on_empty="t: nenhuma saida relevante neste comando")
    assert execucao.exibir(f, "\n", "t")["output"] == "\n", "o resumo maior que o original perde"
    g = _filtro(strip_lines_matching=["^ok"])
    bruto = "ok\n" * 300 + "erro fatal"
    r = execucao.exibir(g, bruto, "t", codigo=1)
    assert r["output"].startswith("erro fatal\n[full output: delegation-core recall ")


def test_resposta_pronta_do_filtro_nao_vale_para_comando_que_falhou():
    """Desvio declarado do RTK (cabecalho de `execucao.py`): com codigo de saida diferente de 0, a mensagem
    de `on_empty` ou de `match_output` ("make: ok", "no changes detected") da lugar a saida original e ao codigo."""
    make = motor.achar("make all")
    bruto = ("make[1]: Entering directory '/x'\nmake[1]: *** [Makefile:3: foo.o] Error 1\n"
             "make[1]: Leaving directory '/x'\n")
    assert execucao.exibir(make, bruto, "make all")["output"] == "make: ok", "com codigo 0 fica como no RTK"
    r = execucao.exibir(make, bruto, "make all", codigo=2)
    assert r["output"] == bruto.rstrip("\n") + "\n[exit code 2]" and not r["lossy"]
    assert execucao.exibir(make, "", "make -q", codigo=1)["output"] == "[exit code 1]", "sem saida: so o codigo"
    # 40 linhas de ruido (mais de 500 bytes): a original inteira, nao "make: ok" com a dica de recuperacao.
    grande = "make[1]: Entering directory '/x'\n" * 40
    assert execucao.exibir(make, grande, "make all", codigo=2)["output"] == grande.rstrip("\n") + "\n[exit code 2]"

    plan = motor.achar("terraform plan")
    assert execucao.exibir(plan, "Refreshing state... [id=vpc-abc]\n", "terraform plan")["output"] == \
        "terraform plan: no changes detected"
    r = execucao.exibir(plan, "Refreshing state... [id=vpc-abc]\n", "terraform plan", codigo=1)
    assert r["output"] == "Refreshing state... [id=vpc-abc]\n[exit code 1]"

    valida = motor.achar("tofu validate")
    bruto = "Success! The configuration is valid, but there were some validation warnings.\nError: provider failed"
    assert execucao.exibir(valida, bruto, "tofu validate")["output"].startswith("ok (valid)\n[full output: ")
    assert execucao.exibir(valida, bruto, "tofu validate", codigo=1)["output"] == bruto + "\n[exit code 1]"


def test_comando_que_falhou_sem_resposta_pronta_fica_como_estava():
    # O desvio so troca a resposta pronta: saida filtrada de comando que falhou segue igual a do RTK.
    make = motor.achar("make all")
    bruto = ("make[1]: Entering directory '/x'\ncc -c foo.c\nfoo.c:1:1: error: x\n"
             "make: *** [Makefile:2: all] Error 2\n")
    assert execucao.exibir(make, bruto, "make all", codigo=2)["output"] == \
        "cc -c foo.c\nfoo.c:1:1: error: x\nmake: *** [Makefile:2: all] Error 2"


def test_hook_so_reescreve_comando_simples_e_nunca_concede_permissao():
    r = reescrever({"tool_name": "Bash", "tool_input": {"command": "terraform plan -out x", "description": "d"}})
    out = r["hookSpecificOutput"]
    assert out["updatedInput"] == {"command": "delegation-core shell 'terraform plan -out x'", "description": "d"}
    assert "permissionDecision" not in out
    for cmd in ("terraform plan | head", "terraform plan && ls", "terraform plan > f", "echo $(terraform plan)",
                "ls -la", "delegation-core shell 'terraform plan'"):
        assert reescrever({"tool_name": "Bash", "tool_input": {"command": cmd}}) is None, cmd
    assert reescrever({"tool_name": "Read", "tool_input": {"command": "terraform plan"}}) is None


def test_cli_run_de_verdade():
    """Um comando real (df tem filtro), pelo executavel do modulo."""
    p = subprocess.run([sys.executable, "-m", "delegation_core", "shell", "df -h"],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.strip()
    p = subprocess.run([sys.executable, "-m", "delegation_core", "shell", "exit 3"],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 3, "o codigo de saida e o do comando"


def test_ferramentas_mcp():
    import asyncio
    import delegation_core.server as server
    r = json.loads(asyncio.run(server.filter_output(command="comando-sem-filtro", output="a\nb")))
    assert r == {"output": "a\nb", "filter": None, "lossy": False}
    r = json.loads(asyncio.run(server.filter_output(command="terraform plan",
                                                    output="Refreshing state... [id=1]\n\nPlan: 1 to add")))
    assert r["filter"] == "terraform-plan" and r["output"] == "Plan: 1 to add"
    assert "not_found" in server.recall_output(hash="000000000000")


@pytest.mark.skipif(not os.environ.get("RTK_BIN"), reason="RTK_BIN nao aponta para um binario do RTK")
def test_paridade_com_o_binario_real(tmp_path):
    raiz = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, str(raiz / "scripts" / "paridade_rtk.py"), str(tmp_path)],
                       capture_output=True, text=True, timeout=900)
    r = json.loads((tmp_path / "resultado.json").read_text())
    diferentes = {d["filtro"] for d in r["diferentes"]}
    assert diferentes <= {"dotnet-build", "uv-sync"}, (diferentes, p.stdout)
