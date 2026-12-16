"""Prompt sanitizer: detects AI writing cliches, humanizer patterns, bloat comments, and secrets."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from . import humanizer

AI_SLOP_MARKERS = [
    r"\bdelve\b",
    r"\btapestry\b",
    r"\bleverage\b",
    r"\bgame-changer\b",
    r"\btestament\b",
    r"\bseamlessly\b",
    r"\brobust\b",
    r"\bharnessing\b",
    r"\bpivotal\b",
    r"\bfoster\b",
    r"\bmoreover\b",
    r"\bfurthermore\b",
    r"\bin summary\b",
    r"\bit is important to note\b",
    r"\bbeacon\b",
    r"\bunlocking\b",
    r"\bempower\b",
    r"\bparadigm\b",
    r"\brevolutionary\b",
    r"\bcutting-edge\b",
]

ADHD_PREAMBLES = [
    r"^(?:Certainly!|Sure!|Here is the|I'd be happy to help with that\.)[ \t]*",
]

BLOAT_CODE_PATTERNS = [
    r"// Initialize [a-zA-Z0-9_]+",
    r"// Function to [a-zA-Z0-9_]+",
    r"# Initialize [a-zA-Z0-9_]+",
    r"# Function to [a-zA-Z0-9_]+",
]

_SLOP_PATTERNS = [re.compile(p, re.IGNORECASE) for p in AI_SLOP_MARKERS]
_PREAMBLE_PATTERNS = [re.compile(p, re.IGNORECASE) for p in ADHD_PREAMBLES]
_BLOAT_PATTERNS = [re.compile(p, re.IGNORECASE) for p in BLOAT_CODE_PATTERNS]
_COMBINED_SLOP_RE = re.compile("|".join(f"(?:{p})" for p in AI_SLOP_MARKERS), re.IGNORECASE)
_COMBINED_PREAMBLE_RE = re.compile("|".join(f"(?:{p})" for p in ADHD_PREAMBLES), re.IGNORECASE)
_COMBINED_BLOAT_RE = re.compile("|".join(f"(?:{p})" for p in BLOAT_CODE_PATTERNS), re.IGNORECASE)
_SPACE_COLLAPSE_RE = re.compile(r"(?<=\S)[ \t]{2,}")
_BLANK_LINE_RE = re.compile(r"(?m)^[ \t]+$")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def _marcas_do_humanizer(raw: str, vaos_dos_cliches: List[Tuple[int, int]]) -> Tuple[List[Dict[str, Any]], int]:
    """Return humanizer pattern matches and how many count as violations.

    Counts every match except those overlapping an already counted AI_SLOP_MARKERS span and those
    marked `fraco_sozinho` when the text has no other signal (no other section and no cliche).
    """
    marcas = humanizer.marcar(raw)
    secoes = {m.secao for m in marcas}
    contam = 0
    for m in marcas:
        if any(a < m.fim and m.inicio < b for a, b in vaos_dos_cliches):
            continue
        if m.fraco_sozinho and not (secoes - {m.secao} or vaos_dos_cliches):
            continue
        contam += 1
    vistas, lista = set(), []
    for m in marcas:
        chave = (m.secao, m.trecho.lower())
        if chave not in vistas:
            vistas.add(chave)
            lista.append({"secao": m.secao, "padrao": m.padrao, "trecho": m.trecho, "fraco_sozinho": m.fraco_sozinho})
    return lista, contam


class PromptSanitizer:
    def __init__(self):
        self.slop_patterns = _SLOP_PATTERNS
        self.preamble_patterns = _PREAMBLE_PATTERNS
        self.bloat_patterns = _BLOAT_PATTERNS
        self._combined_slop_re = _COMBINED_SLOP_RE
        self._combined_preamble_re = _COMBINED_PREAMBLE_RE
        self._combined_bloat_re = _COMBINED_BLOAT_RE

    def audit(self, text: str) -> Dict[str, Any]:
        raw = text or ""
        cliches = list(self._combined_slop_re.finditer(raw))
        detected = [m.group(0) for m in cliches]
        bloat_detected = self._combined_bloat_re.findall(raw)
        marcas, contam = _marcas_do_humanizer(raw, [m.span() for m in cliches])

        secret_types: Dict[str, int] = {}
        try:
            from delegation_core.segredos.padroes import achar

            secret_types = achar(raw)
        except Exception:
            pass

        secret_hits = sum(secret_types.values())
        total_violations = len(detected) + len(bloat_detected) + secret_hits + contam
        score = max(0.0, 1.0 - (total_violations * 0.1))

        return {
            "score": round(score, 2),
            "is_clean": total_violations == 0,
            "total_violations": total_violations,
            "slop_detected": list(set(detected)),
            "bloat_comments_detected": list(set(bloat_detected)),
            "humanizer": marcas,
            "secret_hits": secret_hits,
            "secret_types": secret_types,
        }

    def purify(self, text: str) -> str:
        res = self._combined_preamble_re.sub("", text or "")
        res = self._combined_slop_re.sub("", res)
        res = self._combined_bloat_re.sub("", res)
        try:
            from delegation_core.segredos.padroes import redigir

            res, _ = redigir(res)
        except Exception:
            pass
        res = _SPACE_COLLAPSE_RE.sub(" ", res)
        res = _BLANK_LINE_RE.sub("", res)
        res = _MULTI_NEWLINE_RE.sub("\n\n", res)
        return res.strip()
