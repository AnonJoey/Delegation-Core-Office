"""Accessibility guards for the classic Office dashboard (dashboard/src), read from the files it ships.

What each one keeps from coming back, measured in the browser on 23/12/2026 before the fix:
1. text that must be read drawn in the decoration gray (at most 2.94:1 on the dark theme and 2.52:1 on the light one);
2. form fields with no name but their placeholder (seven), or with none at all (the note editor);
3. the two status marks told apart by hue alone (1.29:1 between them on the dark theme,
   computed from the colour tokens);
4. dialogs that did not declare themselves, and a close button named only by a multiplication sign;
5. a vault tree in which every row was a tab stop and the arrow keys did nothing;
6. a card grid that asked for 420 px in a 402 px page;
7. a content column left with 202 px at the app's minimum window size, and dock handles only a mouse could move.

The behaviour itself (focus after a key press, Escape, the dock index) is walked in a real browser by
scripts/painel_e2e.py; these tests only read the source, so they run everywhere.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SRC = RAIZ / "dashboard" / "src"
HTML = (SRC / "index.html").read_text(encoding="utf-8")
JS = (SRC / "main.js").read_text(encoding="utf-8")
CSS = re.sub(r"/\*.*?\*/", "", (SRC / "styles.css").read_text(encoding="utf-8"), flags=re.S)

FUNDOS = ("fundo", "superficie", "superficie-2")
# Rules that may keep the decoration gray: ornament drawn after a heading, icons, a caret, and the two
# states that are dimmed on purpose (a step already done, a link whose target does not exist).
ENFEITE = (
    "::after", ".explorer .dir-caret", ".search-box", ".pane-state-icon", ".sb-icon",
    ".note-link-row.broken", ".processo-passo-nome.feito",
)


def _tokens(seletor: str) -> dict[str, str]:
    raiz = re.search(seletor + r"\s*\{(.*?)\}", CSS, re.S).group(1)
    return {nome: valor.strip() for nome, valor in re.findall(r"--([a-z0-9-]+):\s*([^;]+);", raiz)}


def _luminancia(cor: str) -> float:
    canais = [int(cor.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in canais]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contraste(a: str, b: str) -> float:
    x, y = _luminancia(a), _luminancia(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _regras() -> list[tuple[str, str]]:
    return [(" ".join(sel.split()), corpo) for sel, corpo in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)]


class _Campos(HTMLParser):
    """Collects every form field with what could name it, and the ids that <label for> points at."""

    def __init__(self) -> None:
        super().__init__()
        self.campos: list[dict] = []
        self.rotulados: set[str] = set()
        self.ids: set[str] = set()
        self.dentro_de_label = 0
        self.dialogos: list[dict] = []
        self.fechar: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "label":
            self.dentro_de_label += 1
            if a.get("for"):
                self.rotulados.add(a["for"])
        if tag in ("input", "select", "textarea") and a.get("type") != "hidden":
            self.campos.append({**a, "tag": tag, "em_label": self.dentro_de_label > 0})
        if a.get("role") == "dialog":
            self.dialogos.append(a)
        if "modal-close" in (a.get("class") or "").split():
            self.fechar.append(a)

    def handle_endtag(self, tag):
        if tag == "label" and self.dentro_de_label:
            self.dentro_de_label -= 1


def _pagina() -> _Campos:
    p = _Campos()
    p.feed(HTML)
    return p


def test_os_dois_cinzas_de_texto_passam_de_4_5_nos_tres_fundos_e_o_de_enfeite_nao():
    for seletor in (r":root", r':root\[data-tema="claro"\]'):
        t = _tokens(seletor)
        for fundo in FUNDOS:
            assert _contraste(t["tinta"], t[fundo]) >= 4.5, (seletor, "tinta", fundo)
            assert _contraste(t["apagado"], t[fundo]) >= 4.5, (seletor, "apagado", fundo)
            # The reason for the next test: this gray cannot carry text on any of the three.
            assert _contraste(t["sumido"], t[fundo]) < 3, (seletor, "sumido", fundo)


def test_texto_que_se_le_nao_usa_o_cinza_de_enfeite():
    fora = [sel for sel, corpo in _regras()
            if re.search(r"(?<![-\w])color:\s*var\(--(?:sumido|fg-dim)\)", corpo)
            and not all(any(e in parte for e in ENFEITE) for parte in sel.split(","))]
    assert fora == []
    marcador = next(corpo for sel, corpo in _regras() if sel == "::placeholder")
    assert "var(--apagado)" in marcador and re.search(r"opacity:\s*1\b", marcador)


def test_todo_campo_tem_nome_alem_do_texto_de_exemplo():
    p = _pagina()
    assert len(p.campos) > 25
    sem_nome = [c.get("id") or c.get("name") or c["tag"] for c in p.campos
                if not (c.get("aria-label") or c.get("aria-labelledby") or c.get("title")
                        or c["em_label"] or c.get("id") in p.rotulados)]
    assert sem_nome == []


def test_a_luz_do_estado_difere_pela_forma():
    regras = dict(_regras())
    assert re.search(r"background:\s*var\(--laranja\)", regras[".dot.ok"])
    for vazada in (".dot.bad", ".dot.off"):
        assert re.search(r"background:\s*transparent", regras[vazada]), vazada
        assert re.search(r"border:\s*\dpx solid var\(--", regras[vazada]), vazada
    assert regras[".dot.bad"] != regras[".dot.off"]
    # Agent mode runs without a local model: its three llama.cpp marks are neutral, never the fault mark.
    assert 'const semLlama = s.engine_mode === "agent";' in JS
    assert JS.count("semLlama)}") == 3


def test_as_janelas_se_declaram_como_dialogo_e_o_fechar_tem_nome():
    p = _pagina()
    # The two dialogs, plus the first-open screen, which covers the page and keeps Tab the same way.
    assert HTML.count('class="modal-backdrop"') == 2 and len(p.dialogos) == 3
    for d in p.dialogos:
        assert d.get("aria-modal") == "true" and d.get("aria-labelledby") in p.ids, d
    assert len(p.fechar) == 2 and all(b.get("aria-label") for b in p.fechar)
    # Every way out goes through closeModal, which is what hands the focus back.
    assert len(re.findall(r"modal\.hidden\s*=\s*(?:true|false)", JS)) == 2, "only openModal and closeModal set it"
    for ident in ("new-task-modal", "settings-modal"):
        assert JS.count(f'getElementById("{ident}")') == JS.count(f'const modal = document.getElementById("{ident}");') == 1, ident
    # Behind an open dialog the page does not answer its own shortcuts.
    assert JS.count("keyboardHolder()") == 3, "the definition and the two shortcut handlers"


def test_a_arvore_do_vault_tem_uma_parada_de_tab_e_responde_as_setas():
    i = JS.index("function explorerRows(")
    arvore = JS[i:JS.index("function toggleFolder(", i)]
    assert 'tabindex="0"' not in arvore and arvore.count('tabindex="-1"') == 3
    assert 'aria-expanded="${expandable ? expanded : ""}"' not in arvore, "aria-expanded must be absent, not empty"
    teclas = JS[JS.index("function onExplorerKeydown("):JS.index("function renderExplorer(")]
    for tecla in ("ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"):
        assert f'"{tecla}"' in teclas, tecla


def test_o_cartao_nao_pede_mais_largura_do_que_a_pagina_tem():
    grade = next(corpo for sel, corpo in _regras() if sel == ".vigia-grid")
    assert "minmax(min(420px, 100%), 1fr)" in grade


def test_a_coluna_de_conteudo_tem_piso_e_o_corte_da_janela_estreita_fecha_a_conta():
    def px(seletor, prop):
        corpo = next(c for s, c in _regras() if s == seletor and re.search(rf"(?<![-\w]){prop}:", c))
        return int(re.search(rf"(?<![-\w]){prop}:\s*(\d+)px", corpo).group(1))
    conteudo, faixa, alca = px(".main", "min-width"), px(".ribbon", "width"), px(".resizer", "width")
    navegador, grafo = px(".left-dock", "width"), px(".right-dock", "min-width")
    assert conteudo == 480
    corte = int(re.search(r'NARROW_WINDOW_QUERY = "\(max-width: (\d+)px\)"', JS).group(1))
    assert corte == faixa + navegador + 2 * alca + conteudo + grafo - 1, "under this width the three columns do not fit"
    janela = json.loads((RAIZ / "dashboard" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["app"]["windows"][0]
    assert janela["minWidth"] >= faixa + navegador + alca + conteudo, "at the app's minimum size, with the graph closed"


def test_as_divisorias_sao_separadores_com_valor_e_limites():
    for ident, painel in (("left-resizer", "left-dock"), ("right-resizer", "graph-pane")):
        tag = re.search(rf'<div class="resizer" id="{ident}"[^>]*>', HTML).group(0)
        for atributo in ('role="separator"', 'aria-orientation="vertical"', "aria-label=", 'tabindex="0"'):
            assert atributo in tag, (ident, atributo)
        limites = re.search(rf'resizer: "{ident}",\s*pane: "{painel}",.*?min: (\d+), max: (\d+)', JS)
        assert (f'aria-valuemin="{limites.group(1)}"' in tag) and (f'aria-valuemax="{limites.group(2)}"' in tag), ident


def test_controle_desligado_parece_desligado():
    regras = dict(_regras())
    assert "opacity" in regras["button:disabled"]
