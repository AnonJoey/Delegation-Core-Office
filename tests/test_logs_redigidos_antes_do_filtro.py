"""The `logs` filter ran on the raw line, before redaction: a read-scope token could rebuild a secret one
character at a time from which filters matched (review of 2026-12-25)."""

from __future__ import annotations


from delegation_core import registros
from delegation_core.config import Config

TOKEN_GITHUB = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


# ---------------------------------------------------------------- A7: logs redigidos antes do filtro

def test_o_filtro_do_log_nao_ve_o_segredo_cru(tmp_path):
    (tmp_path / "server.log").write_text(
        f"2026-12-25 10:00:00,000 [ERROR] clone falhou: https://x:{TOKEN_GITHUB}@github.com/repo\n", encoding="utf-8")
    # antes: o filtro pelo prefixo do segredo achava a linha, e a ausencia de resultado dizia qual letra nao era
    for prefixo in ("ghp_A", "ghp_A1b2", TOKEN_GITHUB[:20]):
        assert registros.ler(tmp_path, "server", filtro=prefixo)["linhas"] == [], prefixo
    r = registros.ler(tmp_path, "server", filtro="clone falhou")
    assert len(r["linhas"]) == 1 and TOKEN_GITHUB not in r["linhas"][0]
    assert r["segredos_cobertos"] == {"github": 1}


def test_os_tokens_de_cliente_entram_na_lista_do_logs():
    cfg = Config(server_token="m" * 32, client_tokens={"a": {"token": "c" * 32, "scope": "read"}, "b": "d" * 32})
    assert set(registros.segredos_do_config(cfg)) == {"m" * 32, "c" * 32, "d" * 32}
