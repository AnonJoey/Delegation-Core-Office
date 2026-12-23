"""Walk every screen of the Office dashboard against a real daemon and record errors.

Usage: python painel_e2e.py <panel port> <token> <output dir> [--observatorio] [--csp=<policy>]
Requires Playwright and its Chromium binary. Not an app runtime dependency: runs in a separate
Python via tests/test_painel_e2e_navegador.py when DC_E2E_PYTHON is set.

Checks every classic dashboard tab (buttons with data-tab), interactive workflows (Tasks CRUD,
Skills Sanitizer humanizer patterns, Documents scanned-PDF ocrmypdf status, Telemetry Pruner
and Self-Hosted Reference Catalog, keyboard and focus in the vault tree, the dock index, the dialogs
and the dock handles, the app window sizes, Dark/Light Grimstone v3 theme toggle), and Observatory views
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
PASTA_LONGA = "Sessions"  # has to hold more notes than one page of the list (200); the test's fixture fills it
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

    # Keyboard, focus and window sizes. Each step stands alone: one that breaks is reported by name and the
    # others still run.
    eventos.clear()
    teclado = {}

    def passo_do_teclado(nome, fazer):
        try:
            teclado[nome] = fazer()
        except Exception as e:  # noqa: BLE001
            teclado[nome] = False
            teclado.setdefault("erros", {})[nome] = f"{type(e).__name__}: {str(e)[:200]}"

    def aberta(pasta):
        return pg.evaluate("""f => {
            const r = [...document.querySelectorAll('#explorer .dir-row')].find((x) => x.dataset.folder === f);
            return r ? r.getAttribute('aria-expanded') : null;
        }""", pasta)

    def paradas():
        return pg.locator('#explorer [tabindex="0"]').count()

    def largura(seletor):
        return pg.evaluate("s => Math.round(document.querySelector(s).getBoundingClientRect().width)", seletor)

    def uma_parada_de_tab():
        pg.click('button[data-tab="notes"]')
        pg.wait_for_selector("#explorer .dir-row", timeout=10000)
        return paradas() == 1

    def foco_fica_na_pasta():
        pasta = pg.locator("#explorer .dir-row").first
        nome, antes = pasta.get_attribute("data-folder"), pasta.get_attribute("aria-expanded")
        pasta.focus()
        pg.keyboard.press("Enter")
        mudou = espera(lambda: aberta(nome) not in (antes, None))
        return mudou and pg.evaluate("document.activeElement?.dataset?.folder ?? null") == nome

    def setas_movem():
        pasta = pg.locator("#explorer .dir-row").first
        nome = pasta.get_attribute("data-folder")
        pasta.focus()
        if aberta(nome) == "false":
            pg.keyboard.press("ArrowRight")
        pg.wait_for_selector("#explorer .note-row", timeout=10000)
        pg.keyboard.press("ArrowDown")
        desceu = pg.evaluate("(f) => { const a = document.activeElement;"
                             " return !!a.closest('#explorer') && a.dataset.folder !== f; }", nome)
        pg.keyboard.press("ArrowLeft")
        return desceu and pg.evaluate("document.activeElement?.dataset?.folder ?? null") == nome and paradas() == 1

    def carregar_mais_nao_arrasta_a_lista():
        # The sample folder has more notes than one page of the list (200), see the test's fixture.
        pasta = pg.locator(f'#explorer .dir-row[data-folder="{PASTA_LONGA}"]')
        pasta.focus()
        if aberta(PASTA_LONGA) == "false":
            pg.keyboard.press("ArrowRight")
        pg.wait_for_selector("#explorer [data-more]", timeout=10000)
        pg.focus("#explorer [data-more]")
        rolagem = "document.getElementById('explorer').scrollTop"
        linhas = pg.locator("#explorer .note-row").count()
        antes = pg.evaluate(rolagem)
        pg.keyboard.press("Enter")
        carregou = espera(lambda: pg.locator("#explorer .note-row").count() > linhas)
        teclado["carregar_mais_rolou_px"] = round(abs(pg.evaluate(rolagem) - antes))
        numa_nota = pg.evaluate("!!document.activeElement?.matches('#explorer .note-row')")
        return carregou and antes > 1000 and teclado["carregar_mais_rolou_px"] < 100 and numa_nota

    marcada = """() => [...document.querySelectorAll('#dock-indice.active .dock-indice-item')]
        .findIndex((b) => b.getAttribute('aria-current') === 'true')"""

    def indice_marca_a_secao():
        pg.click('button[data-tab="vigia"]')
        itens = pg.locator("#dock-indice.active .dock-indice-item")
        itens.first.wait_for(timeout=5000)
        ultimo = itens.count() - 1
        itens.last.click()
        pg.wait_for_timeout(1200)  # the smooth scroll runs its course; the mark must outlive it
        no_clique = pg.evaluate(marcada) == ultimo
        pg.hover("#tab-vigia .vigia-card >> nth=-1")
        pg.mouse.wheel(0, -20000)
        no_topo = espera(lambda: pg.evaluate(marcada) == 0)
        teclado["indice_do_vigia"] = ultimo + 1
        return no_clique and no_topo

    def logs_sem_coluna():
        pg.click('button[data-tab="logs"]')
        sumiu = espera(lambda: pg.evaluate("getComputedStyle(document.getElementById('left-dock')).display === 'none'"))
        pg.click('button[data-tab="notes"]')
        return sumiu

    def dialogo_prende_e_devolve_o_foco():
        pg.focus("#btn-settings-trigger")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#settings-modal:not([hidden])", timeout=5000)
        dentro = "document.getElementById('settings-modal').contains(document.activeElement)"
        entrou = pg.evaluate(dentro)
        pg.keyboard.press("Shift+Tab")
        ficou = pg.evaluate(dentro)
        pg.keyboard.press("Control+2")
        aba_atras = pg.evaluate("document.querySelector('button[data-tab].active').dataset.tab")
        pg.keyboard.press("Escape")
        fechou = espera(lambda: pg.evaluate("document.getElementById('settings-modal').hidden"))
        voltou = pg.evaluate("document.activeElement?.id ?? null") == "btn-settings-trigger"
        teclado["dialogo"] = {"entrou": entrou, "ficou": ficou, "aba_atras": aba_atras, "fechou": fechou, "voltou": voltou}
        return entrou and ficou and aba_atras == "notes" and fechou and voltou

    def primeira_abertura_prende_o_tab():
        # Shown by hand: this daemon has a vault, so the screen never opens by itself here.
        pg.evaluate("document.getElementById('primeira-abertura').hidden = false")
        try:
            pg.focus("#primeira-abertura-pasta")
            passos = []
            for _ in range(3):
                pg.keyboard.press("Tab")
                passos.append(pg.evaluate("document.getElementById('primeira-abertura').contains(document.activeElement)"))
            pg.keyboard.press("Escape")
            return all(passos) and pg.evaluate("!document.getElementById('primeira-abertura').hidden")
        finally:
            pg.evaluate("document.getElementById('primeira-abertura').hidden = true")

    def divisoria_responde_as_setas():
        antes = largura("#left-dock")
        pg.focus("#left-resizer")
        pg.keyboard.press("ArrowRight")
        depois, valor = largura("#left-dock"), pg.get_attribute("#left-resizer", "aria-valuenow")
        pg.keyboard.press("ArrowLeft")
        return depois == antes + 16 and valor == str(depois) and largura("#left-dock") == antes

    def divisoria_segue_o_ponteiro():
        caixa = pg.locator("#left-resizer").bounding_box()
        x, y = caixa["x"] + 2, caixa["y"] + 200
        pg.mouse.move(x, y)
        pg.mouse.down()
        pg.mouse.move(x + 40, y, steps=4)
        pg.mouse.up()
        novo = pg.locator("#left-resizer").bounding_box()["x"]
        teclado["divisoria_longe_do_ponteiro_px"] = round(abs(novo - (x + 40)))
        pg.mouse.move(novo + 2, y)
        pg.mouse.down()
        pg.mouse.move(caixa["x"], y, steps=4)
        pg.mouse.up()
        return teclado["divisoria_longe_do_ponteiro_px"] <= 3

    def conteudo_tem_piso_na_janela_do_app():
        # The sizes of tauri.conf.json: the window opens at 1100x750 and goes down to 900x600.
        medidas = {}
        try:
            for w, h in ((1100, 750), (900, 600)):
                pg.set_viewport_size({"width": w, "height": h})
                pg.wait_for_timeout(300)
                medidas[str(w)] = {"conteudo": largura(".main"), "grafo": largura("#graph-pane"),
                                   "sobra": pg.evaluate("document.documentElement.scrollWidth - innerWidth")}
        finally:
            pg.set_viewport_size({"width": 1500, "height": 1000})
            pg.wait_for_timeout(300)
        teclado["larguras"] = medidas
        return (all(m["conteudo"] >= 480 and m["sobra"] == 0 for m in medidas.values())
                and medidas["1100"]["grafo"] >= 220 and medidas["900"]["grafo"] == 0 and largura("#graph-pane") == 380)

    for passo_t in (uma_parada_de_tab, foco_fica_na_pasta, setas_movem, carregar_mais_nao_arrasta_a_lista,
                    indice_marca_a_secao, logs_sem_coluna, dialogo_prende_e_devolve_o_foco,
                    primeira_abertura_prende_o_tab, divisoria_responde_as_setas, divisoria_segue_o_ponteiro,
                    conteudo_tem_piso_na_janela_do_app):
        passo_do_teclado(passo_t.__name__, passo_t)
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
