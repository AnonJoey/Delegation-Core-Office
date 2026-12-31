"""rename_note: the one operation that can corrupt the link graph silently.

A stem is a note's link identity, so renaming without repointing every
`[[stem]]` aimed at it breaks them all — and nothing reports the break until
someone clicks. It happened during this project's own work: a note renamed by
hand left two links dangling and they were only found days later by an audit.
The most-referenced note in the real vault has 33 inbound links, so the blast
radius is real but bounded.

71 links in that vault carry a `#section` or `|display` part, which is why the
rewriter matches the target alone rather than replacing whole links.
"""

import pytest

from delegation_core import notewriter
from delegation_core.config import Config
from delegation_core.vault import safe_filename


class FakeVault:
    def __init__(self, cfg):
        self.cfg = cfg
        self.indexed = []
        self.deleted = []
        self.ordem = []   # (operacao, caminho, reaproveitar_de), na ordem em que vieram

    def index_note(self, content, meta, reaproveitar_de=""):
        self.indexed.append(meta["path"])
        self.ordem.append(("index", meta["path"], reaproveitar_de))

    def delete_notes(self, rel_paths):
        self.deleted.extend(rel_paths)
        self.ordem.extend(("delete", p, "") for p in rel_paths)
        return len(rel_paths)

    def search(self, text, limit=5):
        return []


@pytest.fixture
def vault(tmp_path):
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Reference", "Decisions"])
    ref = tmp_path / "Reference"
    ref.mkdir(parents=True)
    (tmp_path / "Decisions").mkdir()
    (ref / "2026-08-01-old name.md").write_text(
        '---\ntitle: "old name"\n---\n\nbody\n', encoding="utf-8")
    (ref / "plain.md").write_text("Points at [[2026-08-01-old name]].\n", encoding="utf-8")
    (ref / "fancy.md").write_text(
        "See [[2026-08-01-old name|the old one]] and "
        "[[2026-08-01-old name#Summary]].\n", encoding="utf-8")
    (tmp_path / "Decisions" / "unrelated.md").write_text(
        "Links [[plain]] only.\n", encoding="utf-8")
    return FakeVault(cfg)


def _read(vault, rel):
    return (vault.cfg.vault / rel).read_text(encoding="utf-8")


def test_rename_moves_the_file_and_keeps_the_date_prefix(vault):
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert result["status"] == "ok"
    assert result["path"] == f"Reference/2026-08-01-{safe_filename('new name')}.md"
    assert not (vault.cfg.vault / "Reference/2026-08-01-old name.md").exists()


def test_rename_repoints_a_plain_link(vault):
    notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert "[[2026-08-01-new name]]" in _read(vault, "Reference/plain.md")


def test_rename_preserves_display_text_and_section_anchors(vault):
    """Replacing whole links would discard these; 71 links in the real vault
    carry one."""
    notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    fancy = _read(vault, "Reference/fancy.md")
    assert "[[2026-08-01-new name|the old one]]" in fancy
    assert "[[2026-08-01-new name#Summary]]" in fancy


def test_rename_leaves_unrelated_links_alone(vault):
    notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert _read(vault, "Decisions/unrelated.md") == "Links [[plain]] only.\n"


def test_rename_updates_the_frontmatter_title(vault):
    """The displayed name must not disagree with the filename."""
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert 'title: "new name"' in _read(vault, result["path"])


def test_rename_reindexes_the_new_path_and_drops_the_old(vault):
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert vault.deleted == ["Reference/2026-08-01-old name.md"]
    assert result["path"] in vault.indexed
    # referrers are reindexed too, or search keeps serving their old bodies
    assert "Reference/plain.md" in vault.indexed
    assert "Reference/fancy.md" in vault.indexed


def test_rename_reports_what_it_touched(vault):
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert result["links_rewritten"] == 2
    assert set(result["referrers"]) == {"Reference/plain.md", "Reference/fancy.md"}


def test_rename_refuses_to_overwrite_an_existing_note(vault):
    (vault.cfg.vault / "Reference" / "2026-08-01-taken.md").write_text("x", encoding="utf-8")
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "taken")
    assert "error" in result
    assert (vault.cfg.vault / "Reference/2026-08-01-old name.md").exists()


def test_rename_refuses_a_no_op(vault):
    assert "error" in notewriter.rename_note(
        vault, "Reference/2026-08-01-old name.md", "old name")


def test_rename_requires_a_title(vault):
    assert "error" in notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "  ")


def test_rename_refuses_a_path_outside_the_vault(vault):
    assert "error" in notewriter.rename_note(vault, "../../etc/passwd", "x")


