"""O aviso de alerta na area de trabalho, por sistema.

Ate 29/12/2026 o unico caminho era o `notify-send`: no macOS e no Windows o
alerta ia para `alertas.log` e mais nada, sem uma linha dizendo que nao houve
aviso. No macOS ele agora sai por `osascript -e 'display notification ...'`.

O texto do alerta vem de dado do usuario (nome de nota, de processo, caminho),
e no macOS ele entra num literal de texto do AppleScript. Por isso os testes
conferem o argv exato e, para textos hostis, leem o script de volta pela
gramatica do literal (AppleScript Language Guide, classe `text`, "Special
String Characters"): tem de sobrar um unico comando, com o texto intacto.

Nada aqui chama `osascript` nem `notify-send`: `subprocess.run` e um duble.
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
from types import SimpleNamespace

import pytest

from delegation_core import vigia

EVENTO = {"tipo": "aberto", "regra": "disco", "sujeito": "/", "severidade": "critico", "mensagem": "3 GB livres"}


@pytest.fixture
def cena(tmp_path, monkeypatch):
    """Um `avisar` sem maquina por baixo: plataforma, PATH e `subprocess.run` escolhidos pelo teste."""
    chamadas: list[tuple[list[str], dict]] = []
    estado = {"no_path": {"notify-send", "osascript"}, "erro": None}

    def _which(nome, *a, **k):
        return f"/usr/bin/{nome}" if nome in estado["no_path"] else None

    def _run(cmd, **kw):
        chamadas.append((cmd, kw))
        if estado["erro"] is not None:
            raise estado["erro"]
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(vigia.shutil, "which", _which)
    monkeypatch.setattr(vigia.subprocess, "run", _run)
    # "uma vez" e por processo: cada teste comeca sem nada dito
    monkeypatch.setattr(vigia, "_SEM_AVISO_DITO", set(), raising=False)

    def avisar(plataforma: str, *eventos: dict, desktop: bool = True):
        monkeypatch.setattr(sys, "platform", plataforma)
        vigia.avisar(SimpleNamespace(alertas_desktop=desktop), tmp_path, list(eventos or [EVENTO]))
        return [c for c, _ in chamadas]

    return SimpleNamespace(avisar=avisar, chamadas=chamadas, estado=estado, log=tmp_path / "alertas.log")


def _literal(script: str, pos: int) -> tuple[str, int]:
    """Le um literal de texto do AppleScript a partir de `pos`; devolve o texto e a posicao seguinte.

    A gramatica e a da Language Guide: abre e fecha com aspas; dentro, a barra
    invertida escapa o caractere seguinte (aspa, barra, n, r, t).
    """
    assert script[pos] == '"', script[pos:]
    pos += 1
    texto = []
    while script[pos] != '"':
        if script[pos] == "\\":
            pos += 1
            texto.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}[script[pos]])
        else:
            texto.append(script[pos])
        pos += 1
    return "".join(texto), pos + 1


def _ler_script(script: str) -> tuple[str, str]:
    """(mensagem, titulo) de `display notification "<mensagem>" with title "<titulo>"`, e nada alem disso."""
    inicio = "display notification "
    assert script.startswith(inicio), script
    mensagem, pos = _literal(script, len(inicio))
    meio = " with title "
    assert script[pos:pos + len(meio)] == meio, script[pos:]
    titulo, pos = _literal(script, pos + len(meio))
    assert pos == len(script), f"sobrou script depois do titulo: {script[pos:]!r}"
    return mensagem, titulo


# ── macOS ───────────────────────────────────────────────────────────────────

def test_no_macos_o_aviso_sai_pelo_osascript(cena):
    comandos = cena.avisar("darwin")
    assert comandos == [["osascript", "-e",
                         'display notification "3 GB livres" with title "delegation-core: critico"']]
    # argv em lista e sem shell: o texto nunca passa por um interpretador de comandos
    kw = cena.chamadas[0][1]
    assert not kw.get("shell") and kw.get("timeout") == 5 and kw.get("check") is False
    assert json.loads(cena.log.read_text(encoding="utf-8").splitlines()[0])["regra"] == "disco"


def test_aspas_barra_e_quebra_de_linha_viram_escape_do_applescript(cena):
    evento = {**EVENTO, "mensagem": 'pasta "C:\\dados\\" cheia\nlinha 2\r\nlinha 3'}
    comandos = cena.avisar("darwin", evento)
    assert comandos == [["osascript", "-e",
                         r'display notification "pasta \"C:\\dados\\\" cheia\nlinha 2\nlinha 3"'
                         r' with title "delegation-core: critico"']]
    # cada `-e` e uma linha de script (man osascript): nenhuma quebra de linha crua
    assert "\n" not in comandos[0][2] and "\r" not in comandos[0][2]


@pytest.mark.parametrize("mensagem", [
    '" & (do shell script "id") & "',
    '\\" & (do shell script "id") & \\"',
    "termina em barra \\",
    'termina em barra e aspa \\"',
    "barra e n, que nao e quebra de linha: \\n",
    '"',
    "\\",
    "",
    "aspas tipograficas \u201cnao\u201d fecham o literal, nem ¬ continua a linha",
    'varias\nlinhas\tcom tab e "aspas"',
], ids=lambda m: repr(m)[:40])
def test_texto_hostil_fica_dentro_do_literal(cena, mensagem):
    evento = {**EVENTO, "mensagem": mensagem, "severidade": 'gra"ve\\'}
    (comando,) = cena.avisar("darwin", evento)
    assert comando[:2] == ["osascript", "-e"] and len(comando) == 3
    lida, titulo = _ler_script(comando[2])
    assert lida == mensagem.replace("\r\n", "\n")
    assert titulo == 'delegation-core: gra"ve\\'


def test_byte_nulo_sai_do_texto(cena):
    """Um NUL nao cabe em argumento de processo: `subprocess.run` levantaria ValueError."""
    (comando,) = cena.avisar("darwin", {**EVENTO, "mensagem": "antes\x00depois"})
    assert _ler_script(comando[2])[0] == "antesdepois"


def test_sem_osascript_no_path_nao_levanta_e_diz_no_log(cena, caplog):
    cena.estado["no_path"] = set()
    with caplog.at_level(logging.INFO, logger="vigia"):
        assert cena.avisar("darwin") == []
    assert len(caplog.records) == 1 and "osascript" in caplog.records[0].getMessage()
    assert cena.log.exists()


@pytest.mark.parametrize("plataforma", ["darwin", "linux"])
@pytest.mark.parametrize("erro", [
    FileNotFoundError(2, "No such file or directory"),
    PermissionError(13, "Permission denied"),
    subprocess.TimeoutExpired(cmd="x", timeout=5),
    ValueError("embedded null byte"),
], ids=lambda e: type(e).__name__)
def test_falha_ao_chamar_o_executavel_nao_levanta(cena, plataforma, erro):
    cena.estado["erro"] = erro
    # dois eventos: a falha do primeiro nao impede a tentativa do segundo
    assert len(cena.avisar(plataforma, EVENTO, {**EVENTO, "tipo": "resolvido"})) == 2
    assert len(cena.log.read_text(encoding="utf-8").splitlines()) == 2


# ── Windows ─────────────────────────────────────────────────────────────────

def test_no_windows_nao_ha_aviso_e_o_log_diz_isso_uma_vez(cena, caplog):
    with caplog.at_level(logging.INFO, logger="vigia"):
        assert cena.avisar("win32") == []
        assert cena.avisar("win32") == []
        assert cena.avisar("win32", EVENTO, EVENTO) == []
    assert len(caplog.records) == 1, [r.getMessage() for r in caplog.records]
    assert "alertas.log" in caplog.records[0].getMessage()
    # os alertas continuam todos no arquivo
    assert len(cena.log.read_text(encoding="utf-8").splitlines()) == 4


def test_no_windows_um_notify_send_no_path_nao_e_usado(cena):
    """Sem aviso no Windows, por enquanto: nada e chamado, nem um executavel de mesmo nome no PATH."""
    assert cena.avisar("win32") == []


# ── Linux e os demais: como era ─────────────────────────────────────────────

def test_no_linux_continua_o_notify_send(cena):
    comandos = cena.avisar("linux", EVENTO, {**EVENTO, "tipo": "resolvido", "mensagem": 'voltou "ok"'})
    assert comandos == [
        ["notify-send", "-a", "delegation-core", "-u", "critical", "delegation-core: critico", "3 GB livres"],
        ["notify-send", "-a", "delegation-core", "-u", "normal", "delegation-core: resolvido", 'voltou "ok"'],
    ]


def test_no_linux_sem_notify_send_o_log_diz_uma_vez(cena, caplog):
    cena.estado["no_path"] = set()
    with caplog.at_level(logging.INFO, logger="vigia"):
        assert cena.avisar("linux") == []
        assert cena.avisar("linux") == []
    assert len(caplog.records) == 1 and "notify-send" in caplog.records[0].getMessage()


@pytest.mark.parametrize("plataforma", ["darwin", "linux", "win32"])
def test_alertas_desktop_desligado_nao_chama_nem_avisa(cena, caplog, plataforma):
    with caplog.at_level(logging.INFO, logger="vigia"):
        assert cena.avisar(plataforma, desktop=False) == []
    assert caplog.records == []
    assert cena.log.exists()
