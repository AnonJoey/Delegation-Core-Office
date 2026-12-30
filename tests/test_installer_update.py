"""`delegation-core update`, que ate agora nao existia.

Atualizar significava reexecutar install.sh ou install.bat. Os dois tratam o
caso (fazem backup do pacote anterior, preservam config.json, re-registram o
servico), mas nenhum PARA o daemon antes de o pip escrever no venv de onde o
daemon esta rodando. No Linux e no macOS isso sobrevive e os scripts pedem ao
usuario que reinicie a mao; no Windows o pip nao substitui arquivo aberto por
outro processo, e a linha seguinte e `>nul 2>&1` sem checagem.

A ordem que este modulo impoe e o conteudo do teste: achar a fonte, recusar em
vez de adivinhar, parar, atualizar, e subir de volta MESMO SE algo no meio
falhar. Um update que quebra pela metade nao pode deixar a maquina sem servico.

Nada aqui toca pip, git, servico ou rede de verdade.
"""
from __future__ import annotations

import json
import os
import shutil
import sys

import pytest

from delegation_core import installer


# ── de onde este install veio ───────────────────────────────────────────────

def _dist_info_falso(monkeypatch, tmp_path, conteudo):
    info = tmp_path / "delegation_core-0.13.0.dist-info"
    info.mkdir(parents=True, exist_ok=True)
    if conteudo is not None:
        (info / "direct_url.json").write_text(json.dumps(conteudo), encoding="utf-8")
    monkeypatch.setattr(installer, "_dist_info", lambda: info)
    return info


def test_le_a_fonte_do_direct_url(monkeypatch, tmp_path):
    """PEP 610: o pip grava de onde instalou. Nao se adivinha por __file__."""
    fonte = tmp_path / "checkout"; fonte.mkdir()
    # O URL como o pip grava: Path.as_uri(). No Windows e `file:///C:/...`; a
    # forma antiga deste teste, f"file://{fonte}", dava `file://C:\...`, que o
    # pip nunca escreve, e por isso o CI do Windows nao via o defeito.
    _dist_info_falso(monkeypatch, tmp_path, {"url": fonte.as_uri(), "dir_info": {}})
    assert installer.source_root() == fonte


def test_le_a_fonte_com_espaco_no_caminho(monkeypatch, tmp_path):
    """as_uri() codifica o espaco como %20; a leitura precisa decodificar."""
    fonte = tmp_path / "meu checkout"; fonte.mkdir()
    url = fonte.as_uri()
    assert "%20" in url
    _dist_info_falso(monkeypatch, tmp_path, {"url": url, "dir_info": {}})
    assert installer.source_root() == fonte


def test_reconhece_instalacao_editavel(monkeypatch, tmp_path):
    fonte = tmp_path / "checkout"; fonte.mkdir()
    _dist_info_falso(monkeypatch, tmp_path,
                     {"url": fonte.as_uri(), "dir_info": {"editable": True}})
    assert installer.is_editable() is True


def test_instalado_de_um_indice_nao_tem_fonte(monkeypatch, tmp_path):
    """`pip install delegation-core` de um indice nao da diretorio de origem."""
    _dist_info_falso(monkeypatch, tmp_path,
                     {"url": "https://pypi.org/simple/delegation-core", "dir_info": {}})
    assert installer.source_root() is None


def test_direct_url_ausente_ou_corrompido_nao_explode(monkeypatch, tmp_path):
    _dist_info_falso(monkeypatch, tmp_path, None)
    assert installer.source_root() is None
    info = _dist_info_falso(monkeypatch, tmp_path, {"url": "file:///x", "dir_info": {}})
    (info / "direct_url.json").write_text("{nao e json", encoding="utf-8")
    assert installer.source_root() is None


def test_fonte_que_sumiu_do_disco_nao_e_devolvida(monkeypatch, tmp_path):
    """A pasta pode ter sido apagada depois da instalacao."""
    _dist_info_falso(monkeypatch, tmp_path,
                     {"url": (tmp_path / "ja_nao_existe").as_uri(), "dir_info": {}})
    assert installer.source_root() is None


# ── docs e hooks: o defeito que a comparacao corrige ────────────────────────

@pytest.fixture
def arvore(tmp_path, monkeypatch):
    raiz = tmp_path / "src"; (raiz / "hooks").mkdir(parents=True)
    (raiz / "AGENT_GUIDE.md").write_text("guia v2\n", encoding="utf-8")
    (raiz / "CLAUDE_SYSTEM_PROMPT.md").write_text("prompt v2\n", encoding="utf-8")
    (raiz / "hooks" / "session_export.py").write_text("# hook v2\n", encoding="utf-8")
    cfg = tmp_path / "cfg"; cfg.mkdir()
    monkeypatch.setattr(installer, "CONFIG_DIR", cfg)
    return raiz, cfg


