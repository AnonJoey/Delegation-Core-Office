"""
ocrmypdf_cli.py: run a PDF through the `ocrmypdf` CLI when present on PATH and read the
recognized text back from `--sidecar`.

Without the program on PATH, returns `NOT_INSTALLED` without inventing text; a non-zero exit
returns `FAILED` with exit code and name; exit 0 with an empty sidecar returns `NO_TEXT`. Only
`SUCCESS` carries extracted text.

OCRmyPDF is MPL-2.0; this module contains no OCRmyPDF source code, only a subprocess invocation
of its documented CLI interface (`--skip-text`, `--output-type none`, `--sidecar`, `-q`, `-l`).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

from delegation_core.procs import sem_janela

#: OCRmyPDF ExitCode values (src/ocrmypdf/exceptions.py).
CODIGOS_DE_SAIDA: Dict[int, str] = {
    0: "ok",
    1: "bad_args",
    2: "input_file",
    3: "missing_dependency",
    4: "invalid_output_pdf",
    5: "file_access_error",
    6: "already_done_ocr",
    7: "child_process_error",
    8: "encrypted_pdf",
    9: "invalid_config",
    10: "pdfa_conversion_failed",
    15: "other_error",
    130: "ctrl_c",
}

TIMEOUT_S = 180
_PAGINA_PULADA = re.compile(r"\[OCR skipped on page\(s\) [0-9]+(?:-[0-9]+)?\]")


def montar_comando(binario: str, pdf: str, sidecar: str, idioma: Optional[str] = None) -> List[str]:
    """Build the ocrmypdf command: `--skip-text` preserves existing text pages; `--output-type none` with `-` writes only the sidecar."""
    comando = [binario, "--skip-text", "--output-type", "none", "--sidecar", sidecar, "-q"]
    if idioma:
        comando += ["-l", idioma]
    return comando + [pdf, "-"]


def limpar_sidecar(bruto: str) -> str:
    """Strip skipped-page markers and join form-feed separated pages with blank lines."""
    paginas = (_PAGINA_PULADA.sub("", p).strip() for p in bruto.split("\f"))
    return "\n\n".join(p for p in paginas if p)


def _resposta(status: str, rodou: bool, mensagem: str, **extra: Any) -> Dict[str, Any]:
    feito = {"status": status, "ran": rodou, "text": "", "exit_code": None, "exit_name": None, "message": mensagem}
    feito.update(extra)
    return feito


def ocr_de_pdf(pdf: str, *, idioma: Optional[str] = None, timeout_s: float = TIMEOUT_S) -> Dict[str, Any]:
    binario = shutil.which("ocrmypdf")
    if not binario:
        return _resposta("NOT_INSTALLED", False, "ocrmypdf is not on PATH; PDF was not run through OCR")
    with tempfile.TemporaryDirectory(prefix="dc-ocrmypdf-") as pasta:
        sidecar = os.path.join(pasta, "texto.txt")
        comando = montar_comando(binario, pdf, sidecar, idioma)
        try:
            proc = subprocess.run(
                comando, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_s, check=False, **sem_janela(),
            )
        except subprocess.TimeoutExpired:
            return _resposta("TIMEOUT", True, f"ocrmypdf exceeded {timeout_s:g} s and was stopped")
        except OSError as exc:
            return _resposta("ERROR", False, f"ocrmypdf could not start: {exc}")
        nome = CODIGOS_DE_SAIDA.get(proc.returncode, "unknown")
        if proc.returncode != 0:
            return _resposta(
                "FAILED", True,
                f"ocrmypdf exited with {proc.returncode} ({nome})",
                exit_code=proc.returncode, exit_name=nome, stderr=(proc.stderr or "")[-2000:],
            )
        bruto = ""
        if os.path.exists(sidecar):
            with open(sidecar, encoding="utf-8", errors="replace") as fh:
                bruto = fh.read()
        texto = limpar_sidecar(bruto)
        if not texto:
            return _resposta("NO_TEXT", True, "ocrmypdf exited 0 with an empty sidecar",
                             exit_code=0, exit_name=nome)
        return _resposta("SUCCESS", True, "text from ocrmypdf sidecar", text=texto, exit_code=0, exit_name=nome)
