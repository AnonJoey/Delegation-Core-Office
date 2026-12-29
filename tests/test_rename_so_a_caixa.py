"""Renomear so a caixa do titulo, e titulos que sao nome de dispositivo do Windows (revisao de 25/12).

Num disco que nao distingue a caixa do nome (o padrao no macOS e no Windows), renomear "plano" para
"Plano" era recusado com "already exists": `dest.exists()` achava a propria nota. E `safe_filename`
deixava passar "CON", "NUL", "COM1" e os outros nomes de dispositivo, que no Windows nao sao arquivo comum.

O disco e sondado na pasta do teste, como em tests/test_doctor.py: o nome do sistema nao responde.
"""
from __future__ import annotations

import ntpath
import os

import pytest

from delegation_core import notewriter
from delegation_core.config import Config
from delegation_core.notes import safe_filename


class _VaultFalso:
    """So o que rename_note chama, e so metodo que o VaultManager real tem."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.apagadas = []

    def index_note(self, content, meta, **kw):
        return True

    def stamp_indexed(self, rel_paths):
        return len(rel_paths)

    def delete_notes(self, rel_paths):
        self.apagadas += list(rel_paths)
        return len(rel_paths)


def test_o_duble_so_expoe_metodos_que_o_VaultManager_real_tem():
    from delegation_core.vault import VaultManager

    for nome in dir(_VaultFalso):
        if not nome.startswith("_"):
            assert hasattr(VaultManager, nome), nome


def _caixa_e_significativa(base) -> bool:
    """Sonda o sistema de arquivos em vez de deduzir pelo nome do sistema (como em tests/test_doctor.py)."""
    sonda = base / "_SondaDeCaixa"
    sonda.mkdir()
    try:
        return not (base / "_sondadecaixa").exists()
    finally:
        sonda.rmdir()


@pytest.fixture
def vault(tmp_path):
    pasta = tmp_path / "vault" / "Reference"
    pasta.mkdir(parents=True)
    (pasta / "plano.md").write_text('---\ntitle: "plano"\n---\n\ncorpo\n', encoding="utf-8")
    (pasta / "cita.md").write_text("ver [[plano]]\n", encoding="utf-8")
    return _VaultFalso(Config(vault_path=str(tmp_path / "vault"), vault_folders=["Reference"]))


def _nomes(vault):
    return sorted(os.listdir(vault.cfg.vault / "Reference"))


# ---------------------------------------------------------------- so a caixa

def test_renomear_so_a_caixa_em_disco_que_nao_distingue(vault):
    if _caixa_e_significativa(vault.cfg.vault):
        pytest.skip("este disco distingue a caixa: Plano.md e plano.md sao dois arquivos")
    r = notewriter.rename_note(vault, "Reference/plano.md", "Plano")
    assert r.get("status") == "ok", r
    assert r["path"] == "Reference/Plano.md" and r["links_rewritten"] == 1
    assert _nomes(vault) == ["Plano.md", "cita.md"], "a pasta lista o nome com a caixa nova, e nada mais"
    pasta = vault.cfg.vault / "Reference"
    assert 'title: "Plano"' in (pasta / "Plano.md").read_text(encoding="utf-8")
    assert (pasta / "cita.md").read_text(encoding="utf-8") == "ver [[Plano]]\n"
    assert vault.apagadas == ["Reference/plano.md"]


def test_em_disco_que_nao_distingue_outra_nota_continua_recusada(vault):
    if _caixa_e_significativa(vault.cfg.vault):
        pytest.skip("este disco distingue a caixa")
    (vault.cfg.vault / "Reference" / "outra.md").write_text("outra nota\n", encoding="utf-8")
    r = notewriter.rename_note(vault, "Reference/plano.md", "OUTRA")
    assert "already exists" in r["error"]
    assert _nomes(vault) == ["cita.md", "outra.md", "plano.md"]


def test_em_disco_que_distingue_o_nome_ocupado_continua_recusado(vault):
    if not _caixa_e_significativa(vault.cfg.vault):
        pytest.skip("este disco nao distingue a caixa: nao cabem plano.md e Plano.md na mesma pasta")
    pasta = vault.cfg.vault / "Reference"
    (pasta / "Plano.md").write_text("outra nota\n", encoding="utf-8")
    r = notewriter.rename_note(vault, "Reference/plano.md", "Plano")
    assert "already exists" in r["error"]
    assert (pasta / "Plano.md").read_text(encoding="utf-8") == "outra nota\n"
    assert 'title: "plano"' in (pasta / "plano.md").read_text(encoding="utf-8")


def test_dois_nomes_do_mesmo_arquivo_nao_passam_por_renomeacao_de_caixa(vault):
    """Hard link: `samefile` diz que e o mesmo arquivo, mas a pasta lista o nome novo, que ja tem dono."""
    if not _caixa_e_significativa(vault.cfg.vault):
        pytest.skip("este disco nao distingue a caixa")
    pasta = vault.cfg.vault / "Reference"
    try:
        os.link(pasta / "plano.md", pasta / "Plano.md")
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("sem hard link nesta maquina")
    r = notewriter.rename_note(vault, "Reference/plano.md", "Plano")
    assert "already exists" in r["error"]
    assert _nomes(vault) == ["Plano.md", "cita.md", "plano.md"]


def test_segundo_passo_que_falha_devolve_a_nota_ao_nome_de_antes(tmp_path, monkeypatch):
    from pathlib import Path

    src = tmp_path / "plano.md"
    src.write_text("corpo\n", encoding="utf-8")
    de_verdade = Path.rename
    chamadas = []

    def falha_na_segunda(self, alvo):
        chamadas.append(Path(alvo).name)
        if len(chamadas) == 2:
            raise OSError("nao deu")
        return de_verdade(self, alvo)

    monkeypatch.setattr(Path, "rename", falha_na_segunda)
    with pytest.raises(OSError, match="nao deu"):
        notewriter._renomear_em_dois_passos(src, tmp_path / "Plano-novo.md")
    monkeypatch.undo()
    assert [p.name for p in tmp_path.iterdir() if p.suffix in (".md", ".tmp")] == ["plano.md"]
    assert chamadas[0].startswith(".") and chamadas[0].endswith(".tmp"), "o nome do meio nao tem cara de nota"


# ---------------------------------------------------------------- nomes de dispositivo do Windows

RESERVADOS = (["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
              + [f"COM{i}" for i in range(1, 10)] + [f"LPT{i}" for i in range(1, 10)])


@pytest.mark.parametrize("nome", RESERVADOS)
def test_safe_filename_nao_devolve_nome_de_dispositivo(nome):
    for titulo in (nome, nome.lower(), nome.capitalize(), f"{nome} ", f"{nome}.backup", f"{nome.lower()}.tar.gz"):
        stem = safe_filename(titulo)
        cabeca = stem.split(".", 1)[0].rstrip(" ").upper()
        assert cabeca != nome, f"safe_filename({titulo!r}) devolveu {stem!r}"
        assert cabeca == nome + "_", "o nome fica reconhecivel: so ganha o sublinhado"


@pytest.mark.skipif(not hasattr(ntpath, "isreserved"), reason="ntpath.isreserved existe a partir do Python 3.13")
@pytest.mark.parametrize("nome", RESERVADOS)
def test_o_arquivo_da_nota_nao_e_reservado_pela_regra_do_proprio_python(nome):
    """O juiz e `ntpath.isreserved`, a regra do Windows como a biblioteca padrao a escreve, e roda em qualquer sistema."""
    for titulo in (nome, nome.lower(), f"{nome}.backup"):
        assert ntpath.isreserved(f"{titulo}.md"), "premissa: sem a correcao o nome seria reservado"
        assert not ntpath.isreserved(f"{safe_filename(titulo)}.md")


@pytest.mark.parametrize("titulo", ["plano", "Console", "CONTRATO", "nulo", "COM10", "LPT", "com", "auxiliar",
                                    "2026-12-29 CON", "relatorio.CON"])
def test_titulo_comum_fica_como_estava(titulo):
    assert safe_filename(titulo) == titulo


def test_rename_para_nome_de_dispositivo_nao_cria_arquivo_reservado(vault):
    r = notewriter.rename_note(vault, "Reference/plano.md", "nul")
    assert r.get("status") == "ok", r
    assert r["path"] == "Reference/nul_.md"
    assert "nul_.md" in _nomes(vault) and "nul.md" not in _nomes(vault)