def test_primeira_instalacao_copia(arvore):
    raiz, cfg = arvore
    r = installer.refresh_shipped_files(raiz)
    assert "AGENT_GUIDE.md" in r["installed"]
    assert (cfg / "AGENT_GUIDE.md").read_text() == "guia v2\n"


def test_arquivo_IDENTICO_nao_vira_customizacao(arvore):
    """O defeito. install.sh escrevia .dist.md sempre que o destino EXISTIA.

    Medido nesta maquina antes da correcao: AGENT_GUIDE.md e AGENT_GUIDE.dist.md
    byte a byte iguais em 35.857 bytes, e o par do CLAUDE_SYSTEM_PROMPT em
    6.148. O usuario era informado de que tinha customizado dois arquivos que
    nunca tocou, e ficava com copias redundantes para reconciliar.
    """
    raiz, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_text("guia v2\n", encoding="utf-8")   # identico

    r = installer.refresh_shipped_files(raiz)

    assert "AGENT_GUIDE.md" in r["unchanged"]
    assert "AGENT_GUIDE.md" not in r["kept_yours"]
    assert not (cfg / "AGENT_GUIDE.dist.md").exists(), "escreveu .dist para arquivo identico"


def test_arquivo_REALMENTE_customizado_e_preservado(arvore):
    raiz, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_text("meu guia traduzido\n", encoding="utf-8")

    r = installer.refresh_shipped_files(raiz)

    assert "AGENT_GUIDE.md" in r["kept_yours"]
    assert (cfg / "AGENT_GUIDE.md").read_text() == "meu guia traduzido\n", "clobberou o do usuario"
    assert (cfg / "AGENT_GUIDE.dist.md").read_text() == "guia v2\n"


def _entregue(raiz, doc, *conteudos):
    import json
    hashes = [installer.hash_do_doc(c.encode()) for c in conteudos]
    (raiz / "versoes_entregues_docs.json").write_text(json.dumps({doc: hashes}), encoding="utf-8")


def test_copia_antiga_que_nunca_foi_editada_e_atualizada(arvore):
    """26/10/2026: um CLAUDE_SYSTEM_PROMPT.md identico ao de 21/07 ficava parado, e o
    AGENT_GUIDE.md local, 81 linhas atras, e o que o CLAUDE.md global carrega em toda sessao."""
    raiz, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_text("guia v1\n", encoding="utf-8")
    _entregue(raiz, "AGENT_GUIDE.md", "guia v1\n", "guia v2\n")

    r = installer.refresh_shipped_files(raiz)

    assert "AGENT_GUIDE.md" in r["updated"] and "AGENT_GUIDE.md" not in r["kept_yours"]
    assert (cfg / "AGENT_GUIDE.md").read_text() == "guia v2\n"
    assert not (cfg / "AGENT_GUIDE.dist.md").exists()


def test_copia_com_fim_de_linha_do_windows_ainda_e_reconhecida(arvore):
    """O checkout no Windows grava CRLF; o hash do git e o do arquivo em disco nao batem sem normalizar."""
    raiz, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_bytes(b"guia v1\r\nlinha 2\r\n")
    _entregue(raiz, "AGENT_GUIDE.md", "guia v1\nlinha 2\n", "guia v2\n")

    assert "AGENT_GUIDE.md" in installer.refresh_shipped_files(raiz)["updated"]


def test_copia_editada_continua_preservada_mesmo_com_a_lista_de_versoes(arvore):
    raiz, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_text("guia v1 com a minha linha\n", encoding="utf-8")
    _entregue(raiz, "AGENT_GUIDE.md", "guia v1\n", "guia v2\n")

    r = installer.refresh_shipped_files(raiz)

    assert "AGENT_GUIDE.md" in r["kept_yours"] and not r["updated"]
    assert (cfg / "AGENT_GUIDE.md").read_text() == "guia v1 com a minha linha\n"


def test_versoes_dos_docs_cobrem_o_que_o_repo_entrega():
    """Editar um doc sem regerar o JSON deixaria o proximo update cego para a versao que acabou de sair."""
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    v = installer.versoes_entregues_dos_docs(raiz)
    assert v, "versoes_entregues_docs.json ausente ou vazio: rode scripts/regerar_versoes_dos_docs.py"
    for doc in installer.SHIPPED_DOCS:
        assert installer.hash_do_doc((raiz / doc).read_bytes()) in v.get(doc, set()), \
            f"{doc}: rode scripts/regerar_versoes_dos_docs.py"


def test_hooks_nao_sao_mais_copiados(arvore):
    """Desde a v0.15.0 os hooks rodam do pacote e sao registrados, nao copiados
    (clients.register_session_hooks). Uma arvore que ainda tenha hooks/ nao pode
    fazer o refresh voltar a copiar."""
    raiz, cfg = arvore

    r = installer.refresh_shipped_files(raiz)

    assert not any("hooks/" in x for lista in r.values() for x in lista)
    assert not (cfg / "hooks").exists()


