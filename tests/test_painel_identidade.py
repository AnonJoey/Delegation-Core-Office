"""Grimstone Solutions v3 visual identity guards for the Office dashboard (dashboard/src and Tauri icons).

Prevents silent regressions:
1. external font requests (Google Fonts or any http/https URL in index.html or styles.css);
2. dark or light palette drift between styles.css and grimstone/observatorio.css;
3. unbundled font weights causing synthetic bold or system font fallback;
4. non-zero border-radius, gradients, blur filters, or rgba() transparency;
5. em-dash (U+2014) or en-dash (U+2013) in visible UI text or CSS;
6. regression of Tauri app icons back to the legacy blue emblem.
"""
from __future__ import annotations

import re
from pathlib import Path

from delegation_core import dashboard_api

RAIZ = Path(__file__).resolve().parents[1]
SRC = RAIZ / "dashboard" / "src"
OBSERVATORIO = SRC / "grimstone"
ICONS = RAIZ / "dashboard" / "src-tauri" / "icons"
TOKENS_ESCURO = (
    "fundo", "superficie", "superficie-2", "linha", "tinta", "apagado", "sumido", "laranja", "perigo",
    "titulo", "texto", "mono",
)
TOKENS_CLARO = (
    "fundo", "superficie", "superficie-2", "linha", "tinta", "apagado", "sumido", "perigo",
)


def _css() -> str:
    return re.sub(r"/\*.*?\*/", "", (SRC / "styles.css").read_text(encoding="utf-8"), flags=re.S)


def _tokens(css: str, seletor: str = r":root") -> dict[str, str]:
    raiz = re.search(seletor + r"\s*\{(.*?)\}", css, re.S).group(1)
    return {nome: valor.strip() for nome, valor in re.findall(r"--([a-z0-9-]+):\s*([^;]+);", raiz)}


def test_o_painel_nao_pede_fonte_a_rede_e_carrega_as_embutidas_antes_do_estilo():
    html = (SRC / "index.html").read_text(encoding="utf-8")
    de_fora = [u for u in re.findall(r"https?://[^\s\"'`)<>]+", html) if not u.startswith("http://www.w3.org/")]
    assert de_fora == []
    folhas = re.findall(r'<link rel="stylesheet" href="([^"]+)"', html)
    assert folhas == ["grimstone/fontes/fontes.css", "styles.css"]
    assert "@import" not in _css() and "http" not in _css()


def test_a_lapide_do_cabecalho_existe_e_sai_pela_porta_do_painel():
    html = (SRC / "index.html").read_text(encoding="utf-8")
    marca = re.search(r'<div class="brand-icon">\s*<img src="([^"]+)"', html).group(1)
    assert marca.startswith("grimstone/") and (SRC / marca).is_file()
    assert marca.endswith(dashboard_api._Handler._SUFIXOS_DO_OBSERVATORIO)


def test_a_paleta_do_painel_e_a_do_observatorio():
    painel = _tokens(_css(), r":root")
    observatorio = _tokens((OBSERVATORIO / "observatorio.css").read_text(encoding="utf-8"), r":root")
    for nome in TOKENS_ESCURO:
        assert painel[nome] == observatorio[nome], nome


def test_a_paleta_clara_do_painel_e_a_do_observatorio():
    obs_css = re.sub(r"/\*.*?\*/", "", (OBSERVATORIO / "observatorio.css").read_text(encoding="utf-8"), flags=re.S)
    painel = _tokens(_css(), r':root\[data-tema="claro"\]')
    observatorio = _tokens(obs_css, r':root\[data-tema="claro"\]')
    for nome in TOKENS_CLARO:
        assert painel[nome] == observatorio[nome], nome
    # Light mode enforces WCAG AA contrast: black ink on white, never orange text on white.
    assert painel["laranja-texto"] == "#0b0b0b"


def test_todo_peso_que_o_painel_pede_existe_na_fonte_embutida():
    faixas: dict[str, list[tuple[int, int]]] = {}
    fontes = (OBSERVATORIO / "fontes" / "fontes.css").read_text(encoding="utf-8")
    for corpo in re.findall(r"@font-face\s*\{(.*?)\}", fontes, re.S):
        familia = re.search(r'font-family:\s*"([^"]+)"', corpo).group(1)
        pesos = [int(n) for n in re.search(r"font-weight:\s*([\d ]+);", corpo).group(1).split()]
        faixas.setdefault(familia, []).append((pesos[0], pesos[-1]))
    familias = {"titulo": "Saira", "texto": "IBM Plex Sans", "mono": "IBM Plex Mono"}
    pedidos = re.findall(r"font:\s*(\d{3})\s[^;]*var\(--(titulo|texto|mono)\)", _css())
    assert len(pedidos) > 50
    for peso, var in pedidos:
        assert any(a <= int(peso) <= b for a, b in faixas[familias[var]]), f"{familias[var]} {peso} nao esta embutida"


