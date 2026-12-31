"""O cabecalho do transcrito bruto: sem travessao e com a data do momento da exportacao.

Dois defeitos achados em 02/12/2026 num transcrito exportado nesse dia:

1. O hook escrevia travessao no titulo ("# Session transcript" seguido do
   travessao e do id) e na marca de corte das mensagens longas. Todo
   transcrito vai para o vault, e a regra de escrita do vault proibe o
   travessao; o titulo do frontmatter ja usava hifen pelo mesmo motivo.
2. "Exported automatically at" juntava a data em que a sessao COMECOU com a
   hora da exportacao. Uma sessao de 01/12 exportada em 02/12 as 14:00 saiu
   como "2026-12-01 14:00", um instante que nunca existiu.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
HOOK = RAIZ / "src" / "delegation_core" / "hooks" / "session_export.py"
TRAVESSOES = (chr(0x2014), chr(0x2013))


@pytest.fixture()
def hook():
    """Carrega o hook como modulo. Ele e stdlib-only e nao importa o pacote."""
    if not HOOK.is_file():
        pytest.skip("hooks/session_export.py nao esta neste checkout")
    spec = importlib.util.spec_from_file_location("_session_export_cabecalho", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _Relogio(datetime):
    """datetime com o agora fixo em 02/12/2026 14:00."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 2, 14, 0, 5)


def _mensagens():
    return [
        {"role": "user", "text": "vamos revisar o backlog", "ts": "2026-12-01T22:30:00Z"},
        {"role": "assistant", "text": "Lendo.", "ts": "2026-12-01T22:31:00Z"},
    ]


def test_exportado_em_usa_a_data_e_a_hora_da_exportacao(hook, monkeypatch):
    monkeypatch.setattr(hook, "datetime", _Relogio)
    md = hook._format_markdown(_mensagens(), "abcdef1234567890", "/tmp")
    linha = next(l for l in md.splitlines() if l.startswith("*Exported automatically at"))
    assert "2026-12-02 14:00" in linha
    assert "2026-12-01 14:00" not in linha
    assert "session started 2026-12-01" in linha


def test_o_frontmatter_guarda_a_data_da_sessao_e_o_instante_da_exportacao(hook, monkeypatch):
    monkeypatch.setattr(hook, "datetime", _Relogio)
    md = hook._format_markdown(_mensagens(), "abcdef1234567890", "/tmp")
    assert "\ndate: 2026-12-01\n" in md
    # com o deslocamento do fuso, para valer o mesmo instante em qualquer maquina
    assert re.search(r"^exported_at: 2026-12-02T14:00:05[+-]\d\d:\d\d$", md, re.M)


def test_cabecalho_sem_travessao(hook, monkeypatch):
    monkeypatch.setattr(hook, "datetime", _Relogio)
    md = hook._format_markdown(_mensagens(), "abcdef1234567890", "/tmp")
    assert "# Session transcript: abcdef12" in md
    for t in TRAVESSOES:
        assert t not in md


def test_marca_de_corte_sem_travessao(hook, tmp_path):
    longa = "x" * (hook.MAX_TEXT_LENGTH + 50)
    arq = tmp_path / "sessao.jsonl"
    arq.write_text(json.dumps({
        "type": "user", "timestamp": "2026-12-01T10:00:00Z",
        "message": {"role": "user", "content": longa},
    }) + "\n", encoding="utf-8")
    msgs = hook._parse_transcript(str(arq))
    assert len(msgs) == 1
    assert msgs[0]["text"].endswith("*[truncated: full text in source transcript]*")
    for t in TRAVESSOES:
        assert t not in msgs[0]["text"]


def test_o_arquivo_do_hook_nao_tem_travessao():
    """A regra vale para o texto todo do hook, comentarios inclusive."""
    if not HOOK.is_file():
        pytest.skip("hooks/session_export.py nao esta neste checkout")
    texto = HOOK.read_text(encoding="utf-8")
    for t in TRAVESSOES:
        assert t not in texto