def test_arquivo_que_nao_veio_no_pacote_e_reportado(arvore):
    raiz, _ = arvore
    (raiz / "CLAUDE_SYSTEM_PROMPT.md").unlink()
    assert "CLAUDE_SYSTEM_PROMPT.md" in installer.refresh_shipped_files(raiz)["missing"]


def test_acha_as_sobras_dist_identicas(arvore):
    _, cfg = arvore
    (cfg / "AGENT_GUIDE.md").write_text("igual\n", encoding="utf-8")
    (cfg / "AGENT_GUIDE.dist.md").write_text("igual\n", encoding="utf-8")
    (cfg / "CLAUDE_SYSTEM_PROMPT.md").write_text("a\n", encoding="utf-8")
    (cfg / "CLAUDE_SYSTEM_PROMPT.dist.md").write_text("b\n", encoding="utf-8")

    sobras = installer.stale_dist_copies()

    assert sobras == ["AGENT_GUIDE.dist.md"], "reportou um .dist que difere de verdade"


# ── update: a ordem e o que importa ─────────────────────────────────────────

@pytest.fixture
def cenario(tmp_path, monkeypatch):
    """Fonte, servico e pip falsos, com um diario da ordem das chamadas."""
    raiz = tmp_path / "src"; (raiz / "hooks").mkdir(parents=True)
    (raiz / "AGENT_GUIDE.md").write_text("guia\n", encoding="utf-8")
    monkeypatch.setattr(installer, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(installer, "source_root", lambda: raiz)
    monkeypatch.setattr(installer, "is_editable", lambda: False)
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": False})

    diario: list[str] = []
    estado = {"no_ar": True, "pip_ok": True, "stop_ok": True, "processo": True}

    class _ServicoFalso:
        @staticmethod
        def is_up(wait_seconds=0.0):
            diario.append("is_up"); return estado["no_ar"]

        @staticmethod
        def stop(timeout=None):
            diario.append("stop")
            if not estado["stop_ok"]:
                return {"status": "failed", "detail": "nao morreu"}
            estado["no_ar"] = False
            return {"status": "stopped", "detail": ""}

        @staticmethod
        def start():
            diario.append("start"); estado["no_ar"] = True
            return {"status": "started", "detail": ""}

        @staticmethod
        def install(visible=False, iniciar=True):
            diario.append("register")
            if iniciar:  # como o `enable --now` e o `launchctl load`
                estado["no_ar"] = True
            return {"status": "installed"}

        @staticmethod
        def daemon_rodando():
            return estado["processo"]

    def _pip(root):
        diario.append("pip")
        return (True, "ok") if estado["pip_ok"] else (False, "ERRO: no space left")

    monkeypatch.setattr(installer, "service", _ServicoFalso)
    monkeypatch.setattr(installer, "_pip_install", _pip)
    # O fim do update roda num interpretador novo, onde estes dubles nao
    # existiriam. Aqui ele roda no mesmo processo; o filho tem testes proprios.
    monkeypatch.setattr(installer, "_finish_in_new_code", installer.finish_update)
    return {"raiz": raiz, "diario": diario, "estado": estado}


def test_para_o_daemon_ANTES_do_pip(cenario):
    """A razao de este comando existir."""
    installer.update()
    d = cenario["diario"]
    assert d.index("stop") < d.index("pip"), f"pip rodou com o daemon no ar: {d}"


def test_sobe_de_volta_depois_de_registrar(cenario):
    installer.update()
    d = cenario["diario"]
    assert d.index("register") < d.index("start")
    assert cenario["estado"]["no_ar"] is True


def test_daemon_que_ainda_carregava_volta_depois_do_update(cenario):
    """A porta muda nao quer dizer parado: o processo vivo era derrubado e nada o religava."""
    cenario["estado"]["no_ar"] = False
    installer.update()
    assert cenario["estado"]["no_ar"] is True


def test_pip_que_falha_ainda_sobe_o_daemon(cenario):
    """Um update quebrado nao pode deixar a maquina sem servico."""
    cenario["estado"]["pip_ok"] = False

    r = installer.update()

    assert r["status"] == "failed"
    assert "no space left" in r["detail"]
    assert "start" in cenario["diario"], "deixou o daemon parado apos falhar"
    assert cenario["estado"]["no_ar"] is True


def test_stop_que_falha_aborta_antes_do_pip(cenario):
    """Escrever no venv sob um daemon vivo e o que se quer evitar."""
    cenario["estado"]["stop_ok"] = False

    r = installer.update()

    assert r["status"] == "failed"
    assert "pip" not in cenario["diario"]


def test_daemon_que_ja_estava_parado_nao_e_ligado(cenario):
    """Update nao e o comando para iniciar um servico que o usuario desligou."""
    cenario["estado"]["no_ar"] = False
    cenario["estado"]["processo"] = False
    r = installer.update()
    assert "start" not in cenario["diario"]
    assert cenario["estado"]["no_ar"] is False, "o registro do servico ligou o daemon"
    assert r["service_left_stopped"] is True


def test_gerenciador_que_recusa_o_stop_sem_daemon_no_ar_nao_impede_o_update(cenario):
    """Linux sem systemctl: o stop falha, nao ha daemon nenhum, e o update era recusado por ele."""
    cenario["estado"].update(no_ar=False, stop_ok=False, processo=False)
    assert installer.update()["status"] == "ok"
    assert "pip" in cenario["diario"]


def test_porta_muda_com_o_processo_vivo_ainda_recusa(cenario):
    cenario["estado"].update(no_ar=False, stop_ok=False, processo=True)
    assert installer.update()["status"] == "failed"
    assert "pip" not in cenario["diario"]


def test_git_que_falha_nao_vira_mudanca_nao_commitada(monkeypatch, tmp_path, cenario):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    monkeypatch.undo()
    monkeypatch.setattr(installer, "_git", lambda raiz, *a, **k: (128, "fatal: detected dubious ownership\nlinha 2"))
    e = installer.git_state(tmp_path / "repo")
    assert e["dirty"] is False and "dubious ownership" in e["git_error"]


def test_no_restart_deixa_parado(cenario):
    installer.update(restart=False)
    assert "start" not in cenario["diario"]
    assert cenario["estado"]["no_ar"] is False


def test_check_only_nao_toca_em_nada(cenario):
    r = installer.update(check_only=True)
    assert r["status"] == "unknown_not_a_checkout"
    assert cenario["diario"] == [], f"check tocou no sistema: {cenario['diario']}"


def test_sem_fonte_recusa_com_explicacao(monkeypatch):
    monkeypatch.setattr(installer, "source_root", lambda: None)
    r = installer.update()
    assert r["status"] == "cannot_locate_source"
    assert "installer" in r["detail"].lower()


def test_checkout_sujo_e_recusado(cenario, monkeypatch):
    """Um pull sobre trabalho nao commitado pode conflitar ou descartar."""
    monkeypatch.setattr(installer, "git_state", lambda _: {
        "git": True, "dirty": True, "dirty_files": 3, "branch": "x", "commit": "y"})

    r = installer.update()

    assert r["status"] == "refused_dirty_checkout"
    assert "3 uncommitted" in r["detail"]
    assert cenario["diario"] == [], "mexeu no sistema antes de recusar"


def test_pull_que_falha_nao_reinstala(cenario, monkeypatch):
    # o git_state de verdade traz o upstream quando ha um; sem ele o update recusa antes do pull
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "dirty": False, "upstream": "origin/main"})
    monkeypatch.setattr(installer, "_git", lambda *a, **k: (1, "diverged"))

    r = installer.update()

    assert r["status"] == "failed"
    assert "pip" not in cenario["diario"]
    assert "ff-only" in r["detail"]


