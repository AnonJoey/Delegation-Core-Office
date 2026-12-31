"""Defeitos de 30/12/2026 em grafo, gancho do git, logs, propostas, aprovacoes, historico e editor do painel."""
import asyncio
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from delegation_core import restaurar_nota
from delegation_core import (config, doctor_enriquecimento, graph_hook, graph_hook_rebuild, graphbridge,
                             historico_vault, linker, memoria, notes, notewriter, perguntas, registros, sonho_vault)
from delegation_core.config import Config
from delegation_core.governanca.aprovacoes import Aprovacoes
from delegation_core.tracker import ProcessTracker
from delegation_core.vault import VaultManager
from tests._espera import PRAZO_S
from tests.test_painel_salvar_nota_com_hash import (_ROTEIRO_JS, MAIN_JS, NOTA, TOKEN, _node,  # noqa: F401
                                                    painel)

CRED = "ghp_" + "a1B2c3D4e5" * 4
so_posix = pytest.mark.skipif(os.name == "nt", reason="o gancho e um script de shell")


class V:
    def __init__(self, raiz):
        self.cfg = SimpleNamespace(vault=raiz, vault_folders=["Fixes"], historico_enabled=True,
                                   redigir_segredos=True, historico_dir="", external_link_dirs=[])

    def index_note(self, *a, **k):
        return True

    def stamp_indexed(self, r):
        pass

    def find_notes_by_stem(self, n):
        return [f for f in self.cfg.vault.rglob("*.md") if n.lower() in f.stem.lower()]

    update_note = VaultManager.update_note
    resolvable_link_targets = VaultManager.resolvable_link_targets
    _parse_frontmatter = VaultManager._parse_frontmatter


@pytest.fixture
def v(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir()
    (tmp_path / "v/Fixes").mkdir(parents=True)
    historico_vault._INSTANCIAS.clear()
    yield V(tmp_path / "v")
    historico_vault._INSTANCIAS.clear()


# ── mapas de codigo ─────────────────────────────────────────────────────────

def _mapa(pasta, fontes, conteudos):
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "b.js.map").write_text(json.dumps({"version": 3, "sources": fontes, "sourcesContent": conteudos}))


def test_mapa_com_caminho_absoluto_nao_sobrescreve_o_fonte(tmp_path):
    fonte = tmp_path / "proj/src/app.ts"
    fonte.parent.mkdir(parents=True)
    fonte.write_text("// de hoje\n")
    _mapa(tmp_path / "proj/dist", [str(fonte), None], ["// do build antigo\n", "x"])
    r = graphbridge.extract_source_maps(str(tmp_path / "proj"), str(tmp_path / "out"))
    assert fonte.read_text() == "// de hoje\n"
    assert r["files_written"] == 1 == sum(f.is_file() for f in (tmp_path / "out").rglob("*"))


def test_mapas_de_dois_pacotes_com_o_mesmo_nome_de_fonte(tmp_path):
    for p in "ab":
        _mapa(tmp_path / f"proj/{p}/dist", ["../src/index.ts"], [f"// {p}"])
    r = graphbridge.extract_source_maps(str(tmp_path / "proj"), str(tmp_path / "out"))
    textos = sorted(f.read_text() for f in (tmp_path / "out").rglob("*") if f.is_file())
    assert textos == ["// a", "// b"] and r["files_written"] == 2


# ── grafos ──────────────────────────────────────────────────────────────────

def _projeto(pasta, funcao):
    pasta.mkdir(parents=True)
    (pasta / "m.py").write_text(f"def {funcao}():\n    return 1\n\ndef usa():\n    return {funcao}()\n")
    return pasta


