"""Guards ensuring the Office dashboard displays no invented numbers/labels and waits for the API port."""
from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1] / "dashboard" / "src"
HTML = (RAIZ / "index.html").read_text(encoding="utf-8")
JS = (RAIZ / "main.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("inventado", [
    "3,162", "Corsair", "MP600", "150 in / 40 out", "110 in / 30 out", "280 in / 120 out", "50 in / 25 out",
    "Max Concurrent Agents: <strong>4", "Iteration Budget: <strong>30", "Linux x86_64", "GSSHardwareServer",
    "Btrfs subvolume @home", "HEALTHY", "Active Locks", "NVMe Btrfs",
    "Paperclip Concurrency Guard", "8-Stage AST Reduction", "test AST compression", "Headroom AST pruner",
    "10.42.0.1", "10.42.0.73",
    "distributed span tracing", "Telemetry Active", "LangWatch Spans Waterfall", "(Dagu DAG)",
    "Entrada Multimodal", "Processamento LLM", "Generate architecture diagrams",
    # Hardcoded statusbar placeholders removed from Office HTML
    "Claude Vault", "159 notes", "BAAI/bge-m3",
])
def test_html_sem_valor_fixo(inventado):
    assert inventado not in HTML


@pytest.mark.parametrize("padrao", [
    r'data\.status \|\| "HEALTHY"', r'"local-gemma-12b"', r'"tr-001"',
    r': "35\.0%"', r'tokens_saved_estimate \?\? 80', r'effective_pool \?\? 32768', r'free_vram_gb \?\? 12',
    r'res\.status \|\| "OK"', r'vram\.provider \|\| "sysfs"', r'route\.selected_host', r'free_vram_gb \?\? 0',
    r'mermaid_code \|\| "flowchart',
])
def test_js_sem_valor_padrao_inventado(padrao):
    assert re.search(padrao, JS) is None


def _corpo(nome: str) -> str:
    i = JS.index(f"async function {nome}(")
    return JS[i:JS.index("\n}\n", i)]


@pytest.mark.parametrize("funcao", ["apiGet", "apiPost"])
def test_todo_pedido_espera_a_porta(funcao):
    corpo = _corpo(funcao)
    assert corpo.index("await apiPronta") < corpo.index("fetch(")


def test_main_resolve_e_rejeita_a_espera():
    corpo = _corpo("main")
    assert corpo.index("_resolverApi()") > corpo.index("apiBase = `http://127.0.0.1:${port}`")
    assert "_rejeitarApi(e)" in corpo


def test_401_vira_aviso_na_tela():
    assert "res.status === 401" in _corpo("lerResposta") and "avisarTokenRecusado()" in _corpo("lerResposta")
    assert 'id = "aviso-api"' in JS or 'aviso.id = "aviso-api"' in JS


def test_telemetria_diz_o_nome_desta_maquina():
    from delegation_core.cores.platform.telemetry.hardware import HardwareSupervisor

    metrics = HardwareSupervisor().get_server_metrics()
    assert metrics["host"] == socket.gethostname()
    assert metrics["memory_ram"] is not None and metrics["memory_ram"]["total_gb"] > 0


def test_a_reducao_da_poda_e_texto_na_api_e_na_tela():
    from delegation_core.cores.platform.pruner.token_reducer import TokenPruningEngine

    res = TokenPruningEngine().prune_context("x = 1   # end\n\n\n// comment\ny = 2\n")
    assert isinstance(res["reduction_ratio"], str) and res["reduction_ratio"].endswith("%")
    corpo = _corpo("runPruneBenchmark")
    assert "reduction_ratio * 100" not in corpo
    assert 'typeof res.reduction_ratio === "string" ? res.reduction_ratio' in corpo