def test_daemon_que_nao_responde_apos_subir_e_reportado(cenario, monkeypatch):
    """`start` devolve quando o gerenciador aceita, nao quando o daemon atende."""
    class _NaoAtende(installer.service):
        @staticmethod
        def is_up(wait_seconds=0.0):
            return wait_seconds == 0.0      # estava no ar antes, nao responde depois

    monkeypatch.setattr(installer, "service", _NaoAtende)
    r = installer.update()
    assert r["status"] == "started_but_not_answering"
    assert "did not answer" in r["detail"]


def test_daemon_mudo_depois_de_registro_que_falhou_traz_os_dois_detalhes(cenario, monkeypatch):
    class _NadaFunciona(installer.service):
        @staticmethod
        def install(visible=False, iniciar=True):
            return {"status": "failed", "detail": "Access is denied."}

        @staticmethod
        def is_up(wait_seconds=0.0):
            return wait_seconds == 0.0

    monkeypatch.setattr(installer, "service", _NadaFunciona)
    r = installer.update()
    assert r["status"] == "started_but_not_answering"
    assert "did not answer" in r["detail"] and "Access is denied." in r["detail"]
    assert "60s" in r["detail"]


# ── o fim do update roda no codigo novo ─────────────────────────────────────

class _Processo:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_fim_do_update_roda_num_interpretador_novo(monkeypatch, tmp_path):
    """Em 03/10 o update para a v0.15 rodou os passos da v0.14, e os hooks
    novos nao foram registrados. O fim tem que vir do codigo recem-instalado."""
    chamadas = []
    passos = [{"step": "register_hooks", "ok": True}]

    def _run(cmd, **kw):
        chamadas.append(cmd)
        return _Processo(stdout="aviso de import qualquer\n"
                                + installer.FINISH_MARKER + json.dumps(passos) + "\n")

    monkeypatch.setattr(installer.subprocess, "run", _run)
    monkeypatch.setattr(installer, "finish_update",
                        lambda root: pytest.fail("rodou os passos no codigo velho"))

    r = installer._finish_in_new_code(tmp_path)

    assert chamadas[0][:3] == [installer.sys.executable, "-m", "delegation_core"]
    assert chamadas[0][3] == "update-finish"
    assert r == [{"step": "finish_in_new_code", "ok": True}] + passos


