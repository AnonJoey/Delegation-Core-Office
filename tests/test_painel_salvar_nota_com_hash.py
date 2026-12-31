"""Salvar nota pelo editor do painel nao passa por cima do que mudou depois de abrir.

A rota de gravacao chamava `save_note` sem conferir nada: o que um agente anexava pelo MCP entre o
painel abrir a nota e salvar sumia sem aviso (a versao anterior ia para o historico, mas ninguem era
avisado). Agora o GET da nota devolve o hash do arquivo, o mesmo do `vault_note_hash`, e o POST que
manda `expected_hash` recebe 409 com o hash atual quando a nota mudou. Sem o campo a rota grava como
sempre gravou: as telas antigas, embutidas no aplicativo de desktop, nao o mandam.
"""
from __future__ import annotations

import http.client
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from delegation_core import dashboard_api, historico_vault, memoria
from delegation_core.config import Config
from delegation_core.tracker import ProcessTracker
from tests._dashboard_auth import AUTH, TOKEN

NOTA = "Fixes/a.md"
MAIN_JS = Path(__file__).resolve().parents[1] / "dashboard" / "src" / "main.js"


class VaultFalso:
    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, t, m):
        return True

    def stamp_indexed(self, r):
        pass


@pytest.fixture
def painel(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    raiz = tmp_path / "vault"
    (raiz / "Fixes").mkdir(parents=True)
    (raiz / "Fixes" / "a.md").write_text("original\n", encoding="utf-8")
    cfg = Config(vault_path=str(raiz), vault_folders=["Fixes"])
    for nome in ("_cfg", "_vault", "_tracker"):
        monkeypatch.setattr(dashboard_api, nome, None)
    cfg.server_token = TOKEN
    historico_vault._INSTANCIAS.clear()
    servidor = dashboard_api.serve_in_process(cfg, VaultFalso(cfg), ProcessTracker(tmp_path / "p.json"), port=0)
    yield servidor.server_address[1], raiz / "Fixes" / "a.md"
    servidor.shutdown()
    servidor.server_close()
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


def _req(porta, metodo, caminho, corpo=None):
    c = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    dados = json.dumps(corpo).encode() if corpo is not None else None
    c.request(metodo, caminho, body=dados, headers={**AUTH, **({"Content-Type": "application/json"} if dados else {})})
    r = c.getresponse()
    body = json.loads(r.read())
    c.close()
    return r.status, body


def _abrir(porta) -> dict:
    s, nota = _req(porta, "GET", f"/api/vault/note?path={NOTA}")
    assert s == 200
    return nota


def _origens(porta) -> list[str]:
    return [v["origem"] for v in _req(porta, "GET", f"/api/vault/note/history?path={NOTA}")[1]["versions"]]


def test_abrir_a_nota_devolve_o_hash_do_arquivo(painel):
    porta, arq = painel
    nota = _abrir(porta)
    assert nota["content"] == "original\n"
    assert nota["hash"] == memoria.hash_texto(arq.read_bytes())


def test_salvar_com_o_hash_de_antes_da_mudanca_recusa_com_409_e_nao_toca_a_nota(painel):
    porta, arq = painel
    aberta = _abrir(porta)
    # Um agente anexa pelo MCP entre o painel abrir a nota e salvar.
    arq.write_text("original\n\nanexado pelo agente\n", encoding="utf-8")
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "edicao do painel\n", "expected_hash": aberta["hash"]})
    assert s == 409, "a gravacao passou por cima do que o agente anexou, sem aviso"
    assert r["current_hash"] == memoria.hash_texto(arq.read_bytes()) and r["expected_hash"] == aberta["hash"]
    assert "error" in r
    assert arq.read_text(encoding="utf-8") == "original\n\nanexado pelo agente\n"
    assert _origens(porta) == [], "gravacao recusada nao entra no historico"


def test_salvar_com_o_hash_atual_grava_e_devolve_o_hash_novo(painel):
    porta, arq = painel
    aberta = _abrir(porta)
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "primeira edicao\n", "expected_hash": aberta["hash"]})
    assert s == 200 and arq.read_text(encoding="utf-8") == "primeira edicao\n"
    assert r["hash"] == memoria.hash_texto(arq.read_bytes()) != aberta["hash"]
    # O hash devolvido serve para a gravacao seguinte, e o de antes ja nao serve.
    assert _req(porta, "POST", "/api/vault/note/save",
                {"path": NOTA, "content": "x\n", "expected_hash": aberta["hash"]})[0] == 409
    s, r2 = _req(porta, "POST", "/api/vault/note/save",
                 {"path": NOTA, "content": "segunda edicao\n", "expected_hash": r["hash"]})
    assert s == 200 and arq.read_text(encoding="utf-8") == "segunda edicao\n"
    assert _origens(porta).count("editada no painel") == 2


