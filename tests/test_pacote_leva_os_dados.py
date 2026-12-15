"""Todo arquivo de dados de src/delegation_core tem que estar no package-data do pyproject.

Relatorio de um Mac de 15/12/2026: `update --check` acusava `versoes_entregues_docs.json`, o `update` rodava
inteiro com OK e o aviso continuava, porque o pip nunca copiou o arquivo. Cada sessao via o aviso, rodava o
update e reiniciava o daemon.
"""

import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PACOTE = RAIZ / "src" / "delegation_core"


def _levados_pelo_package_data() -> set[Path]:
    dados = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    saida = set()
    for pacote, padroes in dados["tool"]["setuptools"]["package-data"].items():
        base = RAIZ / "src" / Path(*pacote.split("."))
        for padrao in padroes:
            saida.update(base.glob(padrao))
    return saida


def test_nenhum_arquivo_de_dados_fica_fora_do_pacote():
    dados = {f for f in PACOTE.rglob("*")
             if f.is_file() and f.suffix not in (".py", ".pyc") and "__pycache__" not in f.parts}
    assert dados, "a busca nao achou nada: o teste nao esta olhando o pacote"
    fora = sorted(f.relative_to(PACOTE).as_posix() for f in dados - _levados_pelo_package_data())
    assert fora == [], f"o pip nao copia e o `update --check` vai acusar para sempre: {fora}"
