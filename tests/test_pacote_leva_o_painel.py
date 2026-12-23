"""As telas do painel (dashboard/src) vao dentro do pacote que o pip instala.

Medido em 23/12/2026, com o pacote do master instalado num venv: `GET /index.html` respondia 404, porque o
daemon so procurava as telas em `<checkout>/dashboard/src`. A suite inteira passava: todo teste do painel le do
checkout. Aqui o build roda de verdade, numa copia, e o resultado e servido por HTTP.
"""

import os
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from delegation_core import dashboard_api, installer
from delegation_core.servidor_http import ServidorHTTP

RAIZ = Path(__file__).resolve().parents[1]
TELAS = RAIZ / "dashboard" / "src"


def _arquivos(base: Path) -> dict[str, bytes]:
    return {f.relative_to(base).as_posix(): f.read_bytes() for f in base.rglob("*")
            if f.is_file() and f.name != ".DS_Store"}


def _setup(copia: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "setup.py", "--quiet", *args], cwd=copia,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})


@pytest.fixture(scope="module")
def copia(tmp_path_factory):
    """O que o build precisa, fora do checkout: o setuptools escreve egg-info e build/ onde roda."""
    base = tmp_path_factory.mktemp("pacote") / "co"
    ignorar = shutil.ignore_patterns("__pycache__", "*.egg-info", ".DS_Store")
    shutil.copytree(RAIZ / "src", base / "src", ignore=ignorar)
    shutil.copytree(TELAS, base / "dashboard" / "src", ignore=ignorar)
    shutil.copytree(RAIZ / "THIRD_PARTY_LICENSES", base / "THIRD_PARTY_LICENSES")
    for nome in ("pyproject.toml", "setup.py", "MANIFEST.in", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(RAIZ / nome, base / nome)
    # Sobra de um build anterior: o setuptools reaproveita a pasta de saida.
    velha = base / "saida" / "delegation_core" / "painel_web" / "tela_apagada.js"
    velha.parent.mkdir(parents=True)
    velha.write_text("// a fonte nao tem mais este arquivo\n", encoding="utf-8")
    # O Finder cria um em cada pasta que mostra: nao pode ir para o pacote.
    (base / "dashboard" / "src" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    p = _setup(base, "build_py", "--build-lib", "saida")
    assert p.returncode == 0, p.stderr[-3000:]
    return base


@pytest.fixture(scope="module")
def pacote(copia, tmp_path_factory):
    """O pacote montado, longe da fonte: em `copia/saida/` o caminho antigo (`../../dashboard/src`) existe, e o
    teste passava com o defeito de volta (visto ao repor o defeito, 23/12/2026)."""
    site = tmp_path_factory.mktemp("venv") / "lib" / "site-packages" / "delegation_core"
    shutil.copytree(copia / "saida" / "delegation_core", site)
    assert not (site.parent.parent / "dashboard").exists()
    return site


def test_o_pacote_leva_todas_as_telas_e_so_elas(pacote):
    assert _arquivos(pacote / "painel_web") == _arquivos(TELAS)
    assert not list(pacote.rglob(".DS_Store"))


def test_o_sdist_leva_as_telas(copia, tmp_path):
    p = _setup(copia, "sdist", "--formats=gztar", "--dist-dir", str(tmp_path))
    assert p.returncode == 0, p.stderr[-3000:]
    with tarfile.open(next(tmp_path.glob("*.tar.gz"))) as t:
        nomes = {n.split("/dashboard/src/", 1)[1] for n in t.getnames() if "/dashboard/src/" in n}
    assert set(_arquivos(TELAS)) <= nomes


def test_o_daemon_instalado_serve_o_painel(pacote, monkeypatch):
    """O caso medido: pagina, script, estilo e Observatorio, com o codigo em qualquer lugar fora do checkout."""
    monkeypatch.setattr(dashboard_api, "__file__", str(pacote / "dashboard_api.py"))
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for rota, arquivo in {"/": "index.html", "/index.html": "index.html", "/main.js": "main.js",
                              "/styles.css": "styles.css", "/grimstone/": "grimstone/index.html",
                              "/grimstone/dados/demo.json": "grimstone/dados/demo.json"}.items():
            with urllib.request.urlopen(base + rota, timeout=10) as r:
                assert r.read() == (TELAS / arquivo).read_bytes(), rota
        # A pasta das telas agora e vizinha do codigo: nada fora dela pode sair.
        for fuga in ("/grimstone/../../versoes_entregues_docs.json", "/grimstone/../main.js", "/painel_web/index.html"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + fuga, timeout=10)
            assert e.value.code in (401, 404), fuga
    finally:
        srv.shutdown()
        srv.server_close()


def test_no_checkout_as_telas_vem_de_dashboard_src():
    assert dashboard_api.pasta_das_telas() == TELAS


def test_update_check_compara_as_telas(copia, pacote):
    """Recem-instalado nao difere; tela velha no pacote aparece (sem isto o `--check` diria "up to date")."""
    assert installer.instalado_difere_da_fonte(copia, pacote) == []
    tela = pacote / "painel_web" / "main.js"
    certo = tela.read_bytes()
    try:
        tela.write_bytes(b"// versao antiga\n")
        assert installer.instalado_difere_da_fonte(copia, pacote) == ["painel_web/main.js"]
    finally:
        tela.write_bytes(certo)


def test_ds_store_do_finder_nao_conta_como_diferenca(copia, pacote):
    """O setup.py nao o copia, entao contado ele apareceria no `--check` para sempre."""
    assert (copia / "dashboard" / "src" / ".DS_Store").is_file()
    assert installer.instalado_difere_da_fonte(copia, pacote) == []


def test_pacote_de_antes_das_telas_aparece_como_diferente(copia, pacote, tmp_path):
    antigo = tmp_path / "delegation_core"
    shutil.copytree(pacote, antigo, ignore=shutil.ignore_patterns("painel_web"))
    assert "painel_web/index.html" in installer.instalado_difere_da_fonte(copia, antigo)


def test_build_sem_as_telas_falha_em_vez_de_sair_sem_painel(copia, tmp_path):
    sem = tmp_path / "co"
    shutil.copytree(copia, sem, ignore=shutil.ignore_patterns("dashboard", "saida"))
    p = _setup(sem, "build_py", "--build-lib", "saida")
    assert p.returncode != 0 and "dashboard files not found" in p.stderr
