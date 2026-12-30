"""A raiz do vault nao se recria depois de uma troca de nome da pasta (raiz_vault.py).

Medido em 10/12/2026 no master 5fb432c, com HOME falso: depois de renomear a
pasta do vault, o gancho de fim de sessao recriou `Business_Vault/` so com
`Sessions/`, e o organizador a recriou com `_inbox`, `_processed` e `_failed`.
Num Mac, em 24/11/2026, um vault novo e vazio foi movido por cima do antigo
depois de uma troca de nome, e o antigo se perdeu.

Cada caso abaixo troca o nome da pasta e confere que o caminho antigo continua
sem existir. Os controles, com o vault no lugar, provam que o teste alcanca a
gravacao: sem eles, um caminho que falhasse por outro motivo passaria verde.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import historico_vault, notewriter, organizer, raiz_vault, session, vigia
from delegation_core import restaurar_nota
from delegation_core.config import Config

HOOK = Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "hooks" / "session_export.py"
PASTAS = ["Projects", "Sessions", "Reference"]


@pytest.fixture
def renomeado(tmp_path):
    """Um vault com uma nota, e o mesmo vault depois da troca de nome da pasta."""
    vault = tmp_path / "OneDrive" / "Business_Vault"
    (vault / "Reference").mkdir(parents=True)
    (vault / "Reference" / "nota-antiga.md").write_text("# nota antiga\n", encoding="utf-8")
    novo = vault.with_name("Business_Vault-renomeado")
    return SimpleNamespace(vault=vault, novo=novo, tmp=tmp_path)


def _trocar_nome(r) -> None:
    os.rename(r.vault, r.novo)
    assert not r.vault.exists()


class _VaultFalso:
    """So o que create_note e session.export usam do VaultManager."""

    def __init__(self, cfg):
        self.cfg = cfg

    def index_note(self, content, metadata):
        return True

    def stamp_indexed(self, rel_paths):
        return len(rel_paths)

    def search(self, *a, **kw):
        return []


# ── gancho de fim de sessao ────────────────────────────────────────────────

@pytest.fixture
def gancho(renomeado, monkeypatch):
    spec = importlib.util.spec_from_file_location("session_export_vault_ausente", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    config = renomeado.tmp / "config.json"
    config.write_text(json.dumps({"vault_path": str(renomeado.vault), "vault_folders": PASTAS}),
                      encoding="utf-8")
    monkeypatch.setattr(mod, "CONFIG_PATH", config)
    monkeypatch.setattr(mod, "_trigger_reindex", lambda: False)
    transcrito = renomeado.tmp / "t.jsonl"
    transcrito.write_text(
        json.dumps({"type": "user", "timestamp": "2026-11-24T20:40:00Z",
                    "message": {"role": "user", "content": "oi"}}) + "\n"
        + json.dumps({"type": "assistant", "timestamp": "2026-11-24T20:41:00Z",
                      "message": {"role": "assistant", "content": "ola"}}) + "\n",
        encoding="utf-8")
    entrada = json.dumps({"transcript_path": str(transcrito), "session_id": "abcdef12-teste"})
    return SimpleNamespace(mod=mod, entrada=entrada)


def test_gancho_nao_recria_o_vault_depois_da_troca_de_nome(renomeado, gancho, capsys):
    _trocar_nome(renomeado)
    assert gancho.mod.main(gancho.entrada) == 0
    assert not renomeado.vault.exists()
    erro = capsys.readouterr().err
    assert str(renomeado.vault) in erro and "not recreating" in erro
    # o vault renomeado tambem nao recebeu nada
    assert sorted(p.name for p in renomeado.novo.iterdir()) == ["Reference"]


def test_gancho_com_o_vault_no_lugar_grava_o_transcrito(renomeado, gancho):
    assert gancho.mod.main(gancho.entrada) == 0
    assert (renomeado.vault / "Sessions" / "transcript-abcdef12.md").is_file()


def test_gancho_ainda_cria_sessions_num_vault_que_existe(renomeado, gancho):
    """So a raiz nao nasce: a subpasta de um vault que existe continua sendo criada."""
    assert not (renomeado.vault / "Sessions").exists()
    gancho.mod.main(gancho.entrada)
    assert (renomeado.vault / "Sessions").is_dir()


# ── organizador ────────────────────────────────────────────────────────────

def _organizar(vault: Path) -> dict:
    cfg = SimpleNamespace(vault=vault)
    return asyncio.run(organizer.run(None, SimpleNamespace(cfg=cfg)))


def test_organizador_nao_recria_o_vault(renomeado):
    _trocar_nome(renomeado)
    r = _organizar(renomeado.vault)
    assert r["vault_missing"] is True and str(renomeado.vault) in r["error"]
    assert not renomeado.vault.exists()


def test_organizador_com_o_vault_no_lugar_cria_as_pastas_dele(renomeado):
    r = _organizar(renomeado.vault)
    assert "vault_missing" not in r
    assert all((renomeado.vault / d).is_dir() for d in ("_inbox", "_processed", "_failed"))


def test_ciclo_de_manutencao_nao_repara_vault_ausente(renomeado, monkeypatch):
    """O reparo reescreveria nota a nota, pelo modelo local, um vault que nao esta la."""
    import delegation_core.server as server

    chamadas = []

    async def reparo(*a, **kw):
        # registra em vez de levantar: o ciclo engole excecao do reparo (vira aviso no log)
        chamadas.append(1)
        return {"healed": 0, "failed": 0, "remaining": 0}

    monkeypatch.setattr(server, "_heal_notes", reparo)
    cfg = SimpleNamespace(vault=renomeado.vault, heal_per_run=10)
    asyncio.run(server._full_maintenance_cycle(None, SimpleNamespace(cfg=cfg)))
    assert chamadas == [1]  # controle: com o vault no lugar, o reparo roda
    _trocar_nome(renomeado)
    r = asyncio.run(server._full_maintenance_cycle(None, SimpleNamespace(cfg=cfg)))
    assert r["vault_missing"] is True and not renomeado.vault.exists()
    assert chamadas == [1]


# ── write_note e export_session ────────────────────────────────────────────

def _cfg(vault: Path) -> Config:
    return Config(vault_path=str(vault), vault_folders=PASTAS)


def test_create_note_nao_recria_o_vault(renomeado):
    _trocar_nome(renomeado)
    r = notewriter.create_note(_VaultFalso(_cfg(renomeado.vault)), "Projects", "Uma nota", "texto")
    assert str(renomeado.vault) in r["error"]
    assert not renomeado.vault.exists()


def test_create_note_com_o_vault_no_lugar_cria_a_pasta_da_nota(renomeado, monkeypatch):
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **kw: None)
    r = notewriter.create_note(_VaultFalso(_cfg(renomeado.vault)), "Projects", "Uma nota", "texto")
    assert "error" not in r
    assert (renomeado.vault / "Projects").is_dir()


def test_export_session_nao_recria_o_vault(renomeado):
    _trocar_nome(renomeado)
    r = session.export(_VaultFalso(_cfg(renomeado.vault)), "Sessao", "resumo")
    assert str(renomeado.vault) in r["error"]
    assert not renomeado.vault.exists()



@pytest.mark.parametrize("escrever", ["create_note", "export"])
def test_vault_path_vazio_nao_grava_na_pasta_atual(tmp_path, monkeypatch, escrever):
    """vault_path vazio e `Path(".")`, que existe: create_note gravava `Projects/<data>-<titulo>.md`
    na pasta atual e respondia ok (13/12/2026). Agora e erro e nada nasce no cwd."""
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **kw: None)
    vault = _VaultFalso(_cfg(Path("")))
    assert str(vault.cfg.vault) == "."
    if escrever == "create_note":
        r = notewriter.create_note(vault, "Projects", "Uma nota", "texto")
    else:
        r = session.export(vault, "Sessao", "resumo")
    assert "vault_path is empty" in r.get("error", ""), r
    assert list(cwd.iterdir()) == []


@pytest.mark.parametrize("valor", [".", "./"])
def test_vault_path_ponto_e_recusado_com_a_mensagem_certa(tmp_path, monkeypatch, valor):
    """"." no config e a pasta atual do processo, como o vazio: recusado, e a mensagem nao diz so
    "empty" para quem escreveu "." (revisao do porte no Office, 13/12/2026)."""
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **kw: None)
    r = notewriter.create_note(_VaultFalso(_cfg(Path(valor))), "Projects", "Uma nota", "texto")
    assert "vault_path is empty or '.'" in r.get("error", ""), r
    assert list(cwd.iterdir()) == []


def test_alerta_com_vault_path_vazio(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert not raiz_vault.presente(Path(""))
    ctx = SimpleNamespace(cfg=SimpleNamespace(vault=Path("")))
    d = vigia.regra_vault_ausente(ctx)
    assert [x.sujeito for x in d] == ["vault"] and "vault_path is empty" in d[0].mensagem


def test_export_session_com_o_vault_no_lugar_grava(renomeado):
    r = session.export(_VaultFalso(_cfg(renomeado.vault)), "Sessao", "resumo")
    assert r.get("status") == "ok"
    assert (renomeado.vault / "Sessions").is_dir()


# ── agenda e alertas ───────────────────────────────────────────────────────

class _VaultDoVigia:
    def __init__(self, cfg):
        self.cfg = cfg

    def get_health_summary(self):
        return {}

    def reindex_vault(self, force=False):
        return 0


@pytest.fixture
def v(renomeado):
    conf = renomeado.tmp / "conf"
    conf.mkdir()
    cfg = SimpleNamespace(vault=renomeado.vault, vault_folders=PASTAS, historico_enabled=True,
                          alerta_indice_atrasado=1, alerta_processo_parado_dias=14,
                          alertas_desktop=False, agenda_tarefas=None,
                          graphs_registry_path=conf / "graphs_registry.json")
    historico_vault._INSTANCIAS.clear()
    yield vigia.Vigia(cfg, _VaultDoVigia(cfg), config_dir=conf)
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


def test_agenda_pula_as_tarefas_do_vault_quando_ele_falta(renomeado, v):
    _trocar_nome(renomeado)
    for nome, t in v.agenda.tarefas.items():
        if t.acao in vigia.ACOES_SEM_VAULT:
            continue
        r = v.rodar(nome)
        assert r == {"skipped": "vault_missing", "task": nome, "vault": str(renomeado.vault)}, nome
        # nao conta como execucao nem como falha
        assert "ultima_execucao" not in v.agenda.estado(nome), nome
    assert not renomeado.vault.exists()


def test_agenda_ainda_avalia_os_alertas_com_o_vault_ausente(renomeado, v):
    _trocar_nome(renomeado)
    r = v.rodar("alertas")
    assert r["ultimo_status"] == "ok", r.get("ultimo_erro")
    assert not renomeado.vault.exists()


def test_agenda_com_o_vault_no_lugar_roda(renomeado, v):
    r = v.rodar("historico-horario")
    assert r["ultimo_status"] == "ok" and r["ultimo_resultado"]["novas"] == 1


def test_alerta_vault_ausente(renomeado, v):
    assert raiz_vault.presente(renomeado.vault)
    assert vigia.regra_vault_ausente(v.contexto()) == []
    _trocar_nome(renomeado)
    d = vigia.regra_vault_ausente(v.contexto())
    assert [x.sujeito for x in d] == ["vault"]
    assert str(renomeado.vault) in d[0].mensagem and d[0].detalhe == {"vault": str(renomeado.vault)}


def test_nenhuma_regra_quebra_com_o_vault_ausente(renomeado, v):
    """A avaliacao inteira roda sem o vault: so a regra nova fala dele, e e critica."""
    _trocar_nome(renomeado)
    r = v.alertas.avaliar(v.contexto())
    regras = {a["regra"] for a in r["abertos"] + r["pendentes"]}
    quebradas = [a["mensagem"] for a in r["abertos"] + r["pendentes"] if a["regra"] == "regra_quebrada"]
    assert quebradas == []
    assert "vault_ausente" in regras
    a = next(a for a in r["abertos"] + r["pendentes"] if a["regra"] == "vault_ausente")
    assert a["severidade"] == "critico"



def test_regra_disco_cala_com_o_vault_ausente(renomeado, v, monkeypatch):
    """Antes levantava FileNotFoundError no disk_usage e o motor a marcava como quebrada."""
    monkeypatch.setattr(vigia.shutil, "disk_usage",
                        lambda p: SimpleNamespace(total=100e9, free=1e9, used=99e9))
    assert len(vigia.regra_disco(v.contexto())) == 1  # controle: com o vault no lugar, dispara
    _trocar_nome(renomeado)
    assert vigia.regra_disco(v.contexto()) == []


# ── abrir o indice ────────────────────────────────

def _vault_manager(vault, monkeypatch):
    import delegation_core.vault as vm
    from delegation_core.config import Config

    # o modelo de embedding nao importa aqui: a guarda roda antes dele, e sem a guarda
    # o mkdir tambem vem antes dele. Falhar rapido evita baixar o BGE no teste.
    monkeypatch.setattr(vm, "make_bge_embedding_function",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem BGE no teste")))
    cfg = Config(vault_path=str(vault), index_backend="sqlite", engine_mode="agent")
    return vm.VaultManager(cfg)


@pytest.fixture
def vault_local(tmp_path):
    """Vault fora de pasta sincronizada: e ai que o indice mora dentro dele (.indice_sqlite).
    Num vault em pasta de nuvem (o `renomeado` acima) o indice vai para a pasta de estado."""
    vault = tmp_path / "Documentos" / "Vault"
    (vault / "Reference").mkdir(parents=True)
    return vault


def test_abrir_o_indice_nao_recria_o_vault(vault_local, monkeypatch):
    """O mkdir com parents do _init recriava a raiz ausente so com .indice_sqlite (medido em
    10/12/2026)."""
    os.rename(vault_local, vault_local.with_name("Vault-renomeado"))
    v = _vault_manager(vault_local, monkeypatch)
    assert v.cfg.index_dir.parent == vault_local
    v._init()
    assert not vault_local.exists()
    assert not v._initialized
    assert "does not exist" in (v.init_error or "")


def test_abrir_o_indice_com_o_vault_no_lugar_passa_da_guarda(vault_local, monkeypatch):
    v = _vault_manager(vault_local, monkeypatch)
    v._init()
    assert (vault_local / ".indice_sqlite").is_dir()
    assert "sem BGE no teste" in (v.init_error or "")


# ── memoria do Paperclip e historico ─────────────────────────────────────────────

def test_memoria_do_paperclip_nao_recria_o_vault(vault_local, monkeypatch):
    import json as _json
    from delegation_core import adaptador_paperclip as ap, server

    cfg = SimpleNamespace(vault=vault_local, vault_folders=["Reference"], redigir_segredos=True,
                          paperclip_memory_folder="Reference", historico_enabled=False)
    v = SimpleNamespace(cfg=cfg, index_note=lambda *a: True, stamp_indexed=lambda *a: None)
    os.rename(vault_local, vault_local.with_name("Vault-renomeado"))
    with pytest.raises(raiz_vault.VaultAusente):
        ap.capture(v, {"companyId": "acme"}, None, {"text": "x"})
    monkeypatch.setattr(server, "_vault", v)
    r = _json.loads(server.memory_capture(scope={"companyId": "acme"}, payload={"text": "x"}))
    assert r["error_type"] == "unavailable" and "does not exist" in r["error"]
    assert not vault_local.exists()


def test_restaurar_do_historico_nao_recria_o_vault(vault_local, tmp_path):
    estado = tmp_path / "estado-historico"
    (vault_local / "Fixes").mkdir()
    (vault_local / "Fixes" / "a.md").write_text("versao original\n", encoding="utf-8")
    cfg = SimpleNamespace(vault=vault_local, vault_folders=["Fixes"], historico_enabled=True,
                          historico_path=str(estado), redigir_segredos=True)
    v = SimpleNamespace(cfg=cfg, index_note=lambda *a: True, stamp_indexed=lambda *a: None)
    historico_vault._INSTANCIAS.clear()
    try:
        historico_vault.fotografar(cfg)
        os.rename(vault_local, vault_local.with_name("Vault-renomeado"))
        r = restaurar_nota.restaurar(v, "Fixes/a.md", 1)
    finally:
        for h in historico_vault._INSTANCIAS.values():
            h.fechar()
        historico_vault._INSTANCIAS.clear()
    assert "does not exist" in r.get("error", ""), r
    assert not vault_local.exists()