def test_pastas_de_mesmo_nome_nao_dividem_o_grafo(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cfg")
    cfg = Config(vault_path=str(tmp_path / "vault"), vault_folders=["Reference"])
    (tmp_path / "vault/Reference").mkdir(parents=True)
    a, b = _projeto(tmp_path / "ca/app", "cobranca"), _projeto(tmp_path / "cb/app", "estoque")

    def montar(pasta, **k):
        return asyncio.run(graphbridge.build_graph(cfg, None, str(pasta), file_to_vault=False, **k))

    assert montar(a)["status"] == "ok"
    grafo = cfg.graphs_dir / "app/graph.json"
    for k in ({}, {"force": True}):
        r = montar(b, **k)
        assert str(a) in r["error"] and "name" in r["error"]
    monkeypatch.setattr(Config, "load", classmethod(lambda c: cfg))
    monkeypatch.setattr(sys, "argv", ["x", str(b), "app"])
    assert graph_hook_rebuild.main() == 1
    assert str(a) in capsys.readouterr().err
    assert "cobranca" in grafo.read_text()
    assert montar(a, force=True)["status"] == "ok"
    assert montar(b, name="outro")["status"] == "ok"
    assert montar(b, name="app", force=True)["status"] == "ok"
    assert "estoque" in grafo.read_text()


# ── gancho do git ───────────────────────────────────────────────────────────

@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    py = tmp_path / "py"
    py.write_text(f"#!/bin/sh\necho \"$@\" >> '{tmp_path}/rodou.tmp'\nmv '{tmp_path}/rodou.tmp' '{tmp_path}/rodou'\n")
    py.chmod(0o755)
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", py)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".delegation_core").mkdir(exist_ok=True)
    return r


def _commit(repo):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q",
                    "--allow-empty", "-m", "x"], check=True, capture_output=True)


def _rodou(tmp_path):
    fim = time.monotonic() + PRAZO_S
    while not (tmp_path / "rodou").exists() and time.monotonic() < fim:
        time.sleep(0.02)
    return (tmp_path / "rodou").read_text()


def _gancho(repo, texto):
    h = repo / ".git/hooks/post-commit"
    h.parent.mkdir(exist_ok=True)
    h.write_text(texto)
    h.chmod(0o755)
    return h


@so_posix
def test_nome_e_pasta_do_gancho_sao_literais(repo, tmp_path):
    r2 = repo.rename(tmp_path / "custo R$final `x`")
    graph_hook.install(r2, name=f'x" ; touch {tmp_path}/INJETADO ; "')
    _commit(r2)
    assert str(r2) in _rodou(tmp_path) and not (tmp_path / "INJETADO").exists()


@so_posix
def test_gancho_roda_antes_do_exit_de_quem_ja_estava_la(repo, tmp_path):
    antes = "#!/bin/sh\necho oi > /dev/null\nexit 0\n"
    h = _gancho(repo, antes)
    graph_hook.install(repo)
    _commit(repo)
    assert str(repo) in _rodou(tmp_path)
    graph_hook.uninstall(repo)
    assert h.read_text() == antes


@so_posix
def test_gancho_em_python_nao_e_tocado(repo):
    antes = f"#!{sys.executable}\nprint('oi')\n"
    h = _gancho(repo, antes)
    assert "not a shell script" in graph_hook.install(repo)["error"]
    assert h.read_text() == antes


@so_posix
def test_instalar_de_novo_troca_o_bloco_antigo(repo, tmp_path):
    antigo = f'{graph_hook._HOOK_MARKER}\necho "$velho" "{repo}"\n{graph_hook._HOOK_MARKER_END}'
    h = _gancho(repo, f"#!/bin/sh\necho antes\n{antigo}\necho depois\n")
    assert graph_hook.install(repo)["status"] == "updated"
    t = h.read_text()
    assert "$velho" not in t and "echo antes" in t and "echo depois" in t
    assert graph_hook.install(repo)["status"] == "already installed"


@so_posix
def test_gancho_de_pasta_com_nome_contido_no_outro_fica(tmp_path, repo):
    a, b = tmp_path / "app2", tmp_path / "app"
    for r in (a, b):
        subprocess.run(["git", "init", "-q", str(r)], check=True)
        subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", str(tmp_path / "hooks")], check=True)
    graph_hook.install(a)
    assert "app2" in graph_hook.install(b)["error"]
    a.rename(tmp_path / "saiu")  # a pasta do bloco nao existe mais: o novo entra no lugar
    assert graph_hook.install(b)["status"] == "updated"


@so_posix
def test_pasta_de_ganchos_dividida_mantem_o_bloco_do_primeiro(repo, tmp_path):
    outro = tmp_path / "outro"
    subprocess.run(["git", "init", "-q", str(outro)], check=True)
    for r in (repo, outro):
        subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", str(tmp_path / "hooks")], check=True)
    graph_hook.install(repo)
    antes = (tmp_path / "hooks/post-commit").read_text()
    assert "already rebuilds the graph of" in graph_hook.install(outro)["error"]
    assert (tmp_path / "hooks/post-commit").read_text() == antes


