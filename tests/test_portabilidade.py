"""Export sem segredo, import com plano, troca de caminho, backup antes de sobrescrever."""

from __future__ import annotations

import json
import zipfile
from types import SimpleNamespace

import pytest

from delegation_core import config, portabilidade


@pytest.fixture
def instalacao(tmp_path):
    vault = tmp_path / "home_a" / "vault"
    (vault / "Decisions").mkdir(parents=True)
    (vault / "Decisions" / "d.md").write_text("# d\n")
    (vault / ".obsidian").mkdir()
    (vault / ".obsidian" / "x.md").write_text("oculto")
    cfg = config.Config(vault_path=str(vault), server_token="TOKEN-SECRETO",
                        client_tokens={"codex": {"token": "TOKEN-CLIENTE-CODEX", "scope": "read"}})
    cfg.save()
    reg = {str(tmp_path / "home_a" / "docs"): {"files": 3}}
    (config.CONFIG_DIR / "ingested_sources.json").write_text(json.dumps(reg))
    (config.CONFIG_DIR / "avaliacao").mkdir()
    (config.CONFIG_DIR / "avaliacao" / "consultas.json").write_text("[]")
    return tmp_path, vault


def test_export_tira_segredo(instalacao, tmp_path):
    r = portabilidade.exportar(tmp_path / "pac.zip")
    assert set(r["scrubbed_keys"]) == {"server_token", "client_tokens"}
    with zipfile.ZipFile(tmp_path / "pac.zip") as z:
        tudo = b"".join(z.read(n) for n in z.namelist())
        nomes = set(z.namelist())
    assert b"TOKEN-SECRETO" not in tudo and b"TOKEN-CLIENTE-CODEX" not in tudo
    assert {"manifest.json", "config.json", "state/ingested_sources.json",
            "state/avaliacao/consultas.json"} <= nomes
    assert not any(n.startswith("vault/") for n in nomes)


def test_export_com_vault_pula_oculto(instalacao, tmp_path):
    r = portabilidade.exportar(tmp_path / "pac.zip", com_vault=True)
    assert r["vault_notes"] == 1


def test_import_sem_apply_nao_escreve_e_com_apply_guarda_o_anterior(instalacao, tmp_path):
    base, vault = instalacao
    portabilidade.exportar(tmp_path / "pac.zip")
    antigo, novo = str(base / "home_a"), str(base / "home_b")
    reg_antes = (config.CONFIG_DIR / "ingested_sources.json").read_text()
    r = portabilidade.importar(tmp_path / "pac.zip", [(antigo, novo)])
    assert not r["applied"] and (config.CONFIG_DIR / "ingested_sources.json").read_text() == reg_antes
    assert {p["action"] for p in r["plan"]} == {"replace"}

    r = portabilidade.importar(tmp_path / "pac.zip", [(antigo, novo)], aplicar=True)
    assert r["applied"] and r["backup_dir"]
    cfg = config.Config.load()
    assert cfg.vault_path == str(base / "home_b" / "vault")
    assert cfg.server_token == "TOKEN-SECRETO", "o segredo da maquina de destino fica"
    reg = json.loads((config.CONFIG_DIR / "ingested_sources.json").read_text())
    assert list(reg) == [str(base / "home_b" / "docs")]
    from pathlib import Path
    assert json.loads((Path(r["backup_dir"]) / "ingested_sources.json").read_text()) == json.loads(reg_antes)


def test_troca_de_prefixo_nao_pega_meio_de_nome():
    m = [("/home/a", "/home/b")]
    assert portabilidade._trocar("/home/ab/x", m) == "/home/ab/x"
    assert portabilidade._trocar("/home/a/x", m) == "/home/b/x"
    assert portabilidade._trocar({"/home/a": ["/home/a/y"]}, m) == {"/home/b": ["/home/b/y"]}


def test_pacote_adulterado_e_recusado(instalacao, tmp_path):
    portabilidade.exportar(tmp_path / "pac.zip")
    with zipfile.ZipFile(tmp_path / "pac.zip") as z:
        itens = {n: z.read(n) for n in z.namelist()}
    itens["config.json"] = itens["config.json"].replace(b"vault", b"VAULT")
    with zipfile.ZipFile(tmp_path / "ruim.zip", "w") as z:
        for n, b in itens.items():
            z.writestr(n, b)
    with pytest.raises(ValueError, match="checksum"):
        portabilidade.importar(tmp_path / "ruim.zip")


def test_caminho_que_escapa_e_recusado(tmp_path):
    man = {"format": "delegation-core-export/1", "files": {"state/../../fora.json": "x"}}
    with zipfile.ZipFile(tmp_path / "mau.zip", "w") as z:
        z.writestr("manifest.json", json.dumps(man))
    with pytest.raises(ValueError, match="unsafe"):
        portabilidade.ler_pacote(tmp_path / "mau.zip")