@pytest.mark.parametrize("processo", [
    _Processo(returncode=2, stderr="invalid choice: 'update-finish'"),
    _Processo(returncode=0, stdout="sem a linha marcada\n"),
])
def test_filho_que_falha_cai_para_o_processo_atual(monkeypatch, tmp_path, processo):
    """Versao antiga sem `update-finish`, ou filho que nao responde: os passos
    rodam aqui mesmo, como antes, e o relatorio diz que foi assim."""
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **kw: processo)
    monkeypatch.setattr(installer, "finish_update",
                        lambda root: [{"step": "register_hooks", "ok": True}])

    r = installer._finish_in_new_code(tmp_path)

    assert r[0]["step"] == "finish_in_new_code" and r[0]["ok"] is False
    assert r[0]["detail"]
    assert r[1] == {"step": "register_hooks", "ok": True}


def test_update_finish_imprime_a_linha_marcada(monkeypatch, tmp_path, capsys):
    """O lado do filho: o comando escondido devolve os passos numa linha so."""
    from delegation_core import cli

    monkeypatch.setattr(installer, "finish_update",
                        lambda root: [{"step": "refresh_docs", "ok": True, "root": str(root)}])
    monkeypatch.setattr(sys, "argv", ["delegation-core", "update-finish", "--root", str(tmp_path)])

    try:
        codigo = cli.main()
    except SystemExit as e:
        codigo = e.code

    saida = capsys.readouterr().out.splitlines()
    marcada = [l for l in saida if l.startswith(installer.FINISH_MARKER)]
    assert codigo in (0, None)
    assert json.loads(marcada[-1][len(installer.FINISH_MARKER):])[0]["root"] == str(tmp_path)



def test_update_chama_o_fim_no_codigo_novo_depois_do_pip(cenario, monkeypatch):
    """Sem isto, um update() que voltasse a chamar finish_update direto
    passaria em todos os testes acima."""
    def _fim(root):
        cenario["diario"].append("fim_novo")
        return []

    monkeypatch.setattr(installer, "_finish_in_new_code", _fim)
    installer.update()
    d = cenario["diario"]
    assert d.index("pip") < d.index("fim_novo") < d.index("start")


# ── --check compara o instalado com a fonte, nao so o checkout com o upstream ──

def _arvore(base, arquivos):
    for nome, conteudo in arquivos.items():
        alvo = base / nome
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_bytes(conteudo)
    return base


def test_instalado_igual_a_fonte_nao_difere(tmp_path):
    raiz = tmp_path / "co"
    _arvore(raiz / "src" / "delegation_core", {"a.py": b"x = 1\n", "sub/b.py": b"y = 2\n"})
    inst = _arvore(tmp_path / "site", {"a.py": b"x = 1\n", "sub/b.py": b"y = 2\n"})
    assert installer.instalado_difere_da_fonte(raiz, inst) == []


def test_instalado_atras_da_fonte_lista_o_arquivo(tmp_path):
    """O caso de 27/10/2026: a fonte tem a correcao, a copia instalada nao."""
    raiz = tmp_path / "co"
    _arvore(raiz / "src" / "delegation_core", {"a.py": b"novo\n", "so_na_fonte.py": b"z\n"})
    inst = _arvore(tmp_path / "site", {"a.py": b"velho\n", "so_instalado.py": b"w\n"})
    assert installer.instalado_difere_da_fonte(raiz, inst) == [
        "a.py", "so_instalado.py", "so_na_fonte.py"]


def test_fim_de_linha_do_windows_nao_conta_como_diferenca(tmp_path):
    raiz = tmp_path / "co"
    _arvore(raiz / "src" / "delegation_core", {"a.py": b"x = 1\r\ny = 2\r\n"})
    inst = _arvore(tmp_path / "site", {"a.py": b"x = 1\ny = 2\n"})
    assert installer.instalado_difere_da_fonte(raiz, inst) == []


def test_pycache_nao_conta(tmp_path):
    raiz = tmp_path / "co"
    _arvore(raiz / "src" / "delegation_core", {"a.py": b"x\n"})
    inst = _arvore(tmp_path / "site", {"a.py": b"x\n", "__pycache__/a.cpython-314.pyc": b"\x00\x01"})
    assert installer.instalado_difere_da_fonte(raiz, inst) == []


def test_sem_pasta_de_fonte_nao_da_para_comparar(tmp_path):
    inst = _arvore(tmp_path / "site", {"a.py": b"x\n"})
    assert installer.instalado_difere_da_fonte(tmp_path / "vazio", inst) is None


