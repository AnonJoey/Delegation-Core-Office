"""Tests for optional ocrmypdf CLI invocation on textless PDFs (cores/multimodal/documents/ocrmypdf_cli.py).

Uses a strict CLI stub mirroring OCRmyPDF's documented flags and exit codes so tests run
without requiring ocrmypdf installed in CI. A live test runs automatically when ocrmypdf is on PATH.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from delegation_core.cores.multimodal.documents import ocrmypdf_cli
from delegation_core.cores.multimodal.pipeline import MultimodalPipeline

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="CLI stub uses POSIX shebang")

DUBLE = r'''#!{python}
import argparse, json, os, sys
p = argparse.ArgumentParser(prog="ocrmypdf")
p.add_argument("input_file")
p.add_argument("output_file")
p.add_argument("-l", "--language")
p.add_argument("--output-type", choices=["auto", "pdfa", "pdf", "pdfa-1", "pdfa-2", "pdfa-3", "none"], default="auto")
p.add_argument("--sidecar", nargs="?", const="\0", default=None)
p.add_argument("-q", "--quiet", action="store_true")
p.add_argument("-s", "--skip-text", action="store_true")
a = p.parse_args()
with open(os.environ["DUBLE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
if a.output_type == "none" and a.output_file not in (os.devnull, "-"):
    sys.exit(1)
saida = int(os.environ.get("DUBLE_SAIDA", "0"))
if saida == 0 and a.sidecar not in (None, "\0", "-"):
    with open(a.sidecar, "w", encoding="utf-8") as fh:
        fh.write(os.environ.get("DUBLE_TEXTO", ""))
sys.exit(saida)
'''


@pytest.fixture
def duble(tmp_path, monkeypatch):
    import os

    pasta = tmp_path / "bin"
    pasta.mkdir()
    exe = pasta / "ocrmypdf"
    exe.write_text(DUBLE.replace("{python}", sys.executable), encoding="utf-8")
    exe.chmod(0o755)
    log = tmp_path / "chamadas.jsonl"
    monkeypatch.setenv("DUBLE_LOG", str(log))
    monkeypatch.setenv("PATH", str(pasta) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.delenv("DUBLE_SAIDA", raising=False)
    monkeypatch.delenv("DUBLE_TEXTO", raising=False)

    def chamadas():
        if not log.exists():
            return []
        return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]

    return exe, chamadas


def _pdf_sem_texto(caminho):
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    with open(caminho, "wb") as fh:
        w.write(fh)
    return str(caminho)


def _pdf_com_texto(caminho, texto="ola pagina"):
    conteudo = f"BT /F1 24 Tf 20 100 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    corpo = b"%PDF-1.4\n"
    deslocamentos = []
    for i, obj in enumerate(objetos, 1):
        deslocamentos.append(len(corpo))
        corpo += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(corpo)
    corpo += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    corpo += b"".join(b"%010d 00000 n \n" % d for d in deslocamentos)
    corpo += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    with open(caminho, "wb") as fh:
        fh.write(corpo)
    return str(caminho)


def test_o_duble_recusa_o_que_o_original_recusa(duble, tmp_path):
    exe, _ = duble
    pdf = _pdf_sem_texto(tmp_path / "a.pdf")

    def roda(*args):
        return subprocess.run([str(exe), *args], capture_output=True, check=False).returncode

    assert roda("--opcao-que-nao-existe", pdf, "-") == 2
    assert roda("--output-type", "xml", pdf, "-") == 2
    assert roda(pdf) == 2
    assert roda("--output-type", "none", pdf, str(tmp_path / "saida.pdf")) == 1
    assert roda(*ocrmypdf_cli.montar_comando("ocrmypdf", pdf, str(tmp_path / "s.txt"), "por")[1:]) == 0


def test_sem_ocrmypdf_no_path_o_pdf_diz_que_nao_rodou(tmp_path, monkeypatch):
    real_which = shutil.which
    monkeypatch.setattr(ocrmypdf_cli.shutil, "which", lambda name, *a, **kw: None if name == "ocrmypdf" else real_which(name, *a, **kw))
    doc = MultimodalPipeline().ingest_asset(_pdf_sem_texto(tmp_path / "escaneado.pdf"))
    assert doc["status"] == "NO_TEXT_EXTRACTED"
    om = doc["ocr"]["ocrmypdf"]
    assert (om["status"], om["ran"]) == ("NOT_INSTALLED", False)
    assert "not on PATH" in om["message"]


def test_pdf_sem_texto_passa_pelo_ocrmypdf_e_traz_o_sidecar(duble, tmp_path, monkeypatch):
    _, chamadas = duble
    monkeypatch.setenv("DUBLE_TEXTO", "pagina um\n\f[OCR skipped on page(s) 2]\fpagina tres\n")
    pdf = _pdf_sem_texto(tmp_path / "escaneado.pdf")
    doc = MultimodalPipeline().ingest_asset(pdf)
    assert doc["status"] == "SUCCESS"
    assert doc["pipeline"].startswith("ocrmypdf CLI")
    assert "pagina um\n\npagina tres" in doc["markdown"]
    assert (doc["ocr"]["ocrmypdf"]["status"], doc["ocr"]["ocrmypdf"]["exit_code"]) == ("SUCCESS", 0)
    (argv,) = chamadas()
    assert argv[:4] == ["--skip-text", "--output-type", "none", "--sidecar"]
    assert argv[5:] == ["-q", pdf, "-"]


@pytest.mark.parametrize("codigo,nome", [
    (6, "already_done_ocr"),
    (8, "encrypted_pdf"),
    (3, "missing_dependency"),
    (15, "other_error"),
])
def test_saida_do_ocrmypdf_diferente_de_zero_e_falha_com_o_nome(duble, tmp_path, monkeypatch, codigo, nome):
    monkeypatch.setenv("DUBLE_SAIDA", str(codigo))
    monkeypatch.setenv("DUBLE_TEXTO", "nao pode aparecer")
    doc = MultimodalPipeline().ingest_asset(_pdf_sem_texto(tmp_path / "a.pdf"))
    assert doc["status"] == "NO_TEXT_EXTRACTED"
    o = doc["ocr"]["ocrmypdf"]
    assert (o["status"], o["ran"], o["exit_code"], o["exit_name"]) == ("FAILED", True, codigo, nome)
    assert str(codigo) in o["message"] and nome in o["message"]


def test_saida_zero_so_com_pagina_pulada_nao_e_sucesso(duble, tmp_path, monkeypatch):
    monkeypatch.setenv("DUBLE_TEXTO", "[OCR skipped on page(s) 1-3]")
    doc = MultimodalPipeline().ingest_asset(_pdf_sem_texto(tmp_path / "a.pdf"))
    assert doc["status"] == "NO_TEXT_EXTRACTED"
    assert (doc["ocr"]["ocrmypdf"]["status"], doc["ocr"]["ocrmypdf"]["exit_code"]) == ("NO_TEXT", 0)


def test_pdf_que_ja_tem_texto_nao_chama_o_ocrmypdf(duble, tmp_path):
    _, chamadas = duble
    doc = MultimodalPipeline().ingest_asset(_pdf_com_texto(tmp_path / "texto.pdf"))
    assert doc["status"] == "SUCCESS" and "ola pagina" in doc["markdown"]
    assert chamadas() == [] and "ocr" not in doc


@pytest.mark.skipif(shutil.which("ocrmypdf") is None, reason="ocrmypdf is not installed on PATH")
def test_ocrmypdf_de_verdade_le_um_pdf_escaneado(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("L", (1400, 400), 255)
    ImageDraw.Draw(img).text((60, 120), "DELEGATION 4821", fill=0, font=ImageFont.load_default(size=96))
    pdf = tmp_path / "escaneado.pdf"
    img.save(pdf, "PDF", resolution=150)
    feito = ocrmypdf_cli.ocr_de_pdf(str(pdf), timeout_s=120)
    assert feito["status"] == "SUCCESS", feito
    assert "4821" in feito["text"]
