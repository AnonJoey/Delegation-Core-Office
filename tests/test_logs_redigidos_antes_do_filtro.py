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


# ---------------------------------------------------------------- segredo que ocupa varias linhas

CORPO_PEM = ["MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cK" + str(i) for i in range(3)]


def test_chave_privada_de_varias_linhas_sai_coberta(tmp_path):
    (tmp_path / "server.log").write_text("\n".join([
        "2026-12-25 10:00:00,000 [ERROR] falha ao ler a chave:", "-----BEGIN PRIVATE KEY-----", *CORPO_PEM,
        "-----END PRIVATE KEY-----", "2026-12-25 10:00:01,000 [INFO] seguindo", ""]), encoding="utf-8")
    r = registros.ler(tmp_path, "server")
    assert not [ln for ln in r["linhas"] if "MIIEvQ" in ln]
    assert len(r["linhas"]) == 3 and r["segredos_cobertos"] == {"chave_privada": 1}
    assert registros.ler(tmp_path, "server", filtro="MIIEvQ")["linhas"] == []
    # as linhas em volta seguem no lugar, e o nivel continua filtrando
    assert registros.ler(tmp_path, "server", nivel="INFO")["linhas"][-1].endswith("seguindo")


def test_bearer_com_o_valor_na_linha_de_baixo_sai_coberto(tmp_path):
    valor = "abcdefghijklmnopqrstuvwxyz0123456789ABCD"
    (tmp_path / "server.log").write_text(f"[ERROR] header: Authorization: Bearer\n  {valor}\n", encoding="utf-8")
    r = registros.ler(tmp_path, "server")
    assert valor not in "\n".join(r["linhas"]) and r["segredos_cobertos"] == {"bearer": 1}


def test_log_vazio_devolve_lista_vazia(tmp_path):
    (tmp_path / "server.log").write_text("", encoding="utf-8")
    assert registros.ler(tmp_path, "server")["linhas"] == []
