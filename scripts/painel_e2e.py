"""Walk every screen of the Office dashboard against a real daemon and record errors.

Usage: python painel_e2e.py <panel port> <token> <output dir> [--observatorio] [--csp=<policy>]
Requires Playwright and its Chromium binary. Not an app runtime dependency: runs in a separate
Python via tests/test_painel_e2e_navegador.py when DC_E2E_PYTHON is set.

Checks every classic dashboard tab (buttons with data-tab), interactive workflows (Tasks CRUD,
Skills Sanitizer humanizer patterns, Documents scanned-PDF ocrmypdf status, Telemetry Pruner
and Self-Hosted Reference Catalog, keyboard and focus in the vault tree, the dock index and the
dialogs, Dark/Light Grimstone v3 theme toggle), and Observatory views
(Sky, Code, Status) under the strict Content-Security-Policy from tauri.conf.json.
"""
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PORTA, TOKEN, SAIDA = sys.argv[1], sys.argv[2], Path(sys.argv[3])
SAIDA.mkdir(parents=True, exist_ok=True)
BASE = f"http://127.0.0.1:{PORTA}"
CSP = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--csp=")), None)
RE_ERRO_VISIVEL = re.compile(
    r"(unavailable|failed|could not|error loading|error:|\berro\b|nao respondeu|não respondeu|unreachable|\bundefined\b|\bNaN\b|\[object Object\]|invalid bearer|refused)",
    re.I,
)


def coletar(pg, eventos):
    pg.on("pageerror", lambda e: eventos.append({"tipo": "pageerror", "texto": str(e)[:300]}))
    pg.on("console", lambda m: m.type == "error" and eventos.append({"tipo": "console", "texto": m.text[:300]}))
    pg.on("requestfailed", lambda r: eventos.append({"tipo": "falhou", "texto": r.url.replace(BASE, "")[:200] + " " + (r.failure or "")}))
    pg.on("response", lambda r: r.status >= 400 and eventos.append({"tipo": f"http {r.status}", "texto": r.url.replace(BASE, "")[:200]}))


def texto_de_erro(pg, seletor):
    try:
        pg.locator(seletor).first.wait_for(timeout=2000)
        t = pg.eval_on_selector(seletor, """n => {
            const livres = [...n.querySelectorAll("[data-conteudo-livre]")];
            const antes = livres.map((x) => x.style.display);
            livres.forEach((x) => { x.style.display = "none"; });
            const texto = n.innerText;
            livres.forEach((x, i) => { x.style.display = antes[i]; });
            return texto;
        }""")
    except Exception as e:  # noqa: BLE001
        return f"(nao li {seletor}: {type(e).__name__})"
    achados = sorted({m.group(0) for m in RE_ERRO_VISIVEL.finditer(t)})
    return ", ".join(achados)


def pdf_sem_texto() -> bytes:
    """Minimal single-page PDF with a gray rectangle and zero text, like a scanned page."""
    conteudo = b"0.5 g 20 20 160 160 re f"
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream",
    ]
    corpo = bytearray(b"%PDF-1.4\n")
    deslocamentos = []
    for i, obj in enumerate(objetos, 1):
        deslocamentos.append(len(corpo))
        corpo += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(corpo)
    corpo += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    corpo += b"".join(b"%010d 00000 n \n" % d for d in deslocamentos)
    corpo += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    return bytes(corpo)