def test_repositorio_movido_e_subpasta_sao_o_mesmo_projeto(tmp_path, monkeypatch):
    cfg = SimpleNamespace(graphs_dir=tmp_path)
    novo = tmp_path / "novo/app"
    (novo / "src").mkdir(parents=True)
    try:
        (tmp_path / "velho").symlink_to(tmp_path / "novo", target_is_directory=True)
    except OSError:
        pytest.skip("sem atalho simbolico aqui")
    for dono, raiz, igual in ((tmp_path / "velho/app", novo, True), (novo / "src", novo, True),
                              (novo, novo / "src", True), (novo / "src", tmp_path / "cfg", False)):
        monkeypatch.setattr(graphbridge, "_load_registry", lambda c, d=dono: {"app": {"source_path": str(d)}})
        assert graphbridge.de_outra_pasta(cfg, "app", raiz) == ("" if igual else str(dono))


# ── credencial no que fica em disco ─────────────────────────────────────────

def test_credencial_da_pergunta_do_processo_e_da_proposta_nao_fica_em_claro(v, tmp_path):
    for _ in range(2):
        sonho_vault.lembrar(v.cfg, "por que falha com " + CRED, [], "low", 0.1)
    con = sqlite3.connect(tmp_path / "cfg/recordacao.sqlite3")
    linhas = con.execute("SELECT texto FROM consultas").fetchall()
    con.close()
    assert len(linhas) == 2 and CRED not in str(linhas)

    t = ProcessTracker(tmp_path / "p.json", v.cfg)
    p = t.create("x " + CRED, description="usar " + CRED, steps=["passo " + CRED])
    t.update(p["id"], note="nota " + CRED, evidence="saida " + CRED)
    salvo = (tmp_path / "p.json").read_text()
    assert CRED not in salvo and "saida " in salvo

    (v.cfg.vault / "Fixes/n.md").write_text("a\n")
    r = memoria.propostas().propor(v, "Fixes/n.md", "chave " + CRED, motivo="era " + CRED)
    assert CRED not in (tmp_path / "cfg/proposals.json").read_text() and r["secrets_redacted"]


# ── corrigir e propor ───────────────────────────────────────────────────────

def test_corrigir_e_aplicar_proposta_nao_mexem_em_outro_trecho(v):
    n = v.cfg.vault / "Fixes/n.md"
    n.write_text("porta 80\n\nexemplo password: Abc12345!x\n")
    assert memoria.corrigir(v, "Fixes/n.md", "porta 80", "porta 81")["status"] == "ok"
    ps = memoria.propostas()
    for k in ({}, {"trecho_antigo": "porta 81"}):
        i = ps.propor(v, "Fixes/n.md", "porta 82", **k)
        assert ps.aplicar(v.cfg, i["id"])["status"] == "ok"
    t = n.read_text()
    assert "password: Abc12345!x" in t and t.startswith("porta 82")


@pytest.mark.parametrize("antes", ["token: AQUI\n", "Authorization: Bearer\nAQUI\n",
                                   "-----BEGIN PRIVATE KEY-----\nAQUI\n-----END PRIVATE KEY-----\n"])
def test_credencial_que_se_forma_com_as_linhas_em_volta_e_coberta(v, antes):
    n = v.cfg.vault / "Fixes/n.md"
    n.write_text("exemplo password: Abc12345!x\n\n" + antes + "\nfim\n")
    r = memoria.corrigir(v, "Fixes/n.md", "AQUI", CRED)
    t = n.read_text()
    assert r["secrets_redacted"] and CRED not in t
    assert "password: Abc12345!x" in t and "\nfim\n" in t


def test_proposta_vencida_aplica_com_force_e_mantem_o_modo(v):
    n = v.cfg.vault / "Fixes/n.md"
    n.write_text("a\n")
    n.chmod(0o600)
    ps = memoria.propostas()
    i = ps.propor(v, "Fixes/n.md", "novo")
    n.write_text("a\nb\n")
    assert "stale" in str(ps.aplicar(v.cfg, i["id"])["error"])
    assert "stale" in str(ps.aplicar(v.cfg, i["id"])["error"])
    assert ps.aplicar(v.cfg, i["id"], forcar=True)["status"] == "ok"
    assert "error" in ps.aplicar(v.cfg, i["id"], forcar=True)
    assert n.read_text() == "a\nb\n\nnovo\n"
    if os.name != "nt":
        assert stat.S_IMODE(n.stat().st_mode) == 0o600