def test_check_avisa_quando_o_instalado_difere_mesmo_com_o_checkout_em_dia(cenario, monkeypatch):
    """Antes: `up_to_date`, porque so o checkout era comparado com o upstream."""
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "upstream": "origin/main", "behind": 0, "ahead": 0})
    monkeypatch.setattr(installer, "instalado_difere_da_fonte", lambda raiz: ["embeddings.py"])
    r = installer.update(check_only=True)
    assert r["status"] == "installed_differs"
    assert r["installed_differs"] == ["embeddings.py"]
    assert cenario["diario"] == [], "o --check tocou no sistema"


def test_check_em_dia_e_igual_diz_up_to_date(cenario, monkeypatch):
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "upstream": "origin/main", "behind": 0, "ahead": 0})
    monkeypatch.setattr(installer, "instalado_difere_da_fonte", lambda raiz: [])
    assert installer.update(check_only=True)["status"] == "up_to_date"


def test_check_atras_do_upstream_continua_behind(cenario, monkeypatch):
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "upstream": "origin/main", "behind": 2, "ahead": 0})
    monkeypatch.setattr(installer, "instalado_difere_da_fonte", lambda raiz: ["a.py"])
    assert installer.update(check_only=True)["status"] == "behind"


def test_instalacao_editavel_nao_compara_copia(cenario, monkeypatch):
    """Editavel e o proprio checkout: nao existe copia para divergir."""
    monkeypatch.setattr(installer, "is_editable", lambda: True)
    monkeypatch.setattr(installer, "git_state", lambda _: {"git": True, "upstream": "origin/main", "behind": 0, "ahead": 0})

    def _nao_deve_ser_chamada(raiz):
        raise AssertionError("comparou copia numa instalacao editavel")
    monkeypatch.setattr(installer, "instalado_difere_da_fonte", _nao_deve_ser_chamada)
    assert installer.update(check_only=True)["status"] == "up_to_date"


# ── o build velho do setuptools nao entra no pacote ─────────────────────────

def _checkout_com_build_velho(tmp_path):
    raiz = tmp_path / "checkout"
    (raiz / "src" / "delegation_core").mkdir(parents=True)
    (raiz / "src" / "delegation_core" / "recuperacao.py").write_text("def novo(): ...\n", encoding="utf-8")
    velho = raiz / "build" / "lib" / "delegation_core" / "recuperacao"
    velho.mkdir(parents=True)
    (velho / "__init__.py").write_text("# pacote que a fonte nao tem mais\n", encoding="utf-8")
    (raiz / "build" / "bdist.linux-x86_64").mkdir()
    (raiz / "build" / "anotacoes.txt").write_text("do usuario\n", encoding="utf-8")
    return raiz


def test_limpa_a_saida_velha_do_setuptools_e_so_ela(tmp_path):
    """Medido em 2026-11-04: o `build/` do checkout (ignorado pelo git, de 05/10) levava uma pasta
    `recuperacao/` que a fonte ja tinha trocado por `recuperacao.py`. O pip a instalou ao lado do
    arquivo novo, a pasta venceu na importacao e o `heartbeat` do daemon passou a falhar com
    "no attribute 'reconstrucao_pendente'"."""
    raiz = _checkout_com_build_velho(tmp_path)
    removidos = installer.limpar_build_do_setuptools(raiz)
    assert not (raiz / "build" / "lib").exists()
    assert not (raiz / "build" / "bdist.linux-x86_64").exists()
    assert (raiz / "build" / "anotacoes.txt").exists(), "apagou arquivo que nao e saida do setuptools"
    assert set(removidos) == {"build/lib", "build/bdist.linux-x86_64"}


def test_sem_build_nao_ha_o_que_limpar(tmp_path):
    assert installer.limpar_build_do_setuptools(tmp_path) == []


def test_o_pip_so_roda_depois_da_limpeza(tmp_path, monkeypatch):
    raiz = _checkout_com_build_velho(tmp_path)
    vistos = []

    class _P:
        returncode, stdout, stderr = 0, "", ""

    def pip(cmd, **kw):
        vistos.append((raiz / "build" / "lib").exists())
        return _P()

    monkeypatch.setattr(installer.subprocess, "run", pip)
    ok, _ = installer._pip_install(raiz)
    assert ok and vistos == [False], f"o pip viu o build velho: {vistos}"


def test_arquivos_so_no_instalado_sao_os_que_a_fonte_nao_tem(tmp_path):
    raiz = _checkout_com_build_velho(tmp_path)
    instalado = tmp_path / "site-packages" / "delegation_core"
    (instalado / "recuperacao").mkdir(parents=True)
    (instalado / "recuperacao" / "__init__.py").write_text("# velho\n", encoding="utf-8")
    (instalado / "recuperacao.py").write_text("def novo(): ...\n", encoding="utf-8")
    (instalado / "dados.db").write_text("alterado em runtime\n", encoding="utf-8")
    (raiz / "src" / "delegation_core" / "dados.db").write_text("original\n", encoding="utf-8")
    # modulo que a fonte ganhou e o pacote ainda nao tem: nao e arquivo velho, e atraso
    (raiz / "src" / "delegation_core" / "modulo_novo.py").write_text("x = 1\n", encoding="utf-8")
    assert installer.arquivos_so_no_instalado(raiz, instalado) == ["recuperacao/__init__.py"]