def test_rename_rolls_back_when_a_write_fails(vault, monkeypatch):
    """A half-renamed vault must not be a reachable state."""
    # rename_note writes through notes.gravar_nota (temporary file and replace) since 29/12/2026; the
    # failure used to be injected on Path.write_text, which rename_note no longer calls.
    real_write = notewriter.gravar_nota
    calls = {"n": 0}

    def flaky(dest, texto):
        calls["n"] += 1
        if calls["n"] == 2:                 # first referrer
            raise OSError("disk full")
        return real_write(dest, texto)

    monkeypatch.setattr(notewriter, "gravar_nota", flaky)
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")

    assert "error" in result
    monkeypatch.undo()
    # original file still in place, and the note it touched first is restored
    assert (vault.cfg.vault / "Reference/2026-08-01-old name.md").exists()
    assert 'title: "old name"' in _read(vault, "Reference/2026-08-01-old name.md")


def test_rename_matches_a_stem_that_carries_a_trailing_space(tmp_path):
    """The old safe_filename left a trailing space on truncated stems: five notes
    in the real vault are named "…for the .md" and 85 links spell the target with
    that space. Comparing a stripped link target against an unstripped stem
    matched none of them."""
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Reference"])
    ref = tmp_path / "Reference"
    ref.mkdir(parents=True)
    (ref / "2026-07-24-truncated stem .md").write_text(
        '---\ntitle: "The full untruncated title"\n---\n\nbody\n', encoding="utf-8")
    (ref / "referrer.md").write_text(
        "See [[2026-07-24-truncated stem ]] and [[2026-07-24-truncated stem |label]].\n",
        encoding="utf-8")

    vault = FakeVault(cfg)
    result = notewriter.rename_note(
        vault, "Reference/2026-07-24-truncated stem .md", "truncated stem", retitle=False)

    assert result["status"] == "ok"
    assert result["links_rewritten"] == 1
    body = (tmp_path / "Reference" / "referrer.md").read_text(encoding="utf-8")
    assert "[[2026-07-24-truncated stem]]" in body
    assert "[[2026-07-24-truncated stem|label]]" in body


def test_rename_with_retitle_false_leaves_the_real_title_alone(tmp_path):
    """Repairing a filename must not drag the title down to the truncated form."""
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Reference"])
    ref = tmp_path / "Reference"
    ref.mkdir(parents=True)
    (ref / "2026-07-24-short stem .md").write_text(
        '---\ntitle: "A much longer real title that the filename truncated"\n---\n\nx\n',
        encoding="utf-8")

    result = notewriter.rename_note(
        FakeVault(cfg), "Reference/2026-07-24-short stem .md", "short stem", retitle=False)

    text = (tmp_path / result["path"]).read_text(encoding="utf-8")
    assert 'title: "A much longer real title that the filename truncated"' in text


def test_rename_nao_cai_por_causa_de_uma_nota_que_nao_e_utf8(vault):
    """Em 2026-11-04 `vault_rename_note` falhou com "'utf-8' codec can't decode byte 0x92" porque dez notas do
    vault (rascunhos em Windows-1252) nao decodificam, e a varredura de links so tolerava OSError: uma nota
    ruim bloqueava toda renomeacao. Ela fica de fora da varredura, intacta, e o resultado diz qual."""
    ruim = vault.cfg.vault / "Reference" / "rascunho-cp1252.md"
    ruim.write_bytes("Não ’ [[2026-08-01-old name]]\n".encode("cp1252", errors="replace"))
    antes = ruim.read_bytes()
    result = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert result["status"] == "ok", result
    assert ruim.read_bytes() == antes, "reescreveu (e corrompeu) a nota que nao decodifica"
    assert result["skipped_unreadable"] == ["Reference/rascunho-cp1252.md"]
    assert set(result["referrers"]) == {"Reference/plain.md", "Reference/fancy.md"}


# ---------------------------------------------------------------- link escrito com a pasta (11/12/2026)
# O vault do servidor do delegation-core-agents tinha 39.156 links com a pasta no alvo apontando para nota que existe (208
# alvos distintos). O rename so reapontava o link sem pasta e deixava esses quebrados.

def _com_pasta(vault, texto):
    (vault.cfg.vault / "Decisions" / "com-pasta.md").write_text(texto, encoding="utf-8")


def test_rename_repoints_a_link_written_with_the_folder(vault):
    _com_pasta(vault, "a [[Reference/2026-08-01-old name]] b [[Reference/2026-08-01-old name#Summary|o resumo]]\n")
    r = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    texto = _read(vault, "Decisions/com-pasta.md")
    assert "[[Reference/2026-08-01-new name]]" in texto
    assert "[[Reference/2026-08-01-new name#Summary|o resumo]]" in texto
    assert "old name" not in texto
    assert "Decisions/com-pasta.md" in r["referrers"]