@pytest.mark.parametrize("extra", [{}, {"expected_hash": ""}, {"expected_hash": None}])
def test_salvar_sem_o_hash_grava_como_sempre_gravou(painel, extra):
    porta, arq = painel
    _abrir(porta)
    arq.write_text("mudou por fora\n", encoding="utf-8")
    s, r = _req(porta, "POST", "/api/vault/note/save", {"path": NOTA, "content": "tela antiga\n", **extra})
    assert s == 200 and r["status"] == "ok"
    assert arq.read_text(encoding="utf-8") == "tela antiga\n"


def test_nota_que_nao_existe_continua_400_mesmo_com_hash(painel):
    porta, _ = painel
    s, r = _req(porta, "POST", "/api/vault/note/save",
                {"path": "Fixes/nao-existe.md", "content": "x", "expected_hash": "0123456789abcdef"})
    assert s == 400 and "error" in r


# ---------------------------------------------------------------- a tela do editor

def test_o_editor_da_tela_manda_o_hash_e_trata_o_409():
    js = MAIN_JS.read_text(encoding="utf-8")
    salvar = js[js.index("async function saveCurrentNote"):js.index("async function renameCurrentNote")]
    assert "currentNoteHash = note.hash" in js, "a tela nao guarda o hash da nota que abriu"
    assert "payload.expected_hash = currentNoteHash" in salvar, "a tela salva sem dizer que versao editou"
    assert "e.status === 409" in salvar and "erro.status = res.status" in js, "a tela nao distingue o conflito"


#: O editor do `main.js` rodado no node, contra a API de verdade: o DOM e um boneco que aceita qualquer
#: coisa, e o roteiro vai no fim do mesmo script para alcancar as variaveis da tela.
_ROTEIRO_JS = r"""
const fs = require("fs");
const vm = require("vm");
const [mainJs, arquivoDeDados] = process.argv.slice(2);
const dados = JSON.parse(fs.readFileSync(arquivoDeDados, "utf8"));
function boneco(id) {
  return { id, hidden: false, value: "", textContent: "", innerHTML: "", dataset: {}, style: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener() {}, removeEventListener() {}, querySelectorAll() { return []; }, querySelector() { return null; },
    appendChild() {}, prepend() {}, setAttribute() {}, focus() {}, scrollIntoView() {}, remove() {} };
}
const elementos = new Map();
const document = {
  getElementById(id) { if (!elementos.has(id)) elementos.set(id, boneco(id)); return elementos.get(id); },
  querySelectorAll() { return []; }, querySelector() { return null; }, addEventListener() {},
  createElement(t) { return boneco(t); }, body: boneco("body"), documentElement: boneco("html"),
};
const saida = {};
const contexto = vm.createContext({ document, window: { location: { search: "" }, addEventListener() {} },
  fetch, console, setTimeout, clearTimeout, setInterval() { return 0; }, clearInterval() {}, URLSearchParams,
  localStorage: { getItem() { return null; }, setItem() {} }, navigator: {}, fs, dados, saida,
  prompt() { return null; } });
const roteiro = `
(async () => {
  apiBase = "http://127.0.0.1:" + dados.porta; apiToken = dados.token; _resolverApi();
  const editor = document.getElementById("note-editor");
  const agora = () => ({ editando: editing, mudou: noteChangedSinceOpened, hash: currentNoteHash,
    status: document.getElementById("note-editor-status").textContent, editor: editor.value,
    disco: fs.readFileSync(dados.nota, "utf8") });
  await selectNote(dados.rel, null);
  saida.aberta = agora();
  enterEditMode();
  editor.value = "edicao da tela";
  fs.appendFileSync(dados.nota, "anexado pelo agente");
  await saveCurrentNote();
  saida.recusada = agora();
  await cancelEdit();
  saida.cancelada = { ...agora(), carregado: currentNoteContent };
  enterEditMode();
  editor.value = currentNoteContent + " e a edicao da tela";
  await saveCurrentNote();
  saida.gravada = agora();
})().then(() => console.log(JSON.stringify(saida)), (e) => { console.log("FALHOU: " + (e && e.stack || e)); process.exitCode = 1; });
`;
vm.runInContext(fs.readFileSync(mainJs, "utf8") + "\n" + roteiro, contexto, { filename: "main.js" });
"""


