"""O hook de inicio de sessao dava por visto o que ainda nao tinha disparado nada.

`main()` gravava a marca do inbox e o `last_check` no fim de toda sessao, inclusive
quando o disparo tinha sido pulado pela espera de 30 minutos. Um arquivo que chega
ao `_inbox` e e visto por uma sessao aberta dentro da espera ficava com a marca
gravada: uma hora, dez horas ou dois dias depois o inbox "nao tinha mudado" e a
manutencao nao disparava mais, com o arquivo ainda la. O mesmo com a nota nova vista
dentro da espera do reindex: o `last_check` andava, a nota deixava de ser "nova" e o
reindex de garantia nunca saia para ela.

O relogio do hook e o de verdade; o que os testes mexem e o estado gravado (ha
quanto tempo foi o ultimo disparo), como o test_hook_inbox_laco.py ja faz. Nenhuma
espera.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "hooks" / "session_start_brief.py"
DEZ_MIN, UMA_HORA = 600, 3600


@pytest.fixture(scope="module")
def hook():
    spec = importlib.util.spec_from_file_location("session_start_brief", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Cenario:
    def __init__(self, hook, tmp_path, monkeypatch):
        self.hook = hook
        self.vault = tmp_path / "vault"
        (self.vault / "Reference").mkdir(parents=True)
        (self.vault / "_inbox").mkdir()
        self.estado = tmp_path / "brief.json"
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"vault_path": str(self.vault), "vault_folders": ["Reference"]}),
                       encoding="utf-8")
        monkeypatch.setattr(hook, "STATE_PATH", self.estado)
        monkeypatch.setattr(hook, "CONFIG_PATH", cfg)
        # Nada da maquina entra no brief: nem o daemon remoto, nem os processos, nem a atencao.
        monkeypatch.setattr(hook, "CLAUDE_JSON_PATH", tmp_path / "sem-claude.json")
        monkeypatch.setattr(hook, "PROCESSOS_PATH", tmp_path / "sem-processos.json")
        monkeypatch.setattr(hook, "ATENCAO_PATH", tmp_path / "sem-atencao.json")
        self.disparos = {"manutencao": 0, "reindex": 0}
        self.disponivel = {"manutencao": True, "reindex": True}
        monkeypatch.setattr(hook, "_trigger_maintenance", lambda: self._disparar("manutencao"))
        monkeypatch.setattr(hook, "_trigger_reindex", lambda: self._disparar("reindex"))
        # Uma sessao anterior, ha uma hora: nao e a primeira execucao.
        self.estado.write_text(json.dumps({"last_check": time.time() - UMA_HORA}), encoding="utf-8")

    def _disparar(self, qual: str) -> bool:
        if not self.disponivel[qual]:
            return False
        self.disparos[qual] += 1
        return True

    def lido(self) -> dict:
        return json.loads(self.estado.read_text(encoding="utf-8"))

    def sessao(self, manutencao_ha: float = 10 * UMA_HORA, reindex_ha: float = 10 * UMA_HORA) -> str:
        """Uma sessao. So mexe em ha quanto tempo foram os ultimos disparos; o resto do
        estado e o que a sessao anterior gravou."""
        atual = self.lido()
        atual["last_maintenance_trigger"] = time.time() - manutencao_ha
        atual["last_reindex_trigger"] = time.time() - reindex_ha
        self.estado.write_text(json.dumps(atual), encoding="utf-8")
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.hook.main()
        return saida.getvalue()

    def nota(self, nome: str, ha: float = 60) -> Path:
        """Uma nota escrita ha `ha` segundos (depois da sessao anterior, antes da proxima)."""
        f = self.vault / "Reference" / nome
        f.write_text("# nota\n", encoding="utf-8")
        quando = time.time() - ha
        os.utime(f, (quando, quando))
        return f


@pytest.fixture
def c(hook, tmp_path, monkeypatch):
    return _Cenario(hook, tmp_path, monkeypatch)


# ── inbox ────────────────────────────────────────────────────────────────────

def test_arquivo_visto_dentro_da_espera_dispara_quando_a_espera_passa(c):
    (c.vault / "_inbox" / "contrato.md").write_text("# contrato\n", encoding="utf-8")

    c.sessao(manutencao_ha=DEZ_MIN)          # a manutencao rodou ha 10 min: fica para depois
    assert c.disparos["manutencao"] == 0

    c.sessao(manutencao_ha=UMA_HORA)         # uma hora depois o arquivo continua la
    assert c.disparos["manutencao"] == 1, "o arquivo visto dentro da espera nunca mais disparou a manutencao"

    c.sessao(manutencao_ha=10 * UMA_HORA)    # e o mesmo inbox, ja tentado, nao dispara de novo
    assert c.disparos["manutencao"] == 1


def test_inbox_cujo_disparo_nao_saiu_fica_para_a_proxima_sessao(c):
    """`_trigger_maintenance` devolve False com a sentinela `no_auto_reindex` ou sem o executavel."""
    (c.vault / "_inbox" / "contrato.md").write_text("# contrato\n", encoding="utf-8")
    c.disponivel["manutencao"] = False
    c.sessao()
    assert c.disparos["manutencao"] == 0

    c.disponivel["manutencao"] = True
    c.sessao()
    assert c.disparos["manutencao"] == 1


def test_inbox_esvaziado_zera_a_marca(c):
    doc = c.vault / "_inbox" / "contrato.md"
    doc.write_text("# contrato\n", encoding="utf-8")
    carimbo = doc.stat().st_mtime
    c.sessao()
    assert c.disparos["manutencao"] == 1

    doc.unlink()
    c.sessao()
    assert c.lido()["inbox_marca"] == ""

    # O mesmo arquivo, com a mesma data, de volta: e material para processar de novo.
    doc.write_text("# contrato\n", encoding="utf-8")
    os.utime(doc, (carimbo, carimbo))
    c.sessao()
    assert c.disparos["manutencao"] == 2


# ── reindex de garantia ──────────────────────────────────────────────────────

def test_nota_vista_dentro_da_espera_do_reindex_dispara_quando_a_espera_passa(c):
    c.nota("decisao.md")

    c.sessao(reindex_ha=DEZ_MIN)
    assert c.disparos["reindex"] == 0

    c.sessao(reindex_ha=UMA_HORA)
    assert c.disparos["reindex"] == 1, "a nota vista dentro da espera nunca mais disparou o reindex"

    c.sessao(reindex_ha=10 * UMA_HORA)       # ja coberta pelo disparo: nao e mais nota nova
    assert c.disparos["reindex"] == 1


def test_o_last_check_so_anda_quando_nao_ficou_disparo_para_depois(c):
    antes = c.lido()["last_check"]
    c.nota("decisao.md")

    c.sessao(reindex_ha=DEZ_MIN)
    assert c.lido()["last_check"] == antes, "a sessao dentro da espera nao pode dar a nota por vista"

    c.sessao(reindex_ha=UMA_HORA)
    assert c.lido()["last_check"] > antes


def test_sem_nota_nova_o_last_check_anda_como_sempre(c):
    antes = c.lido()["last_check"]

    c.sessao(reindex_ha=DEZ_MIN)

    assert c.lido()["last_check"] > antes and c.disparos == {"manutencao": 0, "reindex": 0}


def test_primeira_execucao_grava_a_linha_de_base(c):
    c.estado.unlink()
    c.nota("antiga.md")

    c.hook.main()

    assert c.lido()["last_check"] > 0 and c.disparos["reindex"] == 0