def test_rename_keeps_the_folder_spelling_and_the_md_suffix(vault):
    _com_pasta(vault, "a [[reference/2026-08-01-Old Name.md]] b\n")
    notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert "[[reference/2026-08-01-new name.md]]" in _read(vault, "Decisions/com-pasta.md")


def test_rename_leaves_the_same_stem_in_another_folder_alone(vault):
    _com_pasta(vault, "a [[Decisions/2026-08-01-old name]] b [[Outra/Reference/2026-08-01-old name]]\n")
    r = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert _read(vault, "Decisions/com-pasta.md") == (
        "a [[Decisions/2026-08-01-old name]] b [[Outra/Reference/2026-08-01-old name]]\n")
    assert "Decisions/com-pasta.md" not in r["referrers"]


def test_retarget_without_the_path_keeps_the_old_behaviour():
    texto = "[[x]] [[F/x]]"
    assert notewriter._retarget(texto, "x", "y") == "[[y]] [[F/x]]"
    assert notewriter._retarget(texto, "x", "y", "F/x.md") == "[[y]] [[F/y]]"


# ---------------------------------------------------------------- vetores do caminho antigo (11/12/2026)

def test_rename_indexes_the_new_path_from_the_old_rows_before_deleting_them(vault):
    notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    novo = "Reference/2026-08-01-new name.md"
    antigo = "Reference/2026-08-01-old name.md"
    assert ("index", novo, antigo) in vault.ordem
    assert vault.ordem.index(("index", novo, antigo)) < vault.ordem.index(("delete", antigo, ""))


def test_edicao_feita_durante_a_renomeacao_fica(vault, monkeypatch):
    plain, velha = (vault.cfg.vault / "Reference" / n for n in ("plain.md", "2026-08-01-old name.md"))
    original, feito = notewriter._retarget, []

    def retarget(text, *a, **k):
        if not feito:  # a leitura das notas ja comecou
            feito.append(1)
            velha.write_text(velha.read_text(encoding="utf-8") + "novo na propria\n", encoding="utf-8")
        r = original(text, *a, **k)
        if "Points at" in text and len(feito) == 1:
            feito.append(1)
            plain.write_text(text + "novo na outra\n", encoding="utf-8")
        return r
    monkeypatch.setattr(notewriter, "_retarget", retarget)
    r = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert r["status"] == "ok"
    assert "novo na propria" in _read(vault, r["path"]) and "new name" in _read(vault, r["path"])
    texto = _read(vault, "Reference/plain.md")
    assert "novo na outra" in texto and "old name" not in texto


def test_nota_apagada_durante_a_renomeacao_nao_volta_nem_impede(vault, monkeypatch):
    fancy = vault.cfg.vault / "Reference" / "fancy.md"
    original = notewriter.gravar_nota
    monkeypatch.setattr(notewriter, "gravar_nota", lambda p, t: (fancy.unlink(missing_ok=True), original(p, t))[1])
    r = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert r["status"] == "ok" and not fancy.exists() and r["referrers"] == ["Reference/plain.md"]
    assert "old name" not in _read(vault, "Reference/plain.md")


def test_volta_da_renomeacao_nao_apaga_edicao_posterior_e_link_proprio_e_reposto(vault, monkeypatch):
    velha = vault.cfg.vault / "Reference" / "2026-08-01-old name.md"
    velha.write_text(velha.read_text(encoding="utf-8") + "[[2026-08-01-old name#S]]\n", encoding="utf-8")
    original = type(velha).rename

    def negado(self, alvo):
        velha.write_text(velha.read_text(encoding="utf-8") + "edicao\n", encoding="utf-8")
        raise PermissionError("em uso")
    monkeypatch.setattr(type(velha), "rename", negado)
    assert "error" in notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert "edicao" in velha.read_text(encoding="utf-8")
    assert "old name" in _read(vault, "Reference/plain.md")
    monkeypatch.setattr(type(velha), "rename", original)
    velha.write_text("---\ntitle: x\n---\n[[2026-08-01-old name#S]]\n", encoding="utf-8")
    r = notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert "old name" not in _read(vault, r["path"])


def test_volta_da_renomeacao_com_nota_trocada_por_bytes_ruins_devolve_o_erro(vault, monkeypatch):
    velha, trocada = vault.cfg.vault / "Reference" / "2026-08-01-old name.md", vault.cfg.vault / "Reference" / "fancy.md"

    def negado(self, alvo):
        trocada.write_bytes(b"\xff\xfe\xfa")
        raise PermissionError("em uso")
    monkeypatch.setattr(type(velha), "rename", negado)
    assert "error" in notewriter.rename_note(vault, "Reference/2026-08-01-old name.md", "new name")
    assert "old name" in _read(vault, "Reference/plain.md") and trocada.read_bytes() == b"\xff\xfe\xfa"
