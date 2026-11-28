"""A licenca do projeto e os avisos de terceiros: o que o README promete existe e bate com o que o pacote declara.

Ate 28/11/2026 o README mandava ler um arquivo `LICENSE` que nao existia.
"""
from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
#: SHA-256 de https://www.apache.org/licenses/LICENSE-2.0.txt, o texto oficial.
APACHE_2_0 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"


def test_a_licenca_e_o_texto_oficial_da_apache_2_0():
    assert hashlib.sha256((RAIZ / "LICENSE").read_bytes()).hexdigest() == APACHE_2_0


def test_o_pacote_declara_a_mesma_licenca_e_leva_os_arquivos():
    projeto = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert projeto["license"] == "Apache-2.0"
    for padrao in projeto["license-files"]:
        assert list(RAIZ.glob(padrao)), f"license-files aponta para {padrao}, que nao casa com nada"


def test_todo_arquivo_de_licenca_que_os_textos_citam_existe():
    for doc in (RAIZ / "README.md", RAIZ / "NOTICE", RAIZ / "THIRD_PARTY_LICENSES" / "README.md"):
        texto = doc.read_text(encoding="utf-8")
        for nome in set(re.findall(r"\b((?:[\w-]+-)?(?:LICENSE(?:-[\w.-]+)?|NOTICE))\b", texto)):
            nome = nome.rstrip(".")
            achou = (RAIZ / nome).is_file() or (RAIZ / "THIRD_PARTY_LICENSES" / nome).is_file()
            assert achou, f"{doc.name} cita {nome}, que nao existe"


def test_o_aviso_nomeia_cada_origem_do_arquivo_de_terceiros():
    aviso = (RAIZ / "NOTICE").read_text(encoding="utf-8")
    titulos = re.findall(r"(?m)^## ([\w-]+)", (RAIZ / "THIRD_PARTY_LICENSES" / "README.md").read_text(encoding="utf-8"))
    assert len(titulos) >= 4
    for nome in titulos:
        assert nome in aviso, f"NOTICE nao cita {nome}"