def test_rejeitar_proposta_ja_aplicada_diz_que_foi_aplicada(v, capsys):
    (v.cfg.vault / "Fixes/n.md").write_text("a\n")
    ps = memoria.propostas()
    i = ps.propor(v, "Fixes/n.md", "novo")
    ps.aplicar(v.cfg, i["id"])
    assert memoria.cmd_proposals(SimpleNamespace(acao="reject", id=i["id"])) == 1
    assert "applied" in capsys.readouterr().out


def test_nota_em_cp1252_pode_ser_editada(v):
    n = v.cfg.vault / "Fixes/n.md"
    cru = "reunião às dez\n".encode("cp1252")
    for editar in (lambda: v.update_note("Fixes/n.md", "novo"),
                   lambda: memoria.corrigir(v, "Fixes/n.md", "dez", "onze"),
                   lambda: memoria.propostas().aplicar(
                       v.cfg, memoria.propostas().propor(v, "Fixes/n.md", "novo")["id"])):
        n.write_bytes(cru)
        assert editar()["status"] == "ok"
        assert n.read_text(encoding="utf-8").startswith("reunião às ")


def test_nota_em_utf16_passa_a_utf8_e_o_original_fica_no_historico(v):
    n = v.cfg.vault / "Fixes/n.md"
    cru = "reunião às dez\r\n".encode("utf-16")
    n.write_bytes(cru)
    assert v.update_note("Fixes/n.md", "novo")["status"] == "ok"
    assert n.read_text(encoding="utf-8").startswith("reunião às dez\n")
    h = historico_vault.abrir(v.cfg)
    assert cru in [h.conteudo(x["sha"]) for x in h.versoes("Fixes/n.md")]


@pytest.mark.parametrize("cru", ["ação e coração e maçã ".encode() + b"\xff\n", "ação\n".encode() + b"\xe9 \xe0 \xf3 \xfa\n",
                                 "sem marca\n".encode("utf-16-le")])
def test_nota_que_perderia_texto_nao_e_gravada(v, cru):
    n = v.cfg.vault / "Fixes/n.md"
    n.write_bytes(cru)
    assert linker.inject_backlinks(v, "outra", ["Fixes/n.md"]) == 0
    assert "UTF-8" in str(v.update_note("Fixes/n.md", "novo")["error"])
    assert "UTF-8" in str(memoria.corrigir(v, "Fixes/n.md", "e", "ou")["error"])
    assert n.read_bytes() == cru


# ── aprovacoes ──────────────────────────────────────────────────────────────

def test_aprovacao_de_uso_unico_nao_volta_quando_a_cli_grava(tmp_path):
    arq = tmp_path / "approvals.json"
    cli, daemon = Aprovacoes(arq), Aprovacoes(arq)
    _, a = daemon.consumir_ou_pedir("c", "vault_forget_note", {"n": 1})
    cli.decidir(a["id"], True)
    _, b = daemon.consumir_ou_pedir("c", "vault_forget_note", {"n": 2})
    gravar, usos, terminou = cli._gravar, [], threading.Event()

    def gastar():
        usos.append(daemon.consumir_ou_pedir("c", "vault_forget_note", {"n": 1})[0])
        terminou.set()

    def no_meio(pedidos):
        threading.Thread(target=gastar).start()
        terminou.wait(1)  # sem a trava, o daemon gasta aqui; com ela, espera a CLI
        gravar(pedidos)

    cli._gravar = no_meio
    cli.decidir(b["id"], False)
    assert terminou.wait(PRAZO_S)
    usos.append(daemon.consumir_ou_pedir("c", "vault_forget_note", {"n": 1})[0])
    assert usos == [True, False]


# ── logs ────────────────────────────────────────────────────────────────────

def test_filtro_caro_nao_para_as_outras_threads(tmp_path, monkeypatch):
    linha = "2026-12-30 10:00:00 [INFO] indice: "
    (tmp_path / "server.log").write_text(f"{linha}nota_{'a' * 40} fim.\n{linha}falhou x1\n")
    assert registros.ler(tmp_path, "server", 100, r"x\d+$")["linhas"] == [f"{linha}falhou x1"]
    monkeypatch.setattr(registros, "PRAZO_DO_FILTRO_S", 1.0, raising=False)
    codigo = ("import sys\nfrom pathlib import Path\nfrom delegation_core import registros\n"
              "registros.PRAZO_DO_FILTRO_S = 1.0\n"
              "print(registros.ler(Path(sys.argv[1]), 'server', 100, sys.argv[2]).get('erro'))")
    r = subprocess.run([sys.executable, "-c", codigo, str(tmp_path), r"(\w+\s?)+failed"], capture_output=True,
                       text=True, timeout=PRAZO_S)
    assert "filtro invalido" in r.stdout, r.stderr


