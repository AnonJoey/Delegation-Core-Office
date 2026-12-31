"""Escrita de nota que falha no meio nao pode deixar a nota cortada (revisao de 25/12).

Os escritores de nota usavam `Path.write_text`, que abre em modo "w" (trunca) e so depois escreve. Uma
falha no meio deixava o arquivo truncado e sem o texto de antes. `notes.gravar_nota` escreve num
temporario na mesma pasta e troca.

A falha e posta de tres jeitos, nenhum dependente de relogio ou de carga: texto que nao codifica em
utf-8 (a escrita levanta depois de o modo "w" ja ter truncado), a troca que levanta, e, so em Linux,
o limite de tamanho de arquivo do processo (a reproducao de referencia do defeito).
"""
from __future__ import annotations

import ast
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from delegation_core import restaurar_nota
from delegation_core import arquivos_json, notes
from delegation_core.config import Config

SRC = Path(__file__).resolve().parent.parent / "src" / "delegation_core"
NAO_CODIFICA = "texto com meio par substituto \udc80"


class _VaultFalso:
    """So o que os escritores chamam, e so metodo que o VaultManager real tem."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.indexadas = []

    def index_note(self, content, meta, **kw):
        self.indexadas.append(meta["path"])
        return True

    def stamp_indexed(self, rel_paths):
        return len(rel_paths)

    def search(self, *a, **k):
        return []


def test_o_duble_so_expoe_metodos_que_o_VaultManager_real_tem():
    from delegation_core.vault import VaultManager

    for nome in dir(_VaultFalso):
        if not nome.startswith("_"):
            assert hasattr(VaultManager, nome), nome


@pytest.fixture
def pasta(tmp_path):
    p = tmp_path / "vault" / "Decisions"
    p.mkdir(parents=True)
    return p


@pytest.fixture
def nota(pasta):
    n = pasta / "plano.md"
    n.write_text("# Plano\n\ntexto de antes\n", encoding="utf-8")
    return n


@pytest.fixture
def troca_que_falha(monkeypatch):
    def falha(origem, alvo):
        raise OSError("disco cheio")

    monkeypatch.setattr(arquivos_json, "substituir", falha)


def _so_a_nota(pasta):
    return sorted(p.name for p in pasta.iterdir())


# ---------------------------------------------------------------- o helper

def test_escrita_que_falha_deixa_a_nota_inteira(nota):
    with pytest.raises(UnicodeEncodeError):
        notes.gravar_nota(nota, NAO_CODIFICA)
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
    assert _so_a_nota(nota.parent) == ["plano.md"], "sem sobra do temporario"


def test_troca_que_falha_deixa_a_nota_inteira(nota, troca_que_falha):
    with pytest.raises(OSError, match="disco cheio"):
        notes.gravar_nota(nota, "texto novo")
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
    assert _so_a_nota(nota.parent) == ["plano.md"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="limite de tamanho de arquivo medido so em Linux")
def test_limite_de_tamanho_no_meio_da_escrita_deixa_a_nota_inteira(pasta):
    """A reproducao de referencia: 10.000 bytes sobre 10.000, com RLIMIT_FSIZE de 4096 num filho."""
    alvo = pasta / "grande.md"
    alvo.write_bytes(b"O" * 10_000)
    filho = (
        "import resource, signal, sys\n"
        "from pathlib import Path\n"
        "from delegation_core import notes\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))\n"
        "try:\n"
        "    notes.gravar_nota(Path(sys.argv[1]), 'N' * 10_000)\n"
        "except OSError as e:\n"
        "    sys.exit(27 if e.errno == 27 else 1)\n"
        "sys.exit(0)\n"
    )
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run([sys.executable, "-c", filho, str(alvo)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 27, (r.returncode, r.stderr[-500:])
    assert alvo.read_bytes() == b"O" * 10_000
    assert _so_a_nota(pasta) == ["grande.md"]


def test_grava_os_mesmos_bytes_que_write_text(nota):
    texto = "# Titulo\n\nlinha com acento: ação\r\noutra linha\n"
    irma = nota.with_name("irma.md")
    irma.write_text(texto, encoding="utf-8")
    notes.gravar_nota(nota, texto)
    assert nota.read_bytes() == irma.read_bytes()


def test_nota_que_nao_existe_e_criada_como_write_text_criaria(pasta):
    nova, irma = pasta / "nova.md", pasta / "irma.md"
    irma.write_text("texto\n", encoding="utf-8")
    notes.gravar_nota(nova, "texto\n")
    assert nova.read_bytes() == irma.read_bytes()
    assert stat.S_IMODE(nova.stat().st_mode) == stat.S_IMODE(irma.stat().st_mode)


def test_nota_nova_que_falha_ao_escrever_nao_fica_pela_metade(pasta):
    with pytest.raises(UnicodeEncodeError):
        notes.gravar_nota(pasta / "nova.md", NAO_CODIFICA)
    assert _so_a_nota(pasta) == []


@pytest.mark.skipif(os.name == "nt", reason="modo de permissao POSIX")
def test_o_modo_de_permissao_da_nota_fica(nota):
    for modo in (0o640, 0o600, 0o664):
        os.chmod(nota, modo)
        notes.gravar_nota(nota, f"texto com modo {modo:o}\n")
        assert stat.S_IMODE(nota.stat().st_mode) == modo
        assert nota.read_text(encoding="utf-8") == f"texto com modo {modo:o}\n"


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="o Python so expoe atributos estendidos no Linux")
def test_as_etiquetas_da_nota_ficam(nota):
    try:
        os.setxattr(nota, "user.xdg.tags", b"cliente,urgente")
    except OSError:
        pytest.skip("sistema de arquivos sem atributos estendidos")
    notes.gravar_nota(nota, "texto novo\n")
    assert nota.read_text(encoding="utf-8") == "texto novo\n"
    assert os.getxattr(nota, "user.xdg.tags") == b"cliente,urgente"


@pytest.mark.skipif(os.name == "nt", reason="dono e grupo sao do POSIX")
def test_nota_de_outro_dono_e_gravada_no_lugar(nota, monkeypatch):
    """A troca daria ao arquivo o dono deste processo: segue a escrita direta, no mesmo inode."""
    real, inode = os.stat, os.stat(nota).st_ino

    def outro_dono(p, *a, **k):
        r = real(p, *a, **k)
        if str(p).endswith(".tmp"):
            campos = list(r)
            campos[4] += 1
            return os.stat_result(campos)
        return r
    monkeypatch.setattr(notes.os, "stat", outro_dono)
    notes.gravar_nota(nota, "texto novo\n")
    monkeypatch.undo()
    assert nota.read_text(encoding="utf-8") == "texto novo\n" and os.stat(nota).st_ino == inode
    assert not list(nota.parent.glob(".nota-*"))


@pytest.mark.skipif(sys.platform != "darwin", reason="copyfile(3) e do macOS")
def test_as_etiquetas_da_nota_ficam_no_macos(nota):
    subprocess.run(["xattr", "-w", "com.example.etiqueta", "urgente", str(nota)], check=True)
    notes.gravar_nota(nota, "texto novo\n")
    assert nota.read_text(encoding="utf-8") == "texto novo\n"
    r = subprocess.run(["xattr", "-p", "com.example.etiqueta", str(nota)], capture_output=True, text=True)
    assert r.stdout.strip() == "urgente", r.stderr


def test_atalho_simbolico_continua_atalho(nota, tmp_path):
    fora = tmp_path / "fora"
    fora.mkdir()
    real = fora / "real.md"
    real.write_text("texto de antes\n", encoding="utf-8")
    atalho = nota.with_name("atalho.md")
    try:
        atalho.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("sem atalho simbolico nesta maquina")
    notes.gravar_nota(atalho, "texto novo\n")
    assert atalho.is_symlink()
    assert real.read_text(encoding="utf-8") == "texto novo\n"
    assert _so_a_nota(fora) == ["real.md"]


def test_nota_com_dois_nomes_no_disco_continua_uma_so(nota):
    outro = nota.with_name("outro-nome.md")
    try:
        os.link(nota, outro)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("sem hard link nesta maquina")
    notes.gravar_nota(nota, "texto novo\n")
    assert outro.read_text(encoding="utf-8") == "texto novo\n"
    assert nota.stat().st_nlink == 2


@pytest.mark.skipif(os.name == "nt", reason="modo de permissao POSIX")
def test_pasta_sem_permissao_de_criar_arquivo_ainda_grava(nota):
    if os.geteuid() == 0:
        pytest.skip("root cria arquivo em qualquer pasta")
    os.chmod(nota.parent, 0o555)
    try:
        notes.gravar_nota(nota, "texto novo\n")
    finally:
        os.chmod(nota.parent, 0o755)
    assert nota.read_text(encoding="utf-8") == "texto novo\n"


@pytest.mark.skipif(os.name == "nt", reason="modo de permissao POSIX")
def test_nota_somente_leitura_continua_recusando_a_escrita(nota):
    """A troca pede permissao na pasta, nao no arquivo: sem a guarda, a nota protegida seria reescrita."""
    if os.geteuid() == 0:
        pytest.skip("root grava em arquivo somente leitura")
    os.chmod(nota, 0o444)
    try:
        with pytest.raises(PermissionError):
            notes.gravar_nota(nota, "texto novo\n")
        assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
        assert stat.S_IMODE(nota.stat().st_mode) == 0o444
    finally:
        os.chmod(nota, 0o644)
    assert _so_a_nota(nota.parent) == ["plano.md"]


def test_troca_negada_cai_na_escrita_direta(nota, monkeypatch):
    """Troca recusada com PermissionError (destino aberto no Windows, segundo `arquivos_json.substituir`):
    a nota e gravada como era antes do helper, e o temporario sai."""
    def negada(origem, alvo):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(arquivos_json, "substituir", negada)
    notes.gravar_nota(nota, "texto novo\n")
    assert nota.read_text(encoding="utf-8") == "texto novo\n"
    assert _so_a_nota(nota.parent) == ["plano.md"]


def test_o_temporario_nao_e_visto_como_nota(nota, monkeypatch):
    """No instante da troca o temporario esta na pasta: nenhum `*.md` pode casar com ele."""
    de_verdade = arquivos_json.substituir
    visto = {}

    def espia(origem, alvo):
        visto["nomes"] = sorted(p.name for p in nota.parent.iterdir())
        visto["md"] = sorted(p.name for p in nota.parent.parent.rglob("*.md"))
        de_verdade(origem, alvo)

    monkeypatch.setattr(arquivos_json, "substituir", espia)
    notes.gravar_nota(nota, "texto novo\n")
    assert visto["md"] == ["plano.md"]
    (tmp,) = [n for n in visto["nomes"] if n != "plano.md"]
    assert tmp.startswith(".") and tmp.endswith(".tmp")
    assert _so_a_nota(nota.parent) == ["plano.md"]


# ---------------------------------------------------------------- os escritores passam pelo helper

@pytest.fixture
def vault(nota, monkeypatch):
    return _VaultFalso(Config(vault_path=str(nota.parent.parent), vault_folders=["Decisions"]))


def test_save_note_que_falha_deixa_a_nota_inteira(vault, nota, troca_que_falha):
    from delegation_core import notewriter

    r = notewriter.save_note(vault, "Decisions/plano.md", "texto novo")
    assert "Write failed" in r["error"]
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
    assert vault.indexadas == []


def test_rename_note_que_falha_deixa_as_notas_inteiras(vault, nota, troca_que_falha):
    from delegation_core import notewriter

    cita = nota.with_name("cita.md")
    cita.write_text("ver [[plano]]\n", encoding="utf-8")
    r = notewriter.rename_note(vault, "Decisions/plano.md", "Plano novo")
    assert "rolled back" in r["error"]
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
    assert cita.read_text(encoding="utf-8") == "ver [[plano]]\n"


def test_backlink_que_falha_deixa_a_nota_inteira(vault, nota, troca_que_falha):
    from delegation_core import linker

    assert linker.inject_backlinks(vault, "outra-nota", ["Decisions/plano.md"]) == 0
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"


def test_links_entre_irmas_que_falham_deixam_as_notas_inteiras(vault, nota, troca_que_falha):
    from delegation_core import splitter

    irma = nota.with_name("irma.md")
    irma.write_text("# Irma\n", encoding="utf-8")
    assert splitter.inject_sibling_links(vault, ["Decisions/plano.md", "Decisions/irma.md"], vault.cfg) == 0
    assert nota.read_text(encoding="utf-8") == "# Plano\n\ntexto de antes\n"
    assert irma.read_text(encoding="utf-8") == "# Irma\n"


def test_merge_que_falha_deixa_a_nota_inteira(vault, nota, troca_que_falha):
    from delegation_core import merger

    antes = "o conselho aprovou o plano de trinta dias e a fase dois comeca em janeiro\n" * 3
    nota.write_text(antes, encoding="utf-8")
    hits = [{"path": "Decisions/plano.md", "title": "plano", "similarity": 0.99, "folder": "Decisions"}]
    with pytest.raises(OSError, match="disco cheio"):
        merger.try_merge(vault, hits, antes, antes + "mais uma linha\n", "Decisions", "ata.txt", "2026-12-29")
    assert nota.read_text(encoding="utf-8") == antes


def test_restaurar_nota_apagada_recria_o_arquivo(vault, nota, monkeypatch):
    """O caminho de `restaurar` para nota que saiu do disco: o arquivo nasce com o texto guardado."""
    from delegation_core import historico_vault

    class _Historico:
        def texto(self, rel, n):
            return "texto guardado\n"

        def versoes(self, rel, limite=0):
            return []

        def registrar(self, *a, **k):
            return None

    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: _Historico())
    r = restaurar_nota.restaurar(vault, "Decisions/apagada.md", 1)
    assert r.get("recreated") is True, r
    assert nota.with_name("apagada.md").read_text(encoding="utf-8") == "texto guardado\n"


# ---------------------------------------------------------------- portao: nenhum write_text de nota volta

#: Modulos que gravam nota. `notes.py` fica fora: e onde o helper mora.
ESCRITORES = ["notewriter.py", "linker.py", "historico_vault.py", "organizer.py", "merger.py", "splitter.py",
              "session.py", "digestao_vault.py", "vault.py", "boletim.py", "sonho_vault.py",
              "repair.py"]


def _write_text_que_nao_e_json(arquivo: Path) -> list[int]:
    """Linhas com `x.write_text(...)` cujo primeiro argumento nao e `json.dumps(...)` (estado, nao nota)."""
    achados = []
    for n in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "write_text"):
            continue
        a = n.args[0] if n.args else None
        e_json = (isinstance(a, ast.Call) and isinstance(a.func, ast.Attribute) and a.func.attr == "dumps"
                  and isinstance(a.func.value, ast.Name) and a.func.value.id == "json")
        if not e_json:
            achados.append(n.lineno)
    return achados


@pytest.mark.parametrize("modulo", ESCRITORES)
def test_escritor_de_nota_nao_usa_write_text(modulo):
    achados = _write_text_que_nao_e_json(SRC / modulo)
    assert not achados, (f"{modulo}:{achados} grava com write_text, que trunca antes de escrever: "
                         "use notes.gravar_nota (nota que existe) ou notes.criar_nota (nota nova)")


def test_o_portao_pega_um_write_text_de_nota(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import json\n"
                 "def a(p, t):\n"
                 "    p.write_text(t, encoding='utf-8')\n"
                 "def b(p, d):\n"
                 "    p.write_text(json.dumps(d), encoding='utf-8')\n", encoding="utf-8")
    assert _write_text_que_nao_e_json(f) == [3]