def test_fim_do_update_avisa_arquivo_velho_no_instalado(tmp_path, monkeypatch):
    raiz = _checkout_com_build_velho(tmp_path)
    monkeypatch.setattr(installer, "refresh_shipped_files", lambda r: {})
    monkeypatch.setattr(installer, "is_editable", lambda: False)
    monkeypatch.setattr(installer, "arquivos_so_no_instalado",
                        lambda r, i=None: ["recuperacao/__init__.py"])
    import delegation_core.clients as clients
    monkeypatch.setattr(clients, "register_session_hooks", lambda: {"status": "ok"})
    monkeypatch.setattr(clients, "register_codex_session_hook", lambda: {"status": "ok"})
    monkeypatch.setattr(installer.service, "install", lambda **k: {"status": "installed"})
    passos = {p["step"]: p for p in installer.finish_update(raiz)}
    assert passos["verify_install"]["ok"] is False
    assert passos["verify_install"]["installed_only"] == ["recuperacao/__init__.py"]


def _destacado(**extra):
    # o que o git_state de verdade devolve num checkout em HEAD destacado: rev-parse --abbrev-ref HEAD da "HEAD"
    # e nao ha @{upstream}
    return lambda _: {"git": True, "dirty": False, "dirty_files": 0, "branch": "HEAD", "commit": "c3254f0",
                      "upstream": None, "behind": None, "ahead": None, "fetch_ok": True, "fetch_detail": "", **extra}


def test_head_destacado_e_recusado_antes_de_parar_o_daemon(cenario, monkeypatch):
    """Sem ramo nao ha o que puxar: o `git pull --ff-only` falha fora de ramo. Antes o update parava o daemon,
    falhava no pull e o religava na versao velha (o servidor em 11/12/2026 estava assim, em HEAD destacado)."""
    monkeypatch.setattr(installer, "git_state", _destacado())
    chamadas = []
    monkeypatch.setattr(installer, "_git", lambda *a, **k: (chamadas.append(a) or (1, "not currently on a branch")))

    r = installer.update()

    assert r["status"] == "refused_no_upstream"
    assert "detached HEAD at c3254f0" in r["detail"] and "--channel stable" in r["detail"]
    assert cenario["diario"] == [], f"mexeu no servico antes de recusar: {cenario['diario']}"
    assert not chamadas, "chamou o git (pull) antes de recusar"


def test_ramo_sem_upstream_e_recusado_antes_de_parar_o_daemon(cenario, monkeypatch):
    monkeypatch.setattr(installer, "git_state", _destacado(branch="meu-ramo"))
    r = installer.update()
    assert r["status"] == "refused_no_upstream"
    assert "branch meu-ramo, which has no upstream" in r["detail"]
    assert cenario["diario"] == []


def test_check_sem_upstream_nao_diz_que_esta_em_dia(cenario, monkeypatch):
    """O --check devolvia "up_to_date" porque `behind` vem None sem upstream; com 77 commits de atraso."""
    monkeypatch.setattr(installer, "git_state", _destacado())
    r = installer.update(check_only=True)
    assert r["status"] == "no_upstream"
    assert cenario["diario"] == []


def test_com_ref_o_head_destacado_segue(cenario, monkeypatch):
    """O canal stable e o --rollback dao um ref e fazem checkout dele: ai o HEAD destacado e o esperado."""
    monkeypatch.setattr(installer, "git_state", _destacado())
    monkeypatch.setattr(installer, "_git", lambda *a, **k: (0, ""))
    r = installer.update(ref="v1.2.3")
    assert r["status"] == "ok", r
    assert "pip" in cenario["diario"]


_GIT_STATE_DE_VERDADE = installer.git_state


@pytest.mark.skipif(shutil.which("git") is None, reason="sem git")
def test_head_destacado_de_verdade_e_recusado(cenario, monkeypatch, tmp_path):
    """O mesmo caso com um repositorio de verdade e o git_state de verdade, sem duble no meio."""
    import subprocess as sp
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "a"],
                 ["commit", "-q", "--allow-empty", "-m", "b"], ["checkout", "-q", "--detach", "HEAD~1"]):
        sp.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    monkeypatch.setattr(installer, "git_state", _GIT_STATE_DE_VERDADE)
    monkeypatch.setattr(installer, "source_root", lambda: repo)

    estado = installer.git_state(repo)
    assert (estado["branch"], estado["upstream"]) == ("HEAD", None)
    r = installer.update()
    assert r["status"] == "refused_no_upstream" and "detached HEAD at" in r["detail"]
    assert cenario["diario"] == []


