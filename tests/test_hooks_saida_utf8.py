"""Os hooks de sessao leem e escrevem UTF-8, qualquer que seja a codificacao do pipe.

O cliente (Claude Code, Codex) manda o JSON do hook e le a resposta em UTF-8.
No Windows, antes do Python 3.15, um pipe abre na pagina ANSI com erro estrito
(documentacao de `sys.stdout`: "Non-character devices such as disk files and
pipes use the system locale encoding (i.e. the ANSI codepage)"). Um titulo de
processo ou nome de nota com emoji levantava UnicodeEncodeError no `print`, o
`_passo` da entrada engolia o erro e o resumo do inicio de sessao saia vazio;
so com acento, saia em cp1252, que nao e UTF-8 valido.

Aqui o mecanismo e reproduzido com `PYTHONIOENCODING=cp1252` e `PYTHONUTF8=0`
num processo filho. `LC_ALL=C` sozinho nao serve: desde o Python 3.7 ele liga
o modo UTF-8 (PEP 540). Todo teste EXIGE a resposta: saida vazia tambem e
UTF-8 valido, e e exatamente o que um hook que falha aberto devolve.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

import delegation_core

#: A pasta que contem o pacote em teste, para o filho importar o mesmo codigo.
SRC = str(Path(delegation_core.__file__).resolve().parents[1])

TITULO_COM_ACENTO = "Migração do índice"
TITULO_COM_EMOJI = "Migração do índice 📝"
NOTA_COM_ACENTO = "Reunião de ação.md"
NOTA_COM_EMOJI = "Reunião 📝 ação.md"


def _ambiente(home: Path) -> dict:
    """O ambiente do teste menos o que ele controla (PYTHON*, LC_*, LANG e a pasta
    do usuario). Um ambiente minimo nao serve: no Windows o filho precisa do
    SystemRoot e companhia para o interpretador subir."""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTHON", "LC_")) and k.upper() != "LANG"}
    env.update({
        "HOME": str(home), "USERPROFILE": str(home),  # Path.home() no POSIX e no Windows
        "PYTHONPATH": SRC,
        "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0",
        "DELEGATION_CORE_BRIEF_REMOTO": "0",  # nenhum pedido ao daemon de verdade
    })
    return env


def _instalacao(tmp_path: Path, titulo: str, nota: str) -> Path:
    """Uma pasta de usuario com vault, um processo ativo e uma nota nova."""
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    (vault / "Notes").mkdir(parents=True)
    (vault / "Notes" / nota).write_text("# nota\n", encoding="utf-8")
    dc = home / ".delegation_core"
    dc.mkdir(parents=True)
    (dc / "config.json").write_text(json.dumps({
        "vault_path": str(vault), "vault_folders": ["Notes"],
        "brief_processos_max_dias": 0,  # sem corte por idade: o teste nao depende do relogio
    }), encoding="utf-8")
    (dc / "last_brief.json").write_text(json.dumps({"last_check": 1.0}), encoding="utf-8")
    (dc / "processes.json").write_text(json.dumps([{
        "id": "proc_utf8", "name": titulo, "status": "active", "updated": "2026-12-01T10:00:00",
        "steps": [{"description": "Conferir relatório", "done": False}],
    }], ensure_ascii=False), encoding="utf-8")
    return home


def _rodar(home: Path, *args: str, entrada: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], input=entrada, capture_output=True,
                          env=_ambiente(home), timeout=60)


def _erro(p: subprocess.CompletedProcess) -> str:
    return p.stderr.decode("utf-8", "replace")[-800:]


@pytest.mark.parametrize("evento", ["session-start", "codex-session-start"])
@pytest.mark.parametrize("titulo,nota", [(TITULO_COM_ACENTO, NOTA_COM_ACENTO), (TITULO_COM_EMOJI, NOTA_COM_EMOJI)],
                         ids=["acento", "emoji"])
def test_o_resumo_do_inicio_de_sessao_sai_em_utf8_com_o_pipe_em_cp1252(tmp_path, evento, titulo, nota):
    home = _instalacao(tmp_path, titulo, nota)
    p = _rodar(home, "-m", "delegation_core.hooks.entrada", evento)
    assert p.returncode == 0, _erro(p)
    # decode estrito: bytes em cp1252 ("ç" e 0xE7) caem aqui
    saida = unicodedata.normalize("NFC", p.stdout.decode("utf-8"))
    assert "## Open processes" in saida, f"o hook nao respondeu: {_erro(p)}"
    assert titulo in saida
    assert "Conferir relatório" in saida
    # o nome do arquivo volta do disco: o macOS pode devolve-lo decomposto, dai o NFC acima
    assert unicodedata.normalize("NFC", nota) in saida, _erro(p)


def test_o_payload_do_hook_e_lido_em_utf8_com_o_pipe_em_cp1252(tmp_path):
    """O byte 0x81 (segundo byte de "Á" em UTF-8) nao existe em cp1252: sem a
    troca a leitura levantava UnicodeDecodeError, a entrada seguia com o payload
    vazio e o fim de sessao nao exportava nada. Com "ã" a leitura nao levantava,
    mas o caminho da transcricao chegava trocado ("JoÃ£o") e nao existia."""
    home = tmp_path / "home"
    home.mkdir()
    payload = json.dumps({"transcript_path": "C:/Users/João Ávila/sessão 📝.jsonl"}, ensure_ascii=False)
    eco = ("import sys\n"
           "from delegation_core.hooks import entrada\n"
           "entrada.session_end = lambda raw: (sys.stdout.write(raw), sys.stderr.write('aviso: ação'))\n"
           "sys.exit(entrada.main(['session-end']))\n")
    p = _rodar(home, "-c", eco, entrada=payload.encode("utf-8"))
    assert p.returncode == 0, _erro(p)
    assert p.stdout.decode("utf-8") == payload, _erro(p)
    # o stderr tambem: e o que o cliente mostra quando um passo do hook falha
    assert p.stderr.decode("utf-8") == "aviso: ação"


def test_o_filho_do_teste_esta_mesmo_em_cp1252(tmp_path):
    """Guarda do proprio teste: se o ambiente do filho deixasse de impor o
    cp1252 (uma variavel que o runner passou a definir, por exemplo), os testes
    acima passariam sem medir nada."""
    home = tmp_path / "home"
    home.mkdir()
    p = _rodar(home, "-c", "import sys; sys.stdout.write(sys.stdout.encoding + ' ' + sys.stdin.encoding)")
    assert p.stdout.decode("ascii").lower().split() == ["cp1252", "cp1252"], _erro(p)