def _node() -> str | None:
    """O node, se houver um com `fetch` global (18 em diante)."""
    exe = shutil.which("node")
    if not exe:
        return None
    try:
        versao = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
        return exe if int(versao.lstrip("v").split(".")[0]) >= 18 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def test_o_editor_da_tela_avisa_o_conflito_guarda_o_texto_e_so_grava_depois_de_recarregar(painel, tmp_path):
    node = _node()
    if node is None:
        pytest.skip("needs node 18 or newer to run dashboard/src/main.js outside a browser")
    porta, arq = painel
    roteiro = tmp_path / "roteiro.js"
    roteiro.write_text(_ROTEIRO_JS, encoding="utf-8")
    dados = tmp_path / "dados.json"
    dados.write_text(json.dumps({"porta": porta, "token": TOKEN, "nota": str(arq), "rel": NOTA}), encoding="utf-8")
    # O teto so impede teste pendurado: a ordem dos passos e a do roteiro, um `await` depois do outro.
    r = subprocess.run([node, str(roteiro), str(MAIN_JS), str(dados)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    p = json.loads(r.stdout.strip().splitlines()[-1])

    assert p["aberta"]["hash"] and not p["aberta"]["mudou"]
    recusada = p["recusada"]
    assert recusada["status"].startswith("Not saved: this note was changed after you opened it"), recusada
    assert recusada["editando"] and recusada["mudou"], "a tela saiu do editor ou nao marcou o conflito"
    assert recusada["editor"] == "edicao da tela", "o texto digitado se perdeu"
    assert recusada["disco"].endswith("anexado pelo agente"), "a tela gravou por cima do que o agente anexou"
    cancelada = p["cancelada"]
    assert not cancelada["editando"] and not cancelada["mudou"] and cancelada["hash"] != p["aberta"]["hash"]
    assert cancelada["carregado"].endswith("anexado pelo agente"), "Cancel nao recarregou a nota como esta agora"
    gravada = p["gravada"]
    assert not gravada["editando"] and gravada["status"] == ""
    assert gravada["disco"].endswith("anexado pelo agente e a edicao da tela")


def test_salvar_devolve_o_hash_do_que_gravou(painel):
    porta, nota = painel
    s, r = _req(porta, "POST", "/api/vault/note/save", {"path": NOTA, "content": "acentuação\n"})
    assert s == 200 and r["hash"] == _req(porta, "GET", f"/api/vault/note?path={NOTA}")[1]["hash"]


@pytest.mark.skipif(not shutil.which("node"), reason="node nao esta instalado")
@pytest.mark.parametrize("volta", [False, True])
def test_o_que_se_digita_durante_o_salvar_nao_some(tmp_path, volta):
    fonte = MAIN_JS.read_text(encoding="utf-8")

    def pega(nome):
        i = fonte.index(f"function {nome}(")
        i = fonte.rindex("\n", 0, i) + 1
        return fonte[i:fonte.index("\n}\n", i) + 3]

    js = """
const nos = {}; const document = { getElementById: (i) => (nos[i] ??= { value: "", textContent: "", hidden: false }) };
let currentNotePath, currentNoteHash = "", noteChangedSinceOpened = false, editing = false, editorOpenedWith = "";
const noteDrafts = new Map(), disco = { A: "a", B: "b" }; let responde, pedido;
const editorStatus = () => {}, setEditChrome = (x) => { editing = x; };
const selectNote = async (p) => { keepDraft(); currentNotePath = p; noteChangedSinceOpened = false;
  nos["note-content"].textContent = disco[p]; currentNoteHash = "h:" + disco[p]; };
const apiPost = (u, b) => new Promise((ok) => { pedido = b; responde = () => { disco[b.path] = b.content; ok({ hash: "h:" + b.content }); }; });
document.getElementById("note-content");
""" + "\n".join(map(pega, ("enterEditMode", "keepDraft", "exitEditMode", "cancelEdit", "saveCurrentNote", "sendCurrentNote"))) + f"""
const ed = document.getElementById("note-editor"), volta = {str(volta).lower()};
await selectNote("A"); enterEditMode(); ed.value = "v1";
let p = saveCurrentNote();
if (volta) {{ await selectNote("B"); await selectNote("A"); enterEditMode(); }}
ed.value = "v1 e mais"; responde(); await p;
const depois = [editing, ed.value, currentNoteHash];
await selectNote("B"); await selectNote("A"); enterEditMode();
const rascunho = ed.value;
p = saveCurrentNote(); const mandou = [pedido.content, pedido.expected_hash]; responde(); await p;
console.log(JSON.stringify({{ depois, rascunho, mandou, fim: [editing, noteDrafts.size, disco.A] }}));
"""
    arq = tmp_path / "t.mjs"
    arq.write_text(js, encoding="utf-8")
    p = subprocess.run(["node", str(arq)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == {"depois": [True, "v1 e mais", "h:v1"], "rascunho": "v1 e mais",
                                    "mandou": ["v1 e mais", "h:v1"], "fim": [False, 0, "v1 e mais"]}
