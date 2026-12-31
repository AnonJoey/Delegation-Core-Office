"""Liga a agenda e os alertas ao delegation-core: as acoes, as regras e o laco do daemon.

Os pacotes `agenda` e `alertas` nao sabem o que existe no sistema. Este modulo
sabe, e e o unico que precisa saber: traduz nome de acao em funcao, le o estado
real para as regras, e avisa quando um alerta abre ou fecha.

## As regras embutidas, e o caso real de cada uma

| regra | o que ja aconteceu aqui sem ninguem perceber |
|---|---|
| `indice_atrasado` | 26/09: 284 notas com carimbo desatualizado enquanto a saude dizia `unindexed: 2` |
| `saude_do_vault` | notas para reparar e links quebrados so apareciam se alguem chamasse o heartbeat |
| `agenda_falhando` | nova: sem agenda nao havia o que falhar calado, agora ha |
| `sentinela_esquecida` | `no_auto_reindex` criada em 31/08 e esquecida ate 26/09, 26 dias de reindex desligado |
| `inbox_parado` | arquivo no `_inbox/` que a manutencao nao consegue processar fica la para sempre |
| `processo_parado` | processo ativo sem atualizacao ha semanas (ha tres assim hoje) |
| `disco` | o vault, os grafos e o historico moram no mesmo disco |

`agenda_enabled = false` desliga o laco inteiro; `alertas_desktop = false`
desliga so o aviso na area de trabalho.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from .agenda import Agenda, EmSegundoPlano
from .alertas import Disparo, MotorDeAlertas, Regra
from .arquivos_json import substituir
from .procs import sem_janela
from .tarefas_agenda import TAREFAS_PADRAO, tarefas_em_vigor  # noqa: F401 (TAREFAS_PADRAO e lido por aqui)
from . import raiz_vault

logger = logging.getLogger("vigia")

SENTINELAS = ("no_auto_reindex",)

#: Acoes da agenda que rodam com a pasta do vault ausente: so a que avalia os
#: alertas, que e quem avisa que ela sumiu. As outras gravam no vault ou o leem.
ACOES_SEM_VAULT = frozenset({"alertas"})


# ── regras ──────────────────────────────────────────────────────────────────

def _notas_atrasadas(cfg) -> tuple[int, list[str]]:
    from . import notes
    from .listagem_vault import notas_do_vault

    estado = notes.carregar_estado(notes.caminho_do_estado(cfg.vault))
    raiz = Path(cfg.vault)
    atrasadas = []
    for rel in notas_do_vault(cfg):
        try:
            m = (raiz / rel).stat().st_mtime
        except OSError:
            continue
        carimbo = estado.get(rel)
        if carimbo is None or abs(float(carimbo) - m) > 1e-3:
            atrasadas.append(rel)
    return len(atrasadas), atrasadas[:10]


def regra_indice_atrasado(ctx) -> list[Disparo]:
    n, exemplos = _notas_atrasadas(ctx.cfg)
    limite = int(getattr(ctx.cfg, "alerta_indice_atrasado", 100))
    if n <= limite:
        return []
    return [Disparo("vault", f"{n} notas mudaram no disco e nao foram reindexadas",
                    {"notas": n, "exemplos": exemplos, "limite": limite})]


def regra_vault_ausente(ctx) -> list[Disparo]:
    """A pasta do vault configurada nao existe: trocou de nome, foi movida ou nao montou.

    A saude ja respondia `vault_unreadable` nesse caso, mas nenhuma regra o
    lia, e o aviso so aparecia para quem chamasse a saude a mao.
    """
    vault = getattr(ctx.cfg, "vault", None)
    if vault is None or raiz_vault.presente(vault):
        return []
    return [Disparo("vault", raiz_vault.mensagem(vault), {"vault": str(vault)})]


def regra_saude_do_vault(ctx) -> list[Disparo]:
    s = ctx.vault.get_health_summary() or {}
    out = []
    if int(s.get("needs_repair", 0)) > 5:
        out.append(Disparo("needs_repair", f"{s['needs_repair']} notas marcadas para reparo",
                           {"needs_repair": s["needs_repair"]}))
    if int(s.get("broken_links", 0)) > 0:
        out.append(Disparo("broken_links", f"{s['broken_links']} links quebrados",
                           {"broken_links": s["broken_links"]}))
    if int(s.get("malformed_frontmatter", 0)) > 0:
        out.append(Disparo("frontmatter", f"{s['malformed_frontmatter']} notas com frontmatter ilegivel",
                           {"malformed_frontmatter": s["malformed_frontmatter"]}))
    return out


def regra_agenda_falhando(ctx) -> list[Disparo]:
    if ctx.agenda is None:
        return []
    out = []
    for nome, t in ctx.agenda.tarefas.items():
        if not t.ligada:
            # desligada nao roda mais: a falha antiga dela nunca zeraria e o alerta ficava aberto
            continue
        e = ctx.agenda.estado(nome)
        if int(e.get("falhas_seguidas", 0)) >= 2:
            out.append(Disparo(nome, f"a tarefa agendada '{nome}' falhou {e['falhas_seguidas']} vezes seguidas",
                               {"ultimo_erro": e.get("ultimo_erro", "")}))
    return out


def regra_sentinela_esquecida(ctx) -> list[Disparo]:
    out = []
    for nome in SENTINELAS:
        p = Path(ctx.config_dir) / nome
        if p.exists():
            dias = (time.time() - p.stat().st_mtime) / 86400
            out.append(Disparo(nome, f"a sentinela {nome} existe ha {dias:.0f} dias e desliga um comportamento",
                               {"caminho": str(p), "dias": round(dias, 1)}))
    return out


def regra_inbox_parado(ctx) -> list[Disparo]:
    inbox = Path(ctx.cfg.vault) / "_inbox"
    if not inbox.is_dir():
        return []
    velhos = []
    for f in inbox.iterdir():
        if f.is_file() and not f.name.startswith("."):
            idade_h = (time.time() - f.stat().st_mtime) / 3600
            if idade_h > 24:
                velhos.append((f.name, round(idade_h)))
    if not velhos:
        return []
    return [Disparo("_inbox", f"{len(velhos)} arquivos no _inbox ha mais de 24 h",
                    {"arquivos": velhos[:10]})]


def regra_processo_parado(ctx) -> list[Disparo]:
    if ctx.tracker is None:
        return []
    dias = int(getattr(ctx.cfg, "alerta_processo_parado_dias", 14))
    out = []
    for p in ctx.tracker.list_processes(status="active"):
        try:
            atualizado = datetime.fromisoformat(p["updated"])
        except (KeyError, ValueError):
            continue
        idade = (datetime.now() - atualizado).days
        if idade >= dias:
            out.append(Disparo(p["id"], f"processo ativo '{p['name']}' sem atualizacao ha {idade} dias",
                               {"dias": idade}))
    return out


def regra_disco(ctx) -> list[Disparo]:
    # Sem a pasta do vault o disk_usage levantava FileNotFoundError e o alerta
    # virava "a regra disco quebrou"; quem fala da pasta ausente e vault_ausente.
    if not raiz_vault.presente(ctx.cfg.vault):
        return []
    uso = shutil.disk_usage(ctx.cfg.vault)
    livre_gb = uso.free / 1e9
    frac = uso.free / uso.total
    if livre_gb < 5 or frac < 0.05:
        return [Disparo(str(ctx.cfg.vault), f"{livre_gb:.1f} GB livres ({frac:.0%}) no disco do vault",
                        {"livre_gb": round(livre_gb, 1)})]
    return []


def regra_sumico_retido(ctx) -> list[Disparo]:
    """O reindex segurou a limpeza do indice porque notas demais sumiram do disco (sumico.py)."""
    from . import sumico

    e = sumico.ler()
    if not e:
        return []
    return [Disparo("vault", (
        f"{e.get('notas_sumidas', 0)} notas sumiram do disco de uma vez (de "
        f"{e.get('notas_no_indice', 0)} no indice) e a limpeza do indice foi retida. Confira a "
        "lixeira e a copia local da nuvem, e o historico (delegation-core recover-notes), antes de "
        "soltar com delegation-core reindex --accept-mass-removal"), e)]


def regra_notas_recuperadas(ctx) -> list[Disparo]:
    """O resgate automatico do update gravou notas do historico numa pasta fora do vault."""
    from . import resgate_automatico

    from datetime import date, timedelta

    m = resgate_automatico.ler_marcador()
    if not m or not m.get("gravadas"):
        return []
    try:
        # o aviso vale por uma semana depois da rodada que gravou: sem isto ele
        # ficava aberto para sempre, sem jeito de a pessoa dar por visto
        if date.fromisoformat(str(m.get("data"))) < date.today() - timedelta(days=7):
            return []
    except ValueError:
        pass
    return [Disparo("vault", (
        f"{m['gravadas']} notas que tinham sumido do vault foram recuperadas do historico em "
        f"{m.get('destino')}. Confira e copie de volta as que quiser; nada foi mexido no vault"), m)]


_SO_NA_NUVEM = 0x40000000  # SF_DATALESS do macOS


def regra_notas_so_na_nuvem(ctx) -> list[Disparo]:
    """Notas que o cliente de nuvem deixou so na nuvem (macOS, SF_DATALESS).

    Sob o launchd o daemon nao consegue baixar o conteudo delas: a checagem de
    saude as perde de vista e o reindex nao as le. So le o flag do `stat`, sem
    abrir arquivo, entao custa uma chamada por nota.
    """
    from .listagem_vault import notas_do_vault
    from .notas_na_nuvem import _tem_st_flags

    raiz = Path(ctx.cfg.vault)
    # Sem st_flags no stat (Linux, Windows), a regra nunca dispara: o getattr
    # abaixo daria 0 para toda nota. No gss eram 2,4 s a cada 10 min por nada.
    try:
        if not _tem_st_flags(raiz):
            return []
    except OSError:
        return []
    so_na_nuvem = []
    for rel in notas_do_vault(ctx.cfg):
        try:
            if getattr((raiz / rel).stat(), "st_flags", 0) & _SO_NA_NUVEM:
                so_na_nuvem.append(rel)
        except OSError:
            continue
    if not so_na_nuvem:
        return []
    return [Disparo("vault", (
        f"{len(so_na_nuvem)} notas estao so na nuvem, sem copia neste disco. Marque a pasta do vault "
        "como 'Sempre manter neste dispositivo' no cliente de nuvem"),
        {"notas": len(so_na_nuvem), "exemplos": so_na_nuvem[:10]})]


def regra_segredo_no_vault(ctx) -> list[Disparo]:
    """Nota mudada nos ultimos 2 dias com algo que parece segredo.

    So as recentes: varrer o vault inteiro (31 MB) a cada 10 minutos seria
    desperdicio, e nota antiga ja foi varrida quando era recente. A escrita pelo
    delegation-core ja cobre; isto pega o que entrou por fora (editor, Obsidian,
    copia de arquivo).
    """
    from .listagem_vault import notas_do_vault
    from .segredos import achar

    raiz = Path(ctx.cfg.vault)
    corte = time.time() - 2 * 86400
    token = getattr(ctx.cfg, "server_token", "") or ""
    out = []
    for rel in notas_do_vault(ctx.cfg):
        p = raiz / rel
        try:
            if p.stat().st_mtime < corte:
                continue
            achados = achar(p.read_text(encoding="utf-8", errors="ignore"), (token,) if token else ())
        except OSError:
            continue
        if achados:
            out.append(Disparo(rel, f"possivel segredo em {rel}: " + ", ".join(sorted(achados)),
                               {"tipos": achados}))
    return out


_COMMIT_DO_GRAFO: dict[str, tuple[int, str | None]] = {}
GRAFO_COMMITS_ATRAS = 5


def _commit_do_grafo(caminho: Path) -> str | None:
    """`built_at_commit` do graph.json, lido uma vez por versao do arquivo (o maior tem 153 MB)."""
    import json as _json

    try:
        m = caminho.stat().st_mtime_ns
    except OSError:
        return None
    chave = str(caminho)
    if chave not in _COMMIT_DO_GRAFO or _COMMIT_DO_GRAFO[chave][0] != m:
        try:
            with open(caminho, encoding="utf-8") as f:
                c = _json.load(f).get("built_at_commit")
        except (OSError, ValueError):
            c = None
        _COMMIT_DO_GRAFO[chave] = (m, c if isinstance(c, str) and c else None)
    return _COMMIT_DO_GRAFO[chave][1]


def regra_grafo_desatualizado(ctx) -> list[Disparo]:
    """Grafo de repositorio git construido `GRAFO_COMMITS_ATRAS` ou mais commits antes do HEAD.

    Medido em 27/09: o grafo do delegation-core estava 9 commits atras e o do
    fork 68. Nota ligada a codigo (`vault_note_code`, `graph_notes`) e codigo
    que sumiu (`gone`) so valem com grafo em dia. Fonte que nao e git (copia
    de outro projeto, pacote baixado) nao anda sozinha e fica de fora; grafo
    de subpasta conta so os commits que tocam a subpasta.
    """
    import subprocess

    from . import registro_grafos

    out = []
    for nome, r in sorted((registro_grafos._load_registry(ctx.cfg) or {}).items()):
        src = (r or {}).get("source_path")
        gj = Path(ctx.cfg.graphs_dir) / nome / "graph.json"
        if not src or not Path(src).is_dir() or not gj.is_file():
            continue
        feito = _commit_do_grafo(gj)
        if not feito:
            continue
        try:
            # `-- .`: so commit que toca a pasta do grafo. Grafo de subpasta (o
            # painel, dentro do fork) nao envelhece com commit do resto do repo;
            # pasta fora de git faz o comando falhar e fica de fora
            n = subprocess.run(["git", "-C", src, "rev-list", "--count", f"{feito}..HEAD", "--", "."],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, **sem_janela())
        except (OSError, subprocess.TimeoutExpired):
            continue
        if n.returncode != 0 or not n.stdout.strip().isdigit():
            continue
        atras = int(n.stdout.strip())
        if atras >= GRAFO_COMMITS_ATRAS:
            out.append(Disparo(nome, f"grafo {nome} esta {atras} commits atras do repositorio "
                                     f"(construido em {feito[:8]}); graph_changed_notes lista as notas que "
                                     f"citam o codigo mudado, graph_build_bg refaz",
                               {"commits_atras": atras, "construido_em": feito, "fonte": src}))
    return out


def regras_padrao() -> list[Regra]:
    return [
        Regra("indice_atrasado", regra_indice_atrasado, "aviso", para_s=3600,
              descricao="notas mudaram e nao foram reindexadas por mais de 1 h"),
        Regra("vault_ausente", regra_vault_ausente, "critico",
              descricao="a pasta do vault configurada nao existe; nada e gravado nela ate voltar"),
        Regra("saude_do_vault", regra_saude_do_vault, "aviso", para_s=1800),
        Regra("agenda_falhando", regra_agenda_falhando, "critico"),
        Regra("sentinela_esquecida", regra_sentinela_esquecida, "aviso", para_s=86400),
        Regra("inbox_parado", regra_inbox_parado, "info"),
        Regra("processo_parado", regra_processo_parado, "info"),
        Regra("disco", regra_disco, "critico"),
        Regra("segredo_no_vault", regra_segredo_no_vault, "critico"),
        Regra("sumico_retido", regra_sumico_retido, "critico",
              descricao="o reindex segurou a limpeza: notas demais sumiram do disco de uma vez"),
        Regra("notas_so_na_nuvem", regra_notas_so_na_nuvem, "aviso", para_s=1800,
              descricao="notas que o cliente de nuvem deixou sem copia no disco"),
        Regra("notas_recuperadas", regra_notas_recuperadas, "aviso",
              descricao="o update recuperou do historico notas que o vault perdeu"),
        Regra("grafo_desatualizado", regra_grafo_desatualizado, "info",
              descricao="grafo de codigo varios commits atras do repositorio"),
    ]


# ── avisar ──────────────────────────────────────────────────────────────────

#: Motivos ja ditos no log para nao haver aviso na area de trabalho: um por processo.
_SEM_AVISO_DITO: set[str] = set()


def _texto_applescript(texto) -> str:
    r"""`texto` como literal de texto do AppleScript, ja entre aspas.

    AppleScript Language Guide, classe `text`, "Special String Characters": o
    literal abre e fecha com aspas e, dentro dele, a barra invertida e o
    caractere de escape (`\"` a aspa, `\\` a propria barra, `\n` a quebra de
    linha). Nada mais e especial dentro das aspas, entao com a barra dobrada e
    a aspa escapada o texto nao fecha o literal, venha o que vier nele. A barra
    e dobrada primeiro: depois, as barras dos escapes seriam dobradas junto. A
    quebra de linha vira `\n` porque cada `-e` do osascript e uma linha de
    script (`man osascript`), e o NUL sai: nao cabe num argumento de processo.
    """
    t = str(texto).replace("\x00", "")
    t = t.replace("\\", "\\\\").replace('"', '\\"')
    t = t.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")
    return f'"{t}"'


def _comando_do_aviso(titulo: str, mensagem: str, critico: bool) -> tuple[list[str] | None, str]:
    """(argv que mostra o aviso neste sistema, ""), ou (None, por que nao ha como).

    O texto do alerta vem de dado do usuario (nome de nota, de processo,
    caminho): vai sempre como argumento de uma lista, nunca por um shell.
    """
    if sys.platform == "win32":
        # Sem aviso no Windows por enquanto: nenhum caminho foi medido numa
        # maquina Windows, e um aviso que nao se viu funcionar nao entra. Ate
        # la o alerta fica no log, e o log do daemon diz isso.
        return None, "este pacote ainda nao mostra aviso de area de trabalho no Windows"
    if sys.platform == "darwin":
        if not shutil.which("osascript"):
            return None, "osascript nao esta no PATH"
        # `display notification <texto> with title <texto>`: comando do
        # Standard Additions (AppleScript Language Guide, "Commands Reference",
        # desde o OS X 10.9). `osascript -e <linha>` roda a linha (`man osascript`).
        return ["osascript", "-e", f"display notification {_texto_applescript(mensagem)} "
                                   f"with title {_texto_applescript(titulo)}"], ""
    if not shutil.which("notify-send"):
        return None, "notify-send nao esta no PATH"
    return ["notify-send", "-a", "delegation-core", "-u", "critical" if critico else "normal",
            titulo, mensagem], ""


def avisar(cfg, config_dir: Path, eventos: list[dict]) -> None:
    """Log sempre; area de trabalho se o sistema tiver como e nao estiver desligado.

    Linux e os demais: `notify-send`. macOS: `osascript`. Windows: so o log. Sem
    ter como avisar, uma linha no log do daemon diz isso, uma vez por processo:
    antes o alerta ia para `alertas.log` e ninguem ficava sabendo que nao houve aviso.
    """
    if not eventos:
        return
    log = Path(config_dir) / "alertas.log"
    with log.open("a", encoding="utf-8") as f:
        for e in eventos:
            f.write(json.dumps({"quando": datetime.now().isoformat(timespec="seconds"), **e},
                               ensure_ascii=False) + "\n")
    if not getattr(cfg, "alertas_desktop", True):
        return
    for e in eventos:
        titulo = ("delegation-core: " + ("resolvido" if e["tipo"] == "resolvido" else e["severidade"]))
        critico = e.get("severidade") == "critico" and e["tipo"] == "aberto"
        comando, motivo = _comando_do_aviso(titulo, e.get("mensagem", ""), critico)
        if comando is None:
            if motivo not in _SEM_AVISO_DITO:
                _SEM_AVISO_DITO.add(motivo)
                logger.info("alertas sem aviso na area de trabalho (%s): ficam so em %s", motivo, log)
            return
        try:
            subprocess.run(comando, timeout=5, check=False, capture_output=True, **sem_janela())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # executavel que sumiu, nao respondeu ou recusou o argumento: o alerta ja esta no log


# ── o vigia ─────────────────────────────────────────────────────────────────

def _exigir_algum_resumo(r: dict) -> None:
    """Rodada da digestao em que nada saiu e algo falhou e falha da tarefa, para o alerta abrir na segunda.

    Devolvendo resultado, a mesma transcricao falhou numa instalacao de 03 a 08/12/2026 com `ultimo_status`
    ok e `falhas_seguidas` 0. Vale para a rodada noturna e para a que roda em segundo plano.
    """
    falhas = r.get("falhas") or []
    if r.get("feitos") or r.get("vazias") or not (falhas or r.get("servidor_travado")):
        return
    motivos = "; ".join(f"{f.get('transcricao')}: {f.get('erro')}" for f in falhas[:3])
    raise RuntimeError(f"digestao sem nenhum resumo, {len(falhas)} falhas: {motivos or r.get('servidor_travado')}")


class Vigia:
    """A agenda, o motor de alertas e as acoes, montados sobre os objetos do daemon."""

    def __init__(self, cfg, vault, tracker=None, config_dir: Path | None = None, submeter=None):
        from .config import CONFIG_DIR

        self.cfg = cfg
        self.vault = vault
        self.tracker = tracker
        self.config_dir = Path(config_dir or CONFIG_DIR)
        self.submeter = submeter  # jobs.submit, para acoes que ja tem exclusividade la
        self._rodando = threading.local()  # .nome: a tarefa que esta thread executa (ver `rodar`)
        tarefas, self.erros_de_config = tarefas_em_vigor(cfg, self.acoes())
        self.agenda = Agenda(self.config_dir / "agenda.json", tarefas, substituir=substituir)
        self.agenda.destravar_orfas()
        self.alertas = MotorDeAlertas(self.config_dir / "alertas.json", regras_padrao(), substituir=substituir)
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    def contexto(self):
        return SimpleNamespace(cfg=self.cfg, vault=self.vault, tracker=self.tracker,
                               agenda=self.agenda, config_dir=self.config_dir)

    # ── acoes ──────────────────────────────────────────────────────────────

    def acoes(self) -> dict:
        from . import historico_vault

        def historico(args):
            return historico_vault.fotografar(self.cfg, origem="agenda")

        def podar(args):
            h = historico_vault.abrir(self.cfg)
            return None if h is None else h.podar(manter_por_nota=int(args.get("manter_por_nota", 50)))

        def reindex(args):
            if self.submeter is None:
                return {"reindexadas": self.vault.reindex_vault(force=False)}
            # pela fila de jobs, que ja recusa segundo reindex simultaneo
            fn = self._com_desfecho(self.vault.reindex_vault)
            return EmSegundoPlano(job_id=self.submeter("vault_reindex:incremental", fn, force=False))

        def alertas(args):
            r = self.alertas.avaliar(self.contexto())
            avisar(self.cfg, self.config_dir, r["eventos"])
            saida = {"abertos": len(r["abertos"]), "pendentes": len(r["pendentes"]),
                     "eventos": [f"{e['tipo']}: {e['regra']} {e['sujeito']}" for e in r["eventos"]]}
            # o que o hook de inicio de sessao mostra: gravado aqui porque esta
            # e a tarefa que ja roda a cada 10 min e ja tem os alertas abertos
            try:
                from . import atencao
                saida["atencao"] = atencao.gravar(self.cfg, self.config_dir, self.alertas.abertos())
            except Exception as e:  # noqa: BLE001
                saida["atencao"] = {"erro": str(e)[:200]}
            return saida

        def lexico(args):
            from . import busca_hibrida
            return busca_hibrida.sincronizar(self.cfg)

        def sonho(args):
            from . import sonho_vault
            r = sonho_vault.sonhar_e_registrar(self.vault, dias=float(args.get("dias", 1)))
            if r.get("error"):  # modelo mudo: devolvido como resultado, a agenda gravava ok
                raise RuntimeError(r["error"])
            return {k: (len(v) if isinstance(v, list) else v) for k, v in r.items()}

        def boletim(args):
            from . import boletim as _boletim
            return _boletim.gerar(self.vault, self.config_dir, self.tracker, horas=float(args.get("horas", 24)))

        def digestao(args):
            from . import digestao_vault
            extra = {"prazo_s": float(args["prazo_s"])} if args.get("prazo_s") is not None else {}
            if args.get("em_segundo_plano"):
                # A agenda roda uma tarefa por vez: uma digestao de 15 min segurava
                # os alertas de 10 em 10 min. Numa thread propria ela nao segura
                # nada; a trava do digerir impede duas ao mesmo tempo.
                def trabalho():
                    try:
                        r = digestao_vault.digerir(self.vault, maximo=int(args.get("maximo", 5)), **extra)
                        logger.info("digestao em segundo plano: %s",
                                    {k: (len(v) if isinstance(v, list) else v) for k, v in r.items()})
                        _exigir_algum_resumo(r)
                    except Exception:  # noqa: BLE001 - a thread nao tem quem a ouca
                        logger.exception("digestao em segundo plano falhou")
                        raise
                    return r
                feito = self._com_desfecho(trabalho)

                def fundo():
                    try:
                        feito()
                    except Exception:  # noqa: BLE001 - ja esta no log e no estado da agenda
                        pass
                threading.Thread(target=fundo, name="digestao", daemon=True).start()
                return EmSegundoPlano(em_segundo_plano=True)
            r = digestao_vault.digerir(self.vault, maximo=int(args.get("maximo", 5)), **extra)
            saida = {k: (len(v) if isinstance(v, list) else v) for k, v in r.items()}
            if r.get("falhas"):
                # Sem isto a agenda so dizia "falhas: 5", noite apos noite, e o motivo se perdia.
                saida["motivos"] = [f"{f.get('transcricao')}: {f.get('erro')}" for f in r["falhas"][:3]]
            _exigir_algum_resumo(r)
            return saida

        def fatos(args):
            from . import fatos_vault
            return fatos_vault.extrair_pendentes(self.vault, maximo=int(args.get("maximo", 40)))

        def baixar_nuvem(args):
            from . import notas_na_nuvem
            return notas_na_nuvem.baixar(Path(self.cfg.vault), maximo=int(args.get("maximo", 200)))

        return {"historico": historico, "podar_historico": podar, "reindex": reindex,
                "alertas": alertas, "lexico": lexico, "sonho": sonho, "boletim": boletim,
                "digestao": digestao, "fatos": fatos, "baixar_nuvem": baixar_nuvem}

    def rodar(self, nome: str, agora: datetime | None = None) -> dict:
        t = self.agenda.tarefas.get(nome)
        if t is None:
            return {"error": f"Scheduled task not found: {nome}"}
        acao = self.acoes().get(t.acao)
        if acao is None:
            return {"error": f"Unknown action '{t.acao}' for task {nome}"}
        if t.acao not in ACOES_SEM_VAULT and not raiz_vault.presente(self.cfg.vault):
            # Sem a raiz, as acoes gravam no vault e recriariam a pasta vazia com
            # o nome antigo (raiz_vault.py), ou leriam um vault vazio como verdade.
            # Nao conta como execucao nem como falha: o alerta vault_ausente e o
            # aviso unico, e a tarefa roda no primeiro ciclo depois que a pasta voltar.
            return {"skipped": "vault_missing", "task": nome, "vault": str(self.cfg.vault)}
        self._rodando.nome = nome
        try:
            return self.agenda.executar(t, acao, agora=agora)
        finally:
            self._rodando.nome = None

    def _com_desfecho(self, fn):
        """`fn` que, ao terminar noutra thread, conta a agenda se deu certo. Chamado dentro de `rodar`."""
        nome = getattr(self._rodando, "nome", None)
        if nome is None:
            return fn
        rodada = self.agenda.estado(nome).get("ancora", "")

        def com_desfecho(*args, **kwargs):
            try:
                r = fn(*args, **kwargs)
            except BaseException as ex:
                self.agenda.concluir(nome, rodada, f"{type(ex).__name__}: {ex}")
                raise
            self.agenda.concluir(nome, rodada, str(r["error"]) if isinstance(r, dict) and r.get("error") else None)
            return r
        # A fila junta este pedido a um reindex igual que ja roda, e entao `com_desfecho` nunca e chamado.
        # Se o job em curso e desta mesma tarefa, a falha dele ja foi contada.
        com_desfecho.tarefa = nome
        com_desfecho.ao_juntar = lambda erro, contada: self.agenda.concluir(
            nome, rodada, str(erro) if erro else None, contar=contada != nome)
        return com_desfecho

    def ciclo(self, agora: datetime | None = None) -> list[str]:
        """Roda o que estiver devido, uma tarefa por vez. Devolve os nomes rodados."""
        rodadas = []
        for t in self.agenda.devidas(agora):
            if self._parar.is_set():
                break
            # o mesmo relogio que decidiu que estava devida: sem passar `agora`
            # adiante, a ancora recebia o relogio real e o ciclo seguinte
            # decidia com os dois misturados (pego pelo teste do ciclo)
            self.rodar(t.nome, agora=agora)
            rodadas.append(t.nome)
        return rodadas

    # ── laco do daemon ─────────────────────────────────────────────────────

    def iniciar(self, intervalo: float = 30.0) -> None:
        if self._thread is not None:
            return

        def laco():
            while not self._parar.wait(intervalo):
                try:
                    self.ciclo()
                except Exception as e:  # noqa: BLE001 - o laco nao pode morrer
                    logger.warning("ciclo da agenda falhou: %s", e)
                except KeyboardInterrupt:
                    raise
                except BaseException as e:  # noqa: BLE001 - idem
                    # SystemExit ou CancelledError de uma acao: `Agenda.executar` fecha o estado da
                    # tarefa e deixa subir. Ate 22/12/2026 a excecao encerrava esta thread, e o
                    # threading.excepthook nao imprime SystemExit: a agenda inteira parava calada
                    # ate o daemon reiniciar.
                    logger.warning("ciclo da agenda falhou: %s: %s", type(e).__name__, e)

        self._thread = threading.Thread(target=laco, name="vigia", daemon=True)
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()
