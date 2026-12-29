"""Propostas de edicao: ler, modificar e gravar `proposals.json` com dois processos.

Quem propoe e o daemon; quem rejeita e aplica e a CLI, em outro processo. A trava era um
`threading.Lock` por instancia (cada `propostas()` cria uma) e o temporario tinha nome fixo,
`proposals.tmp`. Medido em 25/12/2026 com duas instancias: quem gravava por ultimo escrevia a
lista lida antes da decisao do outro, a rejeicao se perdia e a proposta ficava `pending`; com as
duas gravacoes juntas, a segunda troca dava `FileNotFoundError: proposals.tmp -> proposals.json`.

A ordem dos dois processos e por evento, sem relogio: o que propoe para entre ler e gravar e so
segue quando o outro terminou a rejeicao (sem trava entre processos) ou foi visto esperando a
trava (com ela). `PRAZO` e so o teto de cada espera, para um filho morto virar falha.
"""
from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import arquivos_json, memoria

PRAZO = 60


def _vault(raiz) -> SimpleNamespace:
    return SimpleNamespace(cfg=SimpleNamespace(vault=Path(raiz)))


def _so_o_alvo(tmp_path) -> Path:
    """Uma pasta so para o arquivo: o `tmp_path` tambem guarda o estado falso que o conftest instala."""
    pasta = tmp_path / "so_o_alvo"
    pasta.mkdir()
    return pasta / "proposals.json"


def _propoe_parado_no_meio(caminho, raiz, leu, outro_visto, fila):
    """O papel do daemon: `propor`, parado entre ler e gravar ate o outro processo aparecer."""
    try:
        ps = memoria.Propostas(Path(caminho))
        ler = ps._ler

        def ler_e_esperar():
            itens = ler()
            leu.set()
            if not outro_visto.wait(PRAZO):
                raise TimeoutError("o processo que rejeita nao apareceu")
            return itens

        ps._ler = ler_e_esperar
        r = ps.propor(_vault(raiz), "Fixes/deploy.md", "linha do daemon", motivo="teste", autor="daemon")
        fila.put(("propor", r.get("id") or repr(r)))
    except BaseException as e:  # noqa: BLE001 - o pai precisa da resposta para nao ficar esperando
        fila.put(("propor", f"erro: {e!r}"))
        raise


def _rejeita(caminho, pid, leu, outro_visto, fila):
    """O papel da CLI: `rejeitar` enquanto o outro processo esta no meio do ciclo dele."""
    try:
        from delegation_core import locking
        tentar = locking._tentar_travar

        def tentar_e_avisar(fh):
            conseguiu = tentar(fh)
            if not conseguiu:
                outro_visto.set()  # esta esperando a trava que o outro processo segura
            return conseguiu

        locking._tentar_travar = tentar_e_avisar
        if not leu.wait(PRAZO):
            raise TimeoutError("o processo que propoe nao chegou a ler")
        try:
            i = memoria.Propostas(Path(caminho)).rejeitar(pid)
        finally:
            outro_visto.set()  # terminou: sem trava entre processos, e so aqui que o outro segue
        fila.put(("rejeitar", (i or {}).get("status")))
    except BaseException as e:  # noqa: BLE001 - idem
        fila.put(("rejeitar", f"erro: {e!r}"))
        raise


def test_a_rejeicao_da_cli_nao_se_perde_com_o_daemon_no_meio_de_propor(tmp_path):
    raiz = tmp_path / "vault"
    (raiz / "Fixes").mkdir(parents=True)
    (raiz / "Fixes" / "deploy.md").write_text("# deploy\nporta 8080\n", encoding="utf-8")
    caminho = tmp_path / "estado" / "proposals.json"
    primeira = memoria.Propostas(caminho).propor(_vault(raiz), "Fixes/deploy.md", "primeira", autor="agente")

    ctx = multiprocessing.get_context("spawn")
    leu, outro_visto, fila = ctx.Event(), ctx.Event(), ctx.Queue()
    daemon = ctx.Process(target=_propoe_parado_no_meio, args=(str(caminho), str(raiz), leu, outro_visto, fila))
    cli = ctx.Process(target=_rejeita, args=(str(caminho), primeira["id"], leu, outro_visto, fila))
    daemon.start()
    cli.start()
    try:
        respostas = dict(fila.get(timeout=2 * PRAZO) for _ in range(2))
        daemon.join(PRAZO)
        cli.join(PRAZO)
    finally:
        for p in (daemon, cli):
            if p.is_alive():
                p.terminate()
    assert (daemon.exitcode, cli.exitcode) == (0, 0), respostas
    assert respostas["rejeitar"] == "rejected", respostas

    itens = {i["id"]: i for i in memoria.Propostas(caminho).listar("all")}
    assert itens[primeira["id"]]["status"] == "rejected", (
        "a rejeicao se perdeu: o processo que propunha gravou a lista que leu antes dela")
    assert respostas["propor"] in itens, "a proposta do daemon se perdeu"
    assert len(itens) == 2
    assert [p.name for p in caminho.parent.iterdir() if p.name.endswith(".tmp")] == []


def test_dois_escritores_nao_dividem_o_temporario(tmp_path, monkeypatch):
    """Com o nome fixo, o segundo escritor levava o temporario do primeiro, que ficava sem o que
    trocar: o `FileNotFoundError` medido em 25/12/2026."""
    caminho = _so_o_alvo(tmp_path)
    deste, do_outro = memoria.Propostas(caminho), memoria.Propostas(caminho)
    real, origens = arquivos_json.os.replace, []

    def troca_com_outro_escritor_no_meio(origem, alvo):
        origens.append(Path(origem).name)
        if len(origens) == 1:
            do_outro._gravar([{"id": "do_outro"}])  # grava inteiro entre o temporario e a troca deste
        real(origem, alvo)

    monkeypatch.setattr(arquivos_json.os, "replace", troca_com_outro_escritor_no_meio)
    deste._gravar([{"id": "deste"}])
    assert json.loads(caminho.read_text(encoding="utf-8")) == [{"id": "deste"}]
    assert len(set(origens)) == 2, f"os dois escritores usaram o mesmo temporario: {origens}"
    assert [p.name for p in caminho.parent.iterdir()] == ["proposals.json"]


def test_gravacao_que_falha_nao_deixa_temporario(tmp_path, monkeypatch):
    """Nome unico nao e reaproveitado pela gravacao seguinte: o que falha tem de limpar o seu."""
    caminho = _so_o_alvo(tmp_path)
    ps = memoria.Propostas(caminho)
    ps._gravar([{"id": "antes"}])

    def nega(origem, alvo):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(arquivos_json.os, "replace", nega)
    with pytest.raises(OSError):
        ps._gravar([{"id": "depois"}])
    assert json.loads(caminho.read_text(encoding="utf-8")) == [{"id": "antes"}]
    assert [p.name for p in caminho.parent.iterdir()] == ["proposals.json"]