# ── historico ───────────────────────────────────────────────────────────────

def test_restaurar_pelo_id_traz_a_versao_escolhida(v):
    n = v.cfg.vault / "Fixes/n.md"
    h = historico_vault.abrir(v.cfg)
    for t in ("BOA\n", "ruim\n"):
        n.write_text(t)
        h.registrar("Fixes/n.md", t)
    boa = h.versoes("Fixes/n.md")[1]
    n.write_text("ruim\nmais\n")
    h.registrar("Fixes/n.md", n.read_bytes(), "varredura")  # a de hora em hora, entre a lista e o clique
    r = restaurar_nota.restaurar(v, "Fixes/n.md", 0, boa["id"])
    assert n.read_text() == "BOA\n" and r["restored"]["id"] == boa["id"]
    assert "error" in restaurar_nota.restaurar(v, "Fixes/n.md", 0, 999_999)


# ── editor do painel ────────────────────────────────────────────────────────

def test_texto_por_salvar_volta_ao_editor_da_nota(painel, tmp_path):  # noqa: F811
    porta, arq = painel
    (arq.parent / "b.md").write_text("outra\n")
    novo = """  await selectNote(dados.rel, null); enterEditMode();
  const lido = editor.value;
  editor.value = "UMA HORA DE TEXTO";
  await selectNote("Fixes/b.md", null); enterEditMode(); saida.b = editor.value;
  await selectNote(dados.rel, null); enterEditMode(); saida.voltou = editor.value;
  await cancelEdit(); enterEditMode(); saida.cancelado = editor.value === lido;
  editor.value = "SEGUNDO"; await selectNote("Fixes/b.md", null);
  fs.writeFileSync(dados.nota, "mudada por outro" + String.fromCharCode(10));
  await selectNote(dados.rel, null); enterEditMode(); await saveCurrentNote();
  saida.conflito = editing && editor.value; saida.disco = fs.readFileSync(dados.nota, "utf8");
  await cancelEdit(); enterEditMode(); saida.recarregado = editor.value;
"""
    ini, fim = _ROTEIRO_JS.index("  await selectNote(dados.rel, null);"), _ROTEIRO_JS.index("})().then(")
    (tmp_path / "r.js").write_text(_ROTEIRO_JS[:ini] + novo + _ROTEIRO_JS[fim:])
    (tmp_path / "d.json").write_text(json.dumps({"porta": porta, "token": TOKEN, "nota": str(arq), "rel": NOTA}))
    r = subprocess.run([_node(), str(tmp_path / "r.js"), str(MAIN_JS), str(tmp_path / "d.json")],
                       capture_output=True, text=True, timeout=PRAZO_S)
    assert r.stdout.strip(), r.stderr
    s = json.loads(r.stdout.strip().splitlines()[-1])
    assert s["b"] == "outra\n" and s["voltou"] == "UMA HORA DE TEXTO" and s["cancelado"]
    assert s["conflito"] == "SEGUNDO" and s["disco"] == s["recarregado"] == "mudada por outro\n"


