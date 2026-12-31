"""O motor do `perguntar_local` e um so por porta, e cada thread que o usa tem o seu laco de eventos.

Reproducao da trava de 22/12/2026. A digestao mandou o pedido de uma transcricao de 3 KB as
16:59:45; no mesmo segundo um `fatos_nota` entrou pela segunda vaga da fila (`llama_queue_concurrency` 2),
recebeu a resposta dele as 16:59:47 e fechou o cliente HTTP do motor, que era o mesmo da digestao. O laco
da digestao nunca soube que a conexao dela tinha sido fechada por outra thread: ficou parado no seletor,
sem conexao aberta e sem CPU, ate o reinicio do daemon as 17:54. Sem a velocidade do modelo medida, o
prazo de leitura era de 3600 s.

O servidor falso daqui responde de verdade, por HTTP: o defeito mora no cliente, e um `post` falso nao o
mostraria.
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from delegation_core import engine as E
from delegation_core.config import Config

from tests._espera import PRAZO_S


@pytest.fixture(autouse=True)
def motor_limpo(monkeypatch):
    E._reset_queue_for_tests()
    monkeypatch.setattr(E, "_motores", {})
    monkeypatch.setattr(E.calibracao, "ler", lambda *a, **k: 0.0)  # sem velocidade medida: prazo de 3600 s
    yield
    E._reset_queue_for_tests()


@pytest.fixture
def llama_falso():
    """Um servidor que segura o pedido LENTO ate o teste mandar responder."""
    chegou, pode_responder = threading.Event(), threading.Event()

    class Falso(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _ok(self, corpo: dict) -> None:
            dados = json.dumps(corpo).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def do_GET(self):
            self._ok({"status": "ok"})

        def do_POST(self):
            pedido = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = pedido["messages"][-1]["content"]
            if "LENTO" in prompt:
                chegou.set()
                pode_responder.wait(PRAZO_S)
            try:
                self._ok({"choices": [{"message": {"content": f"resposta a {prompt}"}, "finish_reason": "stop"}]})
            except OSError:
                pass  # o cliente fechou a conexao: e o defeito, e quem o acusa e o teste

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address[1], chegou, pode_responder
    finally:
        pode_responder.set()
        srv.shutdown()
        srv.server_close()


def _cfg(porta: int) -> Config:
    return Config(vault_path="/tmp", llama_binary="x", llama_model="y", engine_mode="hybrid",
                  llama_port=porta, llama_queue_concurrency=2)


def _registrar_clientes(monkeypatch) -> list:
    """Todo cliente HTTP que o motor cria daqui em diante, na ordem."""
    criados: list = []
    novo = E.DelegationEngine._novo_cliente

    def registrando():
        criados.append(novo())
        return criados[-1]

    monkeypatch.setattr(E.DelegationEngine, "_novo_cliente", staticmethod(registrando))
    return criados


def test_pedido_em_voo_sobrevive_ao_fim_de_outra_thread_no_mesmo_motor(llama_falso):
    porta, chegou, pode_responder = llama_falso
    cfg = _cfg(porta)
    saida: dict = {}

    def digestao():
        try:
            saida["r"] = E.perguntar_local(cfg, max_tokens=50, tarefa="digestao")("sistema", "LENTO")
        except BaseException as e:  # noqa: BLE001 - o teste quer ver o que saiu, seja o que for
            saida["erro"] = e

    fio = threading.Thread(target=digestao, daemon=True)
    fio.start()
    assert chegou.wait(PRAZO_S), "o pedido da digestao nao chegou ao servidor"
    # Outra thread usa o mesmo motor pela segunda vaga, recebe a resposta e termina.
    assert E.perguntar_local(cfg, max_tokens=50, tarefa="fatos")("sistema", "curto") == "resposta a curto"
    pode_responder.set()
    fio.join(PRAZO_S)
    assert not fio.is_alive(), ("o pedido da digestao nao voltou depois que o servidor respondeu: "
                                "a outra thread fechou o cliente HTTP dele")
    assert saida == {"r": "resposta a LENTO"}
    assert E.queue_stats() == {"waiting": 0, "running": 0}


def test_dois_lacos_ao_mesmo_tempo_tem_clientes_diferentes_e_cada_um_fecha_o_seu():
    eng = E.DelegationEngine(_cfg(1))
    dentro, sair = threading.Event(), threading.Event()
    visto: dict = {}

    async def primeiro():
        visto["a"] = eng._async_client
        dentro.set()
        await asyncio.get_running_loop().run_in_executor(None, sair.wait, PRAZO_S)
        visto["a_fechado_pelo_outro"] = visto["a"].is_closed
        await eng.aclose()

    fio = threading.Thread(target=lambda: asyncio.run(primeiro()), daemon=True)
    fio.start()
    assert dentro.wait(PRAZO_S)

    async def segundo():
        visto["b"] = eng._async_client
        assert eng._async_client is visto["b"]      # o mesmo, enquanto o laco e o mesmo
        await eng.aclose()

    asyncio.run(segundo())
    sair.set()
    fio.join(PRAZO_S)
    assert not fio.is_alive()
    assert visto["a"] is not visto["b"]
    assert visto["b"].is_closed
    assert visto["a_fechado_pelo_outro"] is False
    assert visto["a"].is_closed                    # fechado pelo laco dele, no fim
    assert eng._http_de_outros == {}


def test_cliente_que_esta_sendo_fechado_nao_e_entregue_a_outro_laco():
    """Entre o motor soltar a trava e o `aclose` do httpx marcar o cliente como fechado, o cliente ainda
    diz que esta aberto. Outro laco que pedisse o cliente nesse intervalo recebia o que ia ser fechado."""
    eng = E.DelegationEngine(_cfg(1))
    de_outro_laco: list = []

    async def pedir():
        return eng._async_client

    async def fechar_com_outro_laco_no_meio():
        cliente = eng._async_client
        fechar_de_verdade = cliente.aclose

        async def fechar():
            assert not cliente.is_closed
            fio = threading.Thread(target=lambda: de_outro_laco.append(asyncio.run(pedir())), daemon=True)
            fio.start()
            fio.join(PRAZO_S)
            await fechar_de_verdade()

        cliente.aclose = fechar
        await eng.aclose()
        return cliente

    fechado = asyncio.run(fechar_com_outro_laco_no_meio())
    assert fechado.is_closed
    assert len(de_outro_laco) == 1 and de_outro_laco[0] is not fechado and not de_outro_laco[0].is_closed
    asyncio.run(de_outro_laco[0].aclose())


def test_uso_em_sequencia_continua_com_o_mesmo_cliente():
    """Fora de um laco, e num `asyncio.run` depois do outro, o cliente e o de antes: e o que os testes
    que trocam `engine._async_client.post` e a CLI usam."""
    eng = E.DelegationEngine(_cfg(1))
    fora = eng._async_client

    async def dentro():
        return eng._async_client

    assert asyncio.run(dentro()) is fora
    assert asyncio.run(dentro()) is fora
    asyncio.run(eng.aclose())
    assert fora.is_closed
    assert asyncio.run(dentro()) is not fora       # fechado: nasce outro


def test_laco_com_cliente_proprio_fica_com_ele_quando_o_dono_do_principal_sai(monkeypatch):
    """O segundo laco entra com o primeiro rodando e ganha um cliente
    proprio. O primeiro termina e solta o `_http`. No pedido seguinte o segundo virava dono de um `_http`
    novo: ficava com dois clientes, e o `aclose` dele so fecha um."""
    criados = _registrar_clientes(monkeypatch)
    eng = E.DelegationEngine(_cfg(1))
    dentro, sair = threading.Event(), threading.Event()

    async def primeiro():
        eng._async_client
        dentro.set()
        await asyncio.get_running_loop().run_in_executor(None, sair.wait, PRAZO_S)
        await eng.aclose()

    fio = threading.Thread(target=lambda: asyncio.run(primeiro()), daemon=True)
    fio.start()
    assert dentro.wait(PRAZO_S)

    async def segundo():
        antes = eng._async_client
        sair.set()
        await asyncio.get_running_loop().run_in_executor(None, fio.join, PRAZO_S)
        assert not fio.is_alive()
        depois = eng._async_client                 # o dono do `_http` ja saiu
        await eng.aclose()
        return antes, depois

    antes, depois = asyncio.run(segundo())
    assert depois is antes, "o laco trocou de cliente quando o dono do principal saiu: ficou com dois"
    assert [c.is_closed for c in criados] == [True, True]
    assert eng._http is None and eng._http_laco is None and eng._http_de_outros == {}


def test_cliente_de_laco_que_acabou_sem_fechar_sai_do_motor():
    """Quem usa o motor e nao chama o `aclose` deixa o cliente proprio registrado, com o laco ja fechado.
    O pedido seguinte, de qualquer laco, tira essa entrada: o motor nao segura laco morto."""
    eng = E.DelegationEngine(_cfg(1))
    dentro, sair = threading.Event(), threading.Event()

    async def dono():
        eng._async_client
        dentro.set()
        await asyncio.get_running_loop().run_in_executor(None, sair.wait, PRAZO_S)
        await eng.aclose()

    fio = threading.Thread(target=lambda: asyncio.run(dono()), daemon=True)
    fio.start()
    assert dentro.wait(PRAZO_S)

    async def pedir():
        return eng._async_client

    esquecido = asyncio.run(pedir())               # cliente proprio, e o laco acaba sem `aclose`
    assert [c for _, c in eng._http_de_outros.values()] == [esquecido]

    async def terceiro():
        meu = eng._async_client
        registrados = [c for _, c in eng._http_de_outros.values()]
        await eng.aclose()
        return meu, registrados

    meu, registrados = asyncio.run(terceiro())
    sair.set()
    fio.join(PRAZO_S)
    assert not fio.is_alive()
    assert meu is not esquecido and registrados == [meu]
    assert eng._http_de_outros == {}
    asyncio.run(esquecido.aclose())


def test_o_dono_sair_entre_a_sonda_e_o_pedido_do_outro_nao_deixa_cliente_aberto(llama_falso, monkeypatch):
    """A mesma sequencia pelo `perguntar_local`, com o servidor respondendo por HTTP. O `_http` que
    sobrava aberto ficava preso ao laco ja fechado: na chamada seguinte a sonda de saude falhava com
    "Event loop is closed", o motor dava o modelo por fora e ia para o caminho que sobe o servidor."""
    porta, chegou, pode_responder = llama_falso
    cfg = _cfg(porta)
    criados = _registrar_clientes(monkeypatch)
    sondou, dono_saiu = threading.Event(), threading.Event()
    sondas: list = []
    subidas: list = []
    sonda = E.DelegationEngine.check_health

    async def sonda_que_espera_o_dono(self, force: bool = False) -> bool:
        ok = await sonda(self, force=force)
        quem = threading.current_thread().name
        sondas.append((quem, ok))
        if quem == "outro":                        # a sonda saiu pelo cliente proprio; o pedido vem depois
            sondou.set()
            await asyncio.get_running_loop().run_in_executor(None, dono_saiu.wait, PRAZO_S)
        return ok

    monkeypatch.setattr(E.DelegationEngine, "check_health", sonda_que_espera_o_dono)
    monkeypatch.setattr(E.DelegationEngine, "_start_locked", lambda self: subidas.append(1) or True)
    saida: dict = {}

    def chamar(nome: str, prompt: str) -> None:
        try:
            saida[nome] = E.perguntar_local(cfg, max_tokens=50, tarefa=nome)("sistema", prompt)
        except BaseException as e:  # noqa: BLE001 - o teste quer ver o que saiu, seja o que for
            saida[nome] = e

    dono = threading.Thread(target=chamar, args=("dono", "LENTO"), name="dono", daemon=True)
    dono.start()
    assert chegou.wait(PRAZO_S), "o pedido do dono nao chegou ao servidor"
    outro = threading.Thread(target=chamar, args=("outro", "curto"), name="outro", daemon=True)
    outro.start()
    assert sondou.wait(PRAZO_S), "a sonda do outro nao voltou"
    pode_responder.set()
    dono.join(PRAZO_S)
    assert not dono.is_alive()
    dono_saiu.set()
    outro.join(PRAZO_S)
    assert not outro.is_alive()
    assert saida == {"dono": "resposta a LENTO", "outro": "resposta a curto"}
    eng = E._motores[porta]
    abertos = [c.is_closed for c in criados]
    sobrou = eng._http

    chamar("depois", "em sequencia")               # a chamada seguinte, nesta thread
    assert saida["depois"] == "resposta a em sequencia"
    assert sondas == [("dono", True), ("outro", True), (threading.current_thread().name, True)]
    assert subidas == [], "o motor deu o modelo por fora e foi para o caminho que sobe o servidor"
    assert abertos == [True, True] and sobrou is None
    assert eng._http_de_outros == {}
    assert E.queue_stats() == {"waiting": 0, "running": 0}