def test_sem_canto_redondo_gradiente_desfoque_nem_rgba():
    css = _css()
    raios = re.findall(r"border-radius:\s*([^;]+);", css)
    assert raios and all(r.strip() == "0" for r in raios), sorted(set(raios))
    assert not re.search(r"gradient\(|blur\(|rgba\(", css, re.I)
    js = (SRC / "main.js").read_text(encoding="utf-8")
    assert "rgba(" not in js
    inteiro = (SRC / "styles.css").read_text(encoding="utf-8")
    assert chr(0x2014) not in inteiro and chr(0x2013) not in inteiro, "travessao em styles.css"


def test_texto_que_a_tela_mostra_sem_travessao():
    proibidos = (chr(0x2014), chr(0x2013))
    achados = []
    for nome in ("main.js",):
        for n, linha in enumerate((SRC / nome).read_text(encoding="utf-8").splitlines(), 1):
            if linha.strip().startswith(("//", "*", "/*")):
                continue
            if any(c in linha for c in proibidos):
                achados.append(f"{nome}:{n}: {linha.strip()[:90]}")
    for arq in [SRC / "index.html", *sorted((SRC / "grimstone").glob("*.js")), *sorted((SRC / "grimstone").glob("*.html"))]:
        texto = arq.read_text(encoding="utf-8")
        if any(c in texto for c in proibidos):
            achados.append(str(arq.relative_to(SRC)))
    assert not achados, "travessao em texto do painel:\n" + "\n".join(achados)


def _ler_png_rgba(caminho: Path) -> list[tuple[int, int, int, int]]:
    """Decode an 8-bit RGBA PNG using only Python stdlib (supports all 5 PNG scanline filters)."""
    import struct
    import zlib

    dados = caminho.read_bytes()
    assert dados[:8] == b"\x89PNG\r\n\x1a\n", f"{caminho.name} is not a valid PNG"
    pos = 8
    largura = altura = 0
    idat = bytearray()
    while pos < len(dados):
        tam, tipo = struct.unpack(">I4s", dados[pos:pos + 8])
        corpo = dados[pos + 8:pos + 8 + tam]
        pos += 12 + tam
        if tipo == b"IHDR":
            largura, altura, bits, cor = struct.unpack(">IIBB", corpo[:10])
            assert bits == 8 and cor == 6, (caminho.name, bits, cor)
        elif tipo == b"IDAT":
            idat.extend(corpo)
        elif tipo == b"IEND":
            break
    bruto = zlib.decompress(bytes(idat))
    stride = largura * 4
    prev = bytearray(stride)
    pixels: list[tuple[int, int, int, int]] = []
    idx = 0
    for _ in range(altura):
        filtro = bruto[idx]
        idx += 1
        row = bytearray(bruto[idx:idx + stride])
        idx += stride
        for x in range(stride):
            a = row[x - 4] if x >= 4 else 0
            b = prev[x]
            c = prev[x - 4] if x >= 4 else 0
            if filtro == 1:
                row[x] = (row[x] + a) & 0xFF
            elif filtro == 2:
                row[x] = (row[x] + b) & 0xFF
            elif filtro == 3:
                row[x] = (row[x] + ((a + b) >> 1)) & 0xFF
            elif filtro == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                row[x] = (row[x] + pr) & 0xFF
        prev = row
        for x in range(0, stride, 4):
            pixels.append((row[x], row[x + 1], row[x + 2], row[x + 3]))
    return pixels


def test_icones_do_tauri_sao_da_identidade_grimstone():
    """Verify the Tauri app icons are monochrome Grimstone tombstone assets (not the legacy blue icon)."""
    for nome in ("icon.png", "128x128.png", "32x32.png"):
        pixels = _ler_png_rgba(ICONS / nome)
        transparentes = sum(1 for _, _, _, a in pixels if a == 0)
        azuis = sum(1 for r, g, b, a in pixels if a > 50 and b - r > 40)
        pretos = sum(1 for r, g, b, a in pixels if a > 200 and r < 20 and g < 20 and b < 20)
        brancos = sum(1 for r, g, b, a in pixels if a > 200 and r > 220 and g > 220 and b > 220)
        assert transparentes > 0, f"{nome} should have transparent corners"
        assert azuis == 0, f"{nome} contains legacy blue pixels ({azuis})"
        assert pretos > 0 and brancos > 0, f"{nome} missing tombstone black fill or white star/outline"