def test_salvar_e_abrir_outra_nota_nao_mexe_no_rascunho_dela(painel, tmp_path):  # noqa: F811
    porta, arq = painel
    (arq.parent / "b.md").write_text("outra\n")
    novo = """  await selectNote("Fixes/b.md", null); enterEditMode(); editor.value = "RASCUNHO DE B";
  await selectNote(dados.rel, null); enterEditMode(); editor.value = "TEXTO DE A";
  const p = saveCurrentNote(); await selectNote("Fixes/b.md", null); await p;
  saida.disco = fs.readFileSync(dados.nota, "utf8"); saida.aberta = currentNotePath;
  saida.pendentes = [...noteDrafts.entries()].map(([k, d]) => [k, d.text]);
  await renameCurrentNote(); saida.aviso = document.getElementById("note-editor-status").textContent;
  enterEditMode(); saida.b = editor.value;
  editor.value = "outra" + String.fromCharCode(10); await selectNote(dados.rel, null); saida.resto = noteDrafts.size;
"""
    ini, fim = _ROTEIRO_JS.index("  await selectNote(dados.rel, null);"), _ROTEIRO_JS.index("})().then(")
    (tmp_path / "r.js").write_text(_ROTEIRO_JS[:ini] + novo + _ROTEIRO_JS[fim:])
    (tmp_path / "d.json").write_text(json.dumps({"porta": porta, "token": TOKEN, "nota": str(arq), "rel": NOTA}))
    r = subprocess.run([_node(), str(tmp_path / "r.js"), str(MAIN_JS), str(tmp_path / "d.json")],
                       capture_output=True, text=True, timeout=PRAZO_S)
    assert r.stdout.strip(), r.stderr
    s = json.loads(r.stdout.strip().splitlines()[-1])
    assert s["disco"] == "TEXTO DE A" and s["aberta"] == "Fixes/b.md"
    assert s["pendentes"] == [["Fixes/b.md", "RASCUNHO DE B"]] and s["b"] == "RASCUNHO DE B"
    assert "Save or Cancel" in s["aviso"] and s["resto"] == 0


def test_relink_trata_nota_com_sublinhado_e_repair_nao_mistura_c_com_c_sharp(v):
    from delegation_core import repair
    raiz = v.cfg.vault
    (raiz / "Fixes/_indice.md").write_text("x\n")
    v.search = lambda *a, **k: []
    assert linker.relink_folder(v, "Fixes", min_similarity=0.5)["processed"] == 1
    for n in ("Curso C#", "Curso C"):
        (raiz / f"Fixes/2026-12-01-{n}.md").write_text("x\n")
    assert [n.stem for n in repair._notas_da_origem(raiz, raiz / "Curso C.html")] == ["2026-12-01-Curso C"]
    assert "2026-12-01-Curso C#" in [n.stem for n in repair._notas_da_origem(raiz, raiz / "Curso C#.html")]


def test_nota_com_nul_ou_crlf(v):
    n = v.cfg.vault / "Fixes/n.md"
    n.write_bytes(b"um\x00 texto em utf-8 normal\r\n")
    assert v.update_note("Fixes/n.md", "novo")["status"] == "ok"
    h = historico_vault.abrir(v.cfg)
    assert not [x for x in h.versoes("Fixes/n.md") if "UTF-8" in str(x)]


# ── registros editados a mao, frontmatter e nomes ───────────────────────────

@pytest.mark.parametrize("texto", ["[]", "null", '{"alertas": ["x"]}', '{"alertas": {"estado": "x"}}'])
def test_doctor_responde_a_registro_com_o_tipo_errado(tmp_path, texto):
    cfg = SimpleNamespace(agenda_enabled=True, agenda_tarefas=None, tool_policies={})
    for nome in ("agenda", "alertas", "atencao"):
        (tmp_path / f"{nome}.json").write_text(texto)
    assert doctor_enriquecimento.check_alertas(tmp_path)["status"] == "warn"
    for r in (doctor_enriquecimento.check_agenda(cfg, tmp_path), doctor_enriquecimento.check_atencao(tmp_path)):
        assert r["status"] in ("ok", "warn", "error")


def test_pergunta_sem_campos_nao_derruba_a_lista(v, tmp_path):
    perguntas.registrar(v.cfg.vault, "certa?")
    arq = tmp_path / "cfg/open_questions.json"
    arq.write_text(json.dumps([*json.loads(arq.read_text()), {"id": "q_x", "question": "sem campos", "topic": None, "severity": [], "supporting": 5,
                                "contradicting": [None], "resolution": 3},
                               "lixo"]))
    assert perguntas.listar(assunto="certa")
    assert {i["question"] for i in perguntas.listar(raiz=v.cfg.vault)} == {"certa?", "sem campos"}


def test_vigia_aguenta_cadeia_longa_e_acha_o_ciclo(tmp_path):
    n = 3000
    ps = [{"id": f"proc_{i:06d}", "name": "x", "status": "active", "updated": "2026-12-30T00:00:00",
           "blocked_by": [f"proc_{(i + 1) % n:06d}"]} for i in range(n)]
    (tmp_path / "p.json").write_text(json.dumps(ps))
    ciclos = ProcessTracker(tmp_path / "p.json").watchdog()["cycles"]
    assert [len(c) for c in ciclos] == [n]