# ── o passo register_service diz o que o gerenciador de servicos respondeu ───
#
# Ate 29/12/2026 o passo saia `ok: True` com qualquer resposta do
# `service.install()`: com `written_but_not_started` (o systemctl ou o launchctl
# recusou) ou `failed` (nem a tarefa agendada nem a pasta Startup do Windows), o
# update imprimia OK no passo e "Updated." no fim, com o daemon sem registro
# para subir no login.

def _fim_do_update_com(monkeypatch, tmp_path, resposta):
    import delegation_core.clients as clients
    monkeypatch.setattr(installer, "refresh_shipped_files", lambda r: {})
    monkeypatch.setattr(installer, "is_editable", lambda: True)
    monkeypatch.setattr(clients, "register_session_hooks", lambda: {"status": "ok"})
    monkeypatch.setattr(clients, "register_codex_session_hook", lambda: {"status": "ok"})
    monkeypatch.setattr(installer.service, "install", lambda **k: resposta)
    return {p["step"]: p for p in installer.finish_update(tmp_path)}["register_service"]


@pytest.mark.parametrize("resposta,esperado", [
    ({"status": "installed"}, True),
    # sistema sem integracao: nao ha o que registrar, e o resultado ja diz para rodar o daemon a mao
    ({"status": "unsupported", "detail": "No service integration for FreeBSD."}, True),
    ({"status": "written_but_not_started", "detail": "Failed to enable unit"}, False),
    ({"status": "failed", "detail": "Access is denied.; Startup folder fallback failed: x"}, False),
    ({"status": "resposta_que_ainda_nao_existe"}, False),
    ({}, False),
], ids=lambda v: v.get("status", "sem_status") if isinstance(v, dict) else None)
def test_o_passo_do_servico_segue_a_resposta_do_gerenciador(monkeypatch, tmp_path, resposta, esperado):
    passo = _fim_do_update_com(monkeypatch, tmp_path, resposta)
    assert passo["ok"] is esperado
    # a resposta inteira continua no passo: e dela que sai o detalhe mostrado
    assert {k: passo[k] for k in resposta} == resposta


@pytest.mark.parametrize("resposta", [
    {"status": "written_but_not_started", "detail": "Failed to enable unit: nao deu"},
    {"status": "failed", "detail": "Access is denied."},
], ids=lambda v: v["status"])
def test_update_nao_se_declara_ok_com_o_servico_sem_registro(cenario, monkeypatch, resposta):
    class _NaoRegistra(installer.service):
        @staticmethod
        def install(visible=False, iniciar=True):
            cenario["diario"].append("register"); return resposta

    monkeypatch.setattr(installer, "service", _NaoRegistra)
    r = installer.update()

    assert r["status"] == "service_not_registered", r
    assert resposta["status"] in r["detail"] and resposta["detail"] in r["detail"]
    passo = {p["step"]: p for p in r["steps"]}["register_service"]
    assert passo["ok"] is False
    # o codigo novo ja esta instalado: o daemon que estava no ar volta mesmo assim
    assert "start" in cenario["diario"] and cenario["estado"]["no_ar"] is True


def test_update_com_o_servico_registrado_continua_ok(cenario):
    r = installer.update()
    assert r["status"] == "ok", r
    assert {p["step"]: p for p in r["steps"]}["register_service"]["ok"] is True


def test_o_resumo_do_update_mostra_o_passo_que_falhou_e_nao_diz_updated(cenario, monkeypatch, capsys):
    """O que o usuario le: a marca do passo e a linha final vem do resultado do `update`."""
    import argparse

    from delegation_core import cli

    class _NaoRegistra(installer.service):
        @staticmethod
        def install(visible=False, iniciar=True):
            return {"status": "written_but_not_started", "detail": "Failed to enable unit: nao deu"}

    monkeypatch.setattr(installer, "service", _NaoRegistra)
    monkeypatch.setenv("COLUMNS", "200")  # a linha do detalhe nao quebra no meio
    codigo = cli.cmd_update(argparse.Namespace(check=False, no_restart=False, channel="branch", rollback=False))

    saida = capsys.readouterr().out
    assert codigo == 1
    assert "FALHOU register_service" in " ".join(saida.split())
    assert "Updated." not in saida
    assert "service_not_registered" in saida and "Failed to enable unit: nao deu" in " ".join(saida.split())


def test_lixo_de_editor_na_fonte_nao_conta_como_diferenca(tmp_path):
    fonte, instalado = tmp_path / "r" / "src" / "delegation_core", tmp_path / "i"
    _arvore(fonte, {"a.py": b"1", "._a.py": b"x", "Thumbs.db": b"x", "a.py.orig": b"x", "a.py~": b"x", "b.orig.py": b"2"})
    _arvore(instalado, {"a.py": b"1"})
    assert installer.instalado_difere_da_fonte(tmp_path / "r", instalado) == ["b.orig.py"]