def test_backup_roda_e_rotaciona(instalacao):
    for _ in range(4):
        portabilidade.backup(manter=2)
    st = portabilidade.estado_backups()
    assert st["count"] == 2 and st["age_days"] == 0.0


def test_cli(instalacao, tmp_path, capsys):
    ns = SimpleNamespace
    assert portabilidade.cmd_export(ns(path=str(tmp_path / "p.zip"), with_vault=False)) == 0
    assert portabilidade.cmd_import(ns(path=str(tmp_path / "p.zip"), map=["sem-igual"], apply=False, vault="")) == 1
    assert portabilidade.cmd_import(ns(path=str(tmp_path / "p.zip"), map=None, apply=False, vault="")) == 0
    assert "dry run" in capsys.readouterr().out
    assert portabilidade.cmd_backup(ns(status=False, keep=3)) == 0


def test_import_com_vault_guarda_o_anterior_de_notas_de_mesmo_nome(instalacao, tmp_path):
    """Duas notas com o mesmo nome em pastas diferentes: a copia de seguranca guarda as duas."""
    from pathlib import Path
    _, vault = instalacao
    (vault / "Fixes").mkdir()
    (vault / "Decisions" / "README.md").write_text("decisoes v1")
    (vault / "Fixes" / "README.md").write_text("fixes v1")
    portabilidade.exportar(tmp_path / "pac.zip", com_vault=True)
    (vault / "Decisions" / "README.md").write_text("decisoes editada depois do export")
    (vault / "Fixes" / "README.md").write_text("fixes editada depois do export")

    r = portabilidade.importar(tmp_path / "pac.zip", aplicar=True, vault_destino=vault)

    copia = Path(r["backup_dir"])
    guardadas = {p.relative_to(copia).as_posix(): p.read_text() for p in copia.rglob("README.md")}
    assert guardadas == {"vault/Decisions/README.md": "decisoes editada depois do export",
                         "vault/Fixes/README.md": "fixes editada depois do export"}
    assert (vault / "Decisions" / "README.md").read_text() == "decisoes v1"



@pytest.mark.parametrize("cfg", [{"engine_mode": "agent"}, {"vault_path": ""}, {"vault_path": None}])
def test_export_com_vault_sem_vault_path_nao_empacota_a_pasta_atual(cfg, tmp_path, monkeypatch, capsys):
    """`vault_path` vazio ou ausente nao pode virar Path(""), que e a pasta de onde o comando rodou."""
    solta = tmp_path / "pasta-qualquer"
    (solta / "sub").mkdir(parents=True)
    (solta / "nota.md").write_text("nao e do vault")
    (solta / "sub" / "outra.md").write_text("tambem nao")
    monkeypatch.chdir(solta)
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config.CONFIG_FILE.write_text(json.dumps(cfg))

    codigo = portabilidade.cmd_export(SimpleNamespace(path=str(tmp_path / "p.zip"), with_vault=True))

    with zipfile.ZipFile(tmp_path / "p.zip") as z:
        nomes = z.namelist()
        manifesto = json.loads(z.read("manifest.json"))
    assert codigo == 0
    assert [n for n in nomes if n.startswith("vault/")] == []
    assert manifesto["source_vault"] == ""
    assert "no vault note was packed" in capsys.readouterr().out


def test_barra_no_fim_do_map_nao_muda_o_resultado(instalacao, tmp_path):
    for antigo, novo in (("/home/a/vault/", "/home/b/vault/"), ("/home/a/vault/", "/home/b/vault"),
                         ("/home/a/vault", "/home/b/vault/")):
        m = [(antigo, novo)]
        assert portabilidade._trocar(["/home/a/vault", "/home/a/vault/x", "/home/a/vault2"], m) == [
            "/home/b/vault", "/home/b/vault/x", "/home/a/vault2"], (antigo, novo)
    assert portabilidade._trocar("/x", [("/", "/mnt")]) == "/mnt/x"


@pytest.mark.parametrize("antigo, novo, valor, esperado", [
    ("C:\\Users\\me\\", "/home/me/", "C:\\Users\\me\\Vault", "/home/me/Vault"),
    ("C:\\Users\\me", "/home/me", "C:\\Users\\me\\a\\b", "/home/me/a/b"),
    ("/a", "C:\\", "/a", "C:\\"),
    ("/a/", "C:\\", "/a/x/y", "C:\\x\\y"),
    ("/a/", "/", "/a/x", "/x"),
    ("/a/", "/", "/a", "/"),
    ("/", "/mnt", "", ""),
])
def test_map_entre_sistemas_e_raizes(antigo, novo, valor, esperado):
    assert portabilidade._trocar(valor, [(antigo, novo)]) == esperado