def test_titulo_dobrado_em_varias_linhas_e_trocado_inteiro():
    import yaml
    longo = "Plano de migracao do servidor antigo para o novo com todos os passos descritos em detalhe"
    nota = "---\n" + yaml.safe_dump({"title": longo, "tags": ["a"]}, sort_keys=False) + "---\ncorpo\n"
    assert yaml.safe_load(notewriter._com_titulo(nota, "Curto").split("---")[1]) == {"title": "Curto", "tags": ["a"]}


@pytest.mark.parametrize("bloco", ["aliases: [um,\n  dois]", "aliases: [\n  um,\n  dois\n]", "aliases:\n  - um\n\n  - dois",
                                   "aliases:\n- um\n- dois"])
def test_aliases_em_varias_linhas_continuam_yaml_valido(bloco):
    import yaml
    x = linker.ensure_aliases(f"---\ntitle: t\n{bloco}\ntags: [a]\n---\ncorpo\n", ["tres"])
    assert yaml.safe_load(x.split("---")[1]) == {"title": "t", "tags": ["a"], "aliases": ["um", "dois", "tres"]}


def test_frontmatter_que_nao_abre_nao_perde_os_aliases():
    nota = "---\ntitle: a: b\naliases: [\n  Um nome,\n  Outro nome]\n---\ncorpo\n"
    assert "Outro nome" in linker.ensure_aliases(nota, ["tres"])


def test_titulo_em_bloco_com_linha_em_branco():
    nota = "---\ntitle: >-\n  a\n\n  b\ntags: [x]\n---\ncorpo\n"
    assert notewriter._com_titulo(nota, "Curto").count("\n  b") == 0


def test_nota_antiga_com_cerquilha_no_nome_ainda_e_achada(v):
    from delegation_core.nome_de_nota import achar_por_nome
    (v.cfg.vault / "Fixes/2026-12-01-Revisao_ PR #62 do Office.md").write_text("x\n")
    v._note_row = lambda f: {"path": f.name}
    assert achar_por_nome(v, "Revisao: PR #62 do Office", 5)


def test_crase_solta_nao_esconde_a_secao_related():
    nota = "a tecla ` abre\n\n## Related\n- [[x]]\n\n---\ne `codigo` aqui\n"
    assert linker.add_related_links(nota, ["- [[b]]"]).count("## Related") == 1


def test_nome_de_arquivo_serve_de_alvo_de_link():
    nome = notes.safe_filename("Revisao do PR #62 [parte 1]")
    assert notes._countable_wikilinks(f"[[{nome}]]") == [nome]


def test_related_de_exemplo_em_bloco_de_codigo_nao_recebe_o_link():
    nota = "# a\n\n```md\n## Related\n- exemplo\n```\n\nfim\n"
    x = linker.add_related_links(nota, ["- [[b]]"])
    assert x.startswith(nota.rstrip()) and x.endswith("## Related\n- [[b]]\n")


def test_digitar_durante_o_salvar_nao_traz_o_texto_antigo_de_volta(painel, tmp_path):  # noqa: F811
    porta, arq = painel
    novo = """  await selectNote(dados.rel, null); enterEditMode();
  editor.value = "A"; const p = saveCurrentNote(); editor.value = "AB";
  const q = saveCurrentNote(); await q; await p;
  saida.aviso = document.getElementById("note-editor-status").textContent;
  editor.value = "A"; keepDraft(); enterEditMode(); saida.reaberto = editor.value;
  editor.value = "FIM"; await saveCurrentNote(); saida.disco = fs.readFileSync(dados.nota, "utf8");
"""
    ini, fim = _ROTEIRO_JS.index("  await selectNote(dados.rel, null);"), _ROTEIRO_JS.index("})().then(")
    (tmp_path / "r.js").write_text(_ROTEIRO_JS[:ini] + novo + _ROTEIRO_JS[fim:])
    (tmp_path / "d.json").write_text(json.dumps({"porta": porta, "token": TOKEN, "nota": str(arq), "rel": NOTA}))
    r = subprocess.run([_node(), str(tmp_path / "r.js"), str(MAIN_JS), str(tmp_path / "d.json")],
                       capture_output=True, text=True, timeout=PRAZO_S)
    assert r.stdout.strip(), r.stderr
    s = json.loads(r.stdout.strip().splitlines()[-1])
    assert s["aviso"].startswith("Saved.") and s["reaberto"] == "A" and s["disco"] == "FIM"