resultado = {"base": BASE, "abas": {}, "inicio": time.strftime("%H:%M:%S")}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1500, "height": 1000})
    eventos = []
    coletar(pg, eventos)
    if CSP:
        def com_csp(route):
            if route.request.resource_type != "document":
                route.continue_()
                return
            r = route.fetch()
            route.fulfill(response=r, headers={**r.headers, "content-security-policy": CSP})
        pg.route("**/*", com_csp)
    resultado["csp"] = CSP
    pg.goto(f"{BASE}/index.html?port={PORTA}&token={TOKEN}")
    pg.wait_for_timeout(4000)
    pg.screenshot(path=str(SAIDA / "00-abertura.png"))
    resultado["abertura"] = {"eventos": list(eventos), "erro_visivel": texto_de_erro(pg, "body")}
    abas = pg.eval_on_selector_all("button[data-tab]", "bs => bs.map(b => b.dataset.tab)")
    for i, aba in enumerate(abas, 1):
        eventos.clear()
        try:
            pg.click(f'button[data-tab="{aba}"]', timeout=5000)
        except Exception as e:  # noqa: BLE001
            resultado["abas"][aba] = {"clique": f"falhou: {type(e).__name__}"}
            print(f"{aba}: clique falhou")
            continue
        pg.wait_for_timeout(2500)
        pg.screenshot(path=str(SAIDA / f"{i:02d}-{aba}.png"))
        visivel = texto_de_erro(pg, "body")
        resultado["abas"][aba] = {"eventos": list(eventos), "erro_visivel": visivel}
        print(f"{aba}: {len(eventos)} eventos; texto de erro: {visivel or '-'}")
        for ev in eventos[:6]:
            print(f"   {ev['tipo']}: {ev['texto']}")

    # Tasks CRUD workflow
    eventos.clear()
    cab = {"Authorization": f"Bearer {TOKEN}"}
    processo = {"id": "", "criou": False, "abriu": False, "pausou": False, "passo": False}

    def estado():
        ps = pg.request.get(f"{BASE}/api/processes?status=all", headers=cab).json().get("processes", [])
        return next((x for x in ps if x.get("name") == "e2e botoes"), {})

    def espera(cond, segundos=5.0):
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            if cond():
                return True
            pg.wait_for_timeout(200)
        return False

    try:
        pg.click('button[data-tab="tasks"]')
        pg.click("#tasks-new-btn")
        pg.fill("#task-name", "e2e botoes")
        pg.fill("#task-desc", "passada de navegador")
        pg.fill("#task-steps", "um\ndois")
        pg.click('#new-task-form button[type="submit"]')
        processo["criou"] = espera(lambda: bool(estado()))
        processo["id"] = estado().get("id", "")
        pg.locator(".task-card", has_text="e2e botoes").first.click(timeout=5000)
        pg.wait_for_selector('#task-detail button[data-status="paused"]', timeout=5000)
        processo["abriu"] = True
        pg.click('#task-detail button[data-status="paused"]')
        processo["pausou"] = espera(lambda: estado().get("status") == "paused")
        pg.wait_for_selector('#task-detail input[data-passo="0"]', timeout=5000)
        pg.click('#task-detail input[data-passo="0"]')
        processo["passo"] = espera(lambda: (estado().get("steps") or [{}])[0].get("done") is True)
    except Exception as e:  # noqa: BLE001
        processo["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    pg.screenshot(path=str(SAIDA / "80-processo.png"))
    processo["eventos"] = list(eventos)
    processo["erro_visivel"] = texto_de_erro(pg, "#task-detail")
    resultado["processo"] = processo
    print(f"processo: abriu {processo['abriu']}, pausou {processo['pausou']}, passo {processo['passo']}, "
          f"{len(eventos)} eventos, erro {processo.get('erro', '-')}, texto de erro: {processo['erro_visivel'] or '-'}")

    # Skills Sanitizer + humanizer patterns
    eventos.clear()
    saneador = {"marca": False, "chips": "", "nota": ""}
    try:
        pg.click('button[data-tab="skills"]')
        pg.fill("#sanitizer-input", "The report is ready. I hope this helps!")
        pg.click("#btn-sanitize-prompt")
        pg.wait_for_selector("#sanitizer-humanizer-chips .chip-humanizer", timeout=10000)
        saneador["chips"] = pg.inner_text("#sanitizer-humanizer-chips")
        saneador["nota"] = pg.inner_text("#sanitizer-score-badge")
        saneador["marca"] = "I hope this helps" in saneador["chips"] and "Chatbot residue" in saneador["chips"]
    except Exception as e:  # noqa: BLE001
        saneador["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    pg.screenshot(path=str(SAIDA / "81-saneador.png"))
    saneador["eventos"] = list(eventos)
    resultado["saneador"] = saneador
    print(f"saneador: marca {saneador['marca']}, nota {saneador['nota'] or '-'}, chips {saneador['chips'] or '-'!r}, "
          f"{len(eventos)} eventos, erro {saneador.get('erro', '-')}")

    # Documents conversion: scanned PDF without text -> NO_TEXT_EXTRACTED + ocrmypdf status
    eventos.clear()
    pdf = (SAIDA / "sem_texto.pdf").resolve()
    pdf.write_bytes(pdf_sem_texto())
    conversao = {"ocrmypdf": "", "linha": "", "topo": ""}
    try:
        pg.click('button[data-tab="multimodal"]')
        pg.fill("#mm-file-input", str(pdf))
        pg.click("#btn-mm-convert")
        pg.wait_for_selector("#mm-convert-preview [data-ocrmypdf]", timeout=30000)
        conversao["ocrmypdf"] = pg.get_attribute("#mm-convert-preview [data-ocrmypdf]", "data-ocrmypdf") or ""
        conversao["linha"] = pg.inner_text("#mm-convert-preview [data-ocrmypdf]")
        conversao["topo"] = pg.inner_text("#mm-convert-preview .mm-resultado-topo")
    except Exception as e:  # noqa: BLE001
        conversao["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    pg.screenshot(path=str(SAIDA / "82-conversao.png"))
    conversao["eventos"] = list(eventos)
    resultado["conversao"] = conversao
    print(f"conversao: ocrmypdf {conversao['ocrmypdf'] or '-'}, linha {conversao['linha'] or '-'!r}, "
          f"topo {conversao['topo'] or '-'!r}, {len(eventos)} eventos, erro {conversao.get('erro', '-')}")

    # Host Telemetry: RAM, Self-Hosted Reference Catalog, and Pruner Benchmark
    eventos.clear()
    telemetria = {"servicos": 0, "pruner_badge": "", "pruner_preview": False, "ram": ""}
    try:
        pg.click('button[data-tab="telemetry"]')
        pg.wait_for_selector("#selfhosted-catalog-list table tbody tr", timeout=10000)
        telemetria["servicos"] = pg.locator("#selfhosted-catalog-list table tbody tr").count()
        telemetria["ram"] = pg.inner_text("#hw-ram-used-pct")
        pg.fill("#prune-test-input", "# comment one\n# comment two\n\n\ndef hello():\n    return 42\n" * 3)
        pg.click("#btn-test-prune")
        pg.wait_for_selector("#prune-stats-result:not([hidden])", timeout=10000)
        telemetria["pruner_badge"] = pg.inner_text("#prune-stats-result")
        telemetria["pruner_preview"] = not pg.locator("#prune-output-preview").is_hidden()
    except Exception as e:  # noqa: BLE001
        telemetria["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    pg.screenshot(path=str(SAIDA / "83-telemetria.png"))
    telemetria["eventos"] = list(eventos)
    telemetria["erro_visivel"] = texto_de_erro(pg, "#tab-telemetry")
    resultado["telemetria"] = telemetria
    print(f"telemetria: servicos {telemetria['servicos']}, ram {telemetria['ram'] or '-'}, "
          f"pruner {telemetria['pruner_badge'] or '-'}, {len(eventos)} eventos")

    # Keyboard and focus: the vault tree, the dock index and the two dialogs
    eventos.clear()
    teclado = {"paradas_de_tab": -1, "foco_fica_na_pasta": False, "seta_move": False, "indice_do_vigia": 0,
               "logs_sem_coluna": False, "dialogo_recebe_foco": False, "esc_fecha": False, "foco_volta": False}
    try:
        pg.click('button[data-tab="notes"]')
        pg.wait_for_selector("#explorer .dir-row", timeout=10000)
        teclado["paradas_de_tab"] = pg.locator('#explorer [tabindex="0"]').count()
        estado_da_pasta = """f => {
            const r = [...document.querySelectorAll('#explorer .dir-row')].find((x) => x.dataset.folder === f);
            return r ? r.getAttribute('aria-expanded') : null;
        }"""
        pasta = pg.locator("#explorer .dir-row").first
        nome = pasta.get_attribute("data-folder")
        antes = pasta.get_attribute("aria-expanded")
        pasta.focus()
        pg.keyboard.press("Enter")
        espera(lambda: pg.evaluate(estado_da_pasta, nome) not in (antes, None))
        teclado["foco_fica_na_pasta"] = pg.evaluate("document.activeElement?.dataset?.folder ?? null") == nome
        if pg.evaluate(estado_da_pasta, nome) == "false":
            pg.keyboard.press("ArrowRight")
            espera(lambda: pg.evaluate(estado_da_pasta, nome) == "true")
        pg.wait_for_selector("#explorer .note-row", timeout=10000)
        pg.keyboard.press("ArrowDown")
        teclado["seta_move"] = pg.evaluate(
            "(f) => { const a = document.activeElement; return !!a.closest('#explorer') && a.dataset.folder !== f; }", nome)
        teclado["paradas_de_tab"] = max(teclado["paradas_de_tab"], pg.locator('#explorer [tabindex="0"]').count())

        pg.click('button[data-tab="vigia"]')
        pg.wait_for_selector("#dock-indice.active .dock-indice-item", timeout=5000)
        teclado["indice_do_vigia"] = pg.locator("#dock-indice.active .dock-indice-item").count()
        pg.click('button[data-tab="logs"]')
        teclado["logs_sem_coluna"] = espera(lambda: pg.evaluate(
            "getComputedStyle(document.getElementById('left-dock')).display === 'none'"))
        pg.click('button[data-tab="notes"]')

        pg.focus("#btn-settings-trigger")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#settings-modal:not([hidden])", timeout=5000)
        teclado["dialogo_recebe_foco"] = pg.evaluate(
            "document.getElementById('settings-modal').contains(document.activeElement)")
        pg.keyboard.press("Escape")
        teclado["esc_fecha"] = espera(lambda: pg.evaluate("document.getElementById('settings-modal').hidden"))
        teclado["foco_volta"] = pg.evaluate("document.activeElement?.id ?? null") == "btn-settings-trigger"
    except Exception as e:  # noqa: BLE001
        teclado["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    teclado["eventos"] = list(eventos)
    resultado["teclado"] = teclado
    print(f"teclado: {teclado}")

    # Grimstone v3 Dark / Light Theme toggle
    eventos.clear()
    tema = {"claro": False, "escuro": False}
    try:
        pg.click("#btn-toggle-theme")
        pg.wait_for_timeout(300)
        tema["claro"] = pg.evaluate('document.documentElement.dataset.tema === "claro"')
        pg.screenshot(path=str(SAIDA / "84-tema-claro.png"))
        pg.click("#btn-toggle-theme")
        pg.wait_for_timeout(300)
        tema["escuro"] = pg.evaluate("document.documentElement.dataset.tema === undefined")
    except Exception as e:  # noqa: BLE001
        tema["erro"] = f"{type(e).__name__}: {str(e)[:200]}"
    tema["eventos"] = list(eventos)
    resultado["tema"] = tema
    print(f"tema: claro {tema['claro']}, escuro {tema['escuro']}, {len(eventos)} eventos")

    if "--observatorio" in sys.argv:
        eventos.clear()
        pg.goto(f"{BASE}/grimstone/?port={PORTA}&token={TOKEN}")
        pg.wait_for_timeout(4000)
        pg.screenshot(path=str(SAIDA / "90-observatorio.png"))
        vistas, trocou = {}, {}
        for tecla, nome in (("1", "ceu"), ("2", "codigo"), ("3", "painel")):
            pg.keyboard.press(tecla)
            try:
                pg.wait_for_selector(f'.instrumento[data-vista="{nome}"][aria-pressed="true"]', timeout=5000)
                trocou[tecla] = True
            except Exception:
                trocou[tecla] = False
            pg.wait_for_timeout(2000)
            pg.screenshot(path=str(SAIDA / f"9{tecla}-observatorio-vista.png"))
            vistas[tecla] = texto_de_erro(pg, "body")
        resultado["observatorio"] = {"eventos": list(eventos), "erro_visivel": vistas, "trocou": trocou}
        print(f"observatorio: {len(eventos)} eventos; trocou de vista: {trocou}; texto de erro por vista: {vistas}")
        for ev in eventos[:8]:
            print(f"   {ev['tipo']}: {ev['texto']}")
    b.close()
(SAIDA / "resultado.json").write_text(json.dumps(resultado, indent=1, ensure_ascii=False), encoding="utf-8")
