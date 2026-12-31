"""Document conversion to Markdown with MarkItDown and optional ocrmypdf CLI fallback for scanned PDFs.

Until 17/11/2026 this pipeline also offered stub OCR, audio transcription, speech synthesis and
diagram generation that returned fixed text marked as SUCCESS. They were removed for v0.17.0 so
no tool presents invented content as a result. For scanned PDFs without embedded text, this
pipeline now reports NO_TEXT_EXTRACTED (instead of a false SUCCESS containing only the filename
heading) and optionally invokes the external `ocrmypdf` CLI when installed on PATH.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

from ...paginas_sem_texto import INICIO_DO_AVISO
from .documents.markdown_converter import MarkdownConverter
from .documents.ocrmypdf_cli import ocr_de_pdf


def _tem_texto_lido(md_text: str, file_path: str) -> bool:
    """Return True if converted markdown contains extracted content beyond the auto `# <stem>` heading."""
    linhas = (md_text or "").strip().splitlines()
    if linhas and linhas[0].strip() == f"# {Path(file_path).stem}":
        linhas = linhas[1:]
    # O aviso de pagina sem texto nao e texto lido: contado como tal, o PDF escaneado saia SUCCESS e sem OCR.
    return any(linha.strip() and not linha.startswith(INICIO_DO_AVISO) for linha in linhas)


class MultimodalPipeline:
    def __init__(self):
        self.converter = MarkdownConverter()

    def ingest_asset(self, file_path: str) -> Dict[str, Any]:
        """Convert one file to Markdown, falling back to `ocrmypdf` CLI for scanned PDFs."""
        if not os.path.exists(file_path):
            return {"status": "ERROR", "error": f"File not found: {file_path}"}
        conv = self.converter.convert_to_markdown(file_path)
        if conv.get("status") != "SUCCESS":
            return conv

        md_text = conv.get("markdown", "")
        ext = os.path.splitext(file_path)[1].lower()
        if _tem_texto_lido(md_text, file_path):
            return {
                "type": "document",
                "pipeline": "MarkItDown",
                "markdown": md_text,
                "status": "SUCCESS",
            }

        if ext == ".pdf":
            ocr_cli = ocr_de_pdf(file_path)
            if ocr_cli.get("status") == "SUCCESS" and ocr_cli.get("text"):
                md_ocr = f"# {Path(file_path).stem}\n\n{ocr_cli['text']}"
                return {
                    "type": "document",
                    "pipeline": "ocrmypdf CLI (--sidecar)",
                    "markdown": md_ocr,
                    "ocr": {"status": "SUCCESS", "engine": "ocrmypdf CLI", "ocrmypdf": ocr_cli},
                    "status": "SUCCESS",
                }
            return {
                "type": "document",
                "pipeline": "MarkItDown + ocrmypdf CLI",
                "markdown": md_text,
                "ocr": {"status": ocr_cli.get("status", "NO_TEXT"), "engine": "pypdf + ocrmypdf CLI", "ocrmypdf": ocr_cli},
                "status": "NO_TEXT_EXTRACTED",
            }

        return {
            "type": "document",
            "pipeline": "MarkItDown",
            "markdown": md_text,
            "status": "NO_TEXT_EXTRACTED",
        }
