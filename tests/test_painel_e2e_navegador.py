"""Browser end-to-end test across all Office dashboard tabs and Observatory views under strict Tauri CSP.

Launches `python -m delegation_core run` in an isolated test-drive HOME/vault and runs
`scripts/painel_e2e.py` in headless Chromium. Skips unless `DC_E2E_PYTHON` points to a
Python environment with Playwright installed.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from delegation_core import test_drive

RAIZ = Path(__file__).resolve().parents[1]
PYTHON_NAVEGADOR = os.environ.get("DC_E2E_PYTHON", "")

pytestmark = pytest.mark.skipif(not PYTHON_NAVEGADOR, reason="DC_E2E_PYTHON (Python with Playwright) not set")


def _status(porta: int, token: str) -> int:
    pedido = urllib.request.Request(f"http://127.0.0.1:{porta}/api/status", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(pedido, timeout=2) as r:
            return r.status
    except OSError:
        return 0


@pytest.fixture
def daemon(tmp_path):
    td = tmp_path / "td"
    r = test_drive.preparar(td)
    # One folder longer than a page of the note list (200): with the sample vault alone, "Load more" never shows.
    longa = Path(r["vault"]) / "Sessions"
    longa.mkdir(exist_ok=True)
    for i in range(230):
        (longa / f"2026-01-{1 + i % 28:02d}-draft-{i:03d}.md").write_text(
            f"---\ntitle: Draft {i:03d}\ndate: 2026-01-{1 + i % 28:02d}\n---\n\n## Summary\nSample note {i}.\n", encoding="utf-8")
    cfg = json.loads(Path(r["config"]).read_text(encoding="utf-8"))
    cfg["dashboard_port"] = test_drive.porta_livre()
    Path(r["config"]).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    env = {**os.environ, "HOME": str(r["home"]), "USERPROFILE": str(r["home"]),
           "PYTHONPATH": str(RAIZ / "src"), "FASTMCP_DISABLE_UPDATE_CHECK": "1", "CUDA_VISIBLE_DEVICES": ""}
    if os.environ.get("DC_E2E_HF_HOME"):
        env["HF_HOME"] = os.environ["DC_E2E_HF_HOME"]
    log = open(tmp_path / "daemon.log", "wb")
    proc = subprocess.Popen([sys.executable, "-m", "delegation_core", "run"], env=env, stdout=log, stderr=log,
                            start_new_session=True)
    try:
        limite = time.monotonic() + 180
        while _status(cfg["dashboard_port"], r["token"]) != 200:
            if proc.poll() is not None:
                pytest.fail(f"o daemon saiu com {proc.returncode}:\n"
                            + (tmp_path / "daemon.log").read_text(errors="replace")[-3000:])
            if time.monotonic() > limite:
                pytest.fail("o painel nao respondeu em 180 s:\n"
                            + (tmp_path / "daemon.log").read_text(errors="replace")[-3000:])
            time.sleep(0.5)
        yield cfg["dashboard_port"], r["token"], tmp_path
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
        log.close()


def _csp_do_app() -> str:
    conf = json.loads((RAIZ / "dashboard" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    return conf["app"]["security"]["csp"]


def test_todas_as_telas_sem_erro(daemon):
    porta, token, pasta = daemon
    saida = pasta / "e2e"
    r = subprocess.run([PYTHON_NAVEGADOR, str(RAIZ / "scripts" / "painel_e2e.py"), str(porta), token, str(saida),
                        "--observatorio", f"--csp={_csp_do_app()}"], capture_output=True, text=True, timeout=420)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-3000:]
    res = json.loads((saida / "resultado.json").read_text(encoding="utf-8"))
    problemas = []
    if res["abertura"]["eventos"] or res["abertura"]["erro_visivel"]:
        problemas.append(("abertura", res["abertura"]))
    for aba, v in res["abas"].items():
        if v.get("clique") or v.get("eventos") or v.get("erro_visivel"):
            problemas.append((aba, v))
    proc = res["processo"]
    if not (proc["criou"] and proc["abriu"] and proc["pausou"] and proc["passo"]) or proc["eventos"] or proc["erro_visivel"]:
        problemas.append(("processo", proc))
    san = res["saneador"]
    if not san["marca"] or san["eventos"] or san.get("erro"):
        problemas.append(("saneador", san))
    conv = res["conversao"]
    if shutil.which("ocrmypdf") is None:
        estado_certo = conv["ocrmypdf"] == "NOT_INSTALLED"
    else:
        estado_certo = conv["ocrmypdf"] not in ("", "NOT_INSTALLED")
    if not estado_certo or "NO_TEXT_EXTRACTED" not in conv.get("topo", "") or conv["eventos"] or conv.get("erro"):
        problemas.append(("conversao", conv))
    tel = res["telemetria"]
    if tel["servicos"] <= 0 or not tel["pruner_preview"] or "NaN" in tel["pruner_badge"] or tel["eventos"] or tel.get("erro") or tel.get("erro_visivel"):
        problemas.append(("telemetria", tel))
    tec = res["teclado"]
    passos = ("uma_parada_de_tab", "foco_fica_na_pasta", "setas_movem", "carregar_mais_nao_arrasta_a_lista",
              "indice_marca_a_secao", "logs_sem_coluna", "dialogo_prende_e_devolve_o_foco",
              "primeira_abertura_prende_o_tab", "divisoria_responde_as_setas", "divisoria_segue_o_ponteiro",
              "conteudo_tem_piso_na_janela_do_app")
    falhos = [k for k in passos if tec.get(k) is not True]
    if falhos or tec["eventos"]:
        problemas.append(("teclado", {"falhos": falhos, **tec}))
    tema = res["tema"]
    if not (tema["claro"] and tema["escuro"]) or tema["eventos"] or tema.get("erro"):
        problemas.append(("tema", tema))
    obs = res["observatorio"]
    if obs["eventos"] or any(obs["erro_visivel"].values()) or not all(obs.get("trocou", {}).values()) \
            or sorted(obs.get("trocou", {})) != ["1", "2", "3"]:
        problemas.append(("observatorio", obs))
    assert len(res["abas"]) == 10, f"Office dashboard should expose 10 honest tabs: {sorted(res['abas'])}"
    assert not problemas, json.dumps(problemas, indent=1, ensure_ascii=False)[:4000]
