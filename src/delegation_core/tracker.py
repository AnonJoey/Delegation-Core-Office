"""
tracker.py — Persistent process registry.

Processes survive server restarts and span multiple sessions.
Stored at ~/.delegation_core/processes.json.
Thread-safe via a threading.Lock; writes are atomic (write-then-rename).
"""

import json
import logging
import shutil
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from .arquivos_json import substituir

logger = logging.getLogger("tracker")

VALID_STATUSES = {"active", "paused", "done", "cancelled"}


class ArmazemIlegivel(OSError):
    """O processes.json existe e nao deu para ler. Quem ia gravar para aqui.

    Uma lista montada em cima de uma leitura que falhou seria gravada por cima do
    arquivo de verdade: medido em 22/12/2026, com JSON quebrado ou com UMA leitura
    negada, o `create` seguinte deixava 1 processo onde havia 25. A mesma classe
    do `LeituraNegada` do localqueue.py. `transitorio` separa a leitura negada
    agora (tentar de novo resolve) do conteudo que nao se le (alguem tem de
    consertar ou tirar o arquivo do caminho).
    """

    def __init__(self, mensagem: str, transitorio: bool):
        super().__init__(mensagem)
        self.transitorio = transitorio


class IdAmbiguo(ValueError):
    """Um pedaco de id que casa com mais de um processo. Ninguem e escolhido e nada e alterado.

    `candidatos` traz id, nome e status de cada um (ate 10), para a resposta dizer quais.
    """

    def __init__(self, process_id: str, achados: list):
        super().__init__(f"'{process_id}' matches {len(achados)} processes; pass the full id")
        self.candidatos = [{"id": p.get("id"), "name": p.get("name"), "status": p.get("status")}
                           for p in achados[:10]]


def _find_process(processes: list, process_id: str) -> dict | None:
    """Find a process by exact ID, falling back to a prefix match that only one process has.

    An exact match always wins. The fallback is prefix-only: IDs are minted as
    "proc_" + a random hex tail, so callers naturally abbreviate from the front
    (e.g. "proc_a1b2"). A suffix match added nothing a prefix match couldn't do
    and actively caused collisions: every "proc_*" id ends in hex, so a bare
    hex fragment could match unrelated processes. v5.1 patch: dropped the
    endswith() arm that the 2026-06-11 fix had removed and v5 reintroduced.

    An empty id finds nothing: every id starts with "", and until 22/12/2026 the
    first process of the file was the one returned. A prefix that several
    processes share raises `IdAmbiguo` with the candidates instead of using the
    first one, which let `update("proc_", status="cancelled")` cancel a process
    nobody named. Same rule as an ambiguous note name in `read_note`.
    """
    if not process_id:
        return None
    for p in processes:
        if p["id"] == process_id:
            return p
    matches = [p for p in processes if p["id"].startswith(process_id)]
    if len(matches) > 1:
        raise IdAmbiguo(process_id, matches)
    return matches[0] if matches else None


def _e_processo(p) -> bool:
    if isinstance(p, dict):
        return True
    logger.error("processes store: an entry that is not an object was left out: %.200r", p)
    return False


def _completo(p: dict) -> dict:
    """A entrada com os campos que o codigo le. Uma so editada a mao, sem `steps` por exemplo, derrubava
    `heartbeat` e `process_list` de toda sessao com KeyError (medido em 29/12/2026)."""
    for campo in ("id", "name", "description", "status", "created", "updated"):
        if not isinstance(p.get(campo), str):
            p[campo] = "" if p.get(campo) is None else str(p[campo])
    for campo, texto in (("steps", "description"), ("notes", "text")):
        itens = p.get(campo)
        if not isinstance(itens, list):  # um texto no lugar da lista vale como item unico, nao some
            itens = [itens] if itens else []
        p[campo] = [i if isinstance(i, dict) else {texto: str(i)} for i in itens]
        for i in p[campo]:
            i.setdefault(texto, "")
    for campo in ("blocked_by", "evidence"):  # opcionais: ausente segue ausente
        if campo in p and not isinstance(p[campo], list):
            p[campo] = [p[campo]] if p[campo] else []
    if "blocked_by" in p:
        p["blocked_by"] = [str(b) for b in p["blocked_by"] if b]
    if "evidence" in p:
        p["evidence"] = [e if isinstance(e, dict) else {"text": str(e)} for e in p["evidence"]]
    for i, s in enumerate(p["steps"]):
        s.setdefault("index", i)
        s["done"] = bool(s.get("done"))
    for n in p["notes"]:
        n["text"] = str(n["text"] or "")
    return p


def _achar_sem_levantar(processes: list, process_id: str) -> dict | None:
    """`_find_process` para referencia ja GRAVADA (um `blocked_by` antigo): ambigua conta como nao achada."""
    try:
        return _find_process(processes, process_id)
    except IdAmbiguo:
        return None


def recibo(proc: dict, step_done: int = -1) -> dict:
    """O que o agente precisa saber depois de atualizar um processo, sem o processo inteiro.

    Medido em 09/12/2026: cada process_update devolvia o processo com todas as notas,
    de 4 a 6 mil caracteres, para confirmar uma linha. O recibo diz o estado que mudou
    e quanto ha la; o inteiro continua em process_get e em process_update_full.
    """
    passos = proc.get("steps", [])
    r = {
        "id": proc.get("id"), "name": proc.get("name"), "status": proc.get("status"),
        "steps_done": sum(1 for x in passos if x.get("done")), "steps_total": len(passos),
        "notes": len(proc.get("notes", [])), "evidence": len(proc.get("evidence", [])),
        "updated": proc.get("updated"),
    }
    for campo in ("verification", "owner", "blocked_by"):
        if proc.get(campo):
            r[campo] = proc[campo]
    if step_done >= len(passos) or step_done < -1:
        r["warning"] = f"step_done={step_done} ignored: the process has {len(passos)} steps (0 to {len(passos) - 1})"
    return r


class ProcessTracker:
    def __init__(self, store_path: Path, cfg=None):
        self.store_path = store_path
        self._cfg = cfg
        self._lock = threading.Lock()
        if not self.store_path.exists():
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Dentro da trava e olhando de novo: dois processos que subiam juntos com o arquivo ausente
                # gravavam `[]` por cima do que o outro tinha acabado de criar (medido em 29/12/2026: 15 a
                # 31 erros e ate 8 arquivos corrompidos em 100 rodadas de 8 processos).
                with self._travado():
                    if not self.store_path.exists():
                        self._write([])
            except OSError:
                # O arquivo vazio inicial e conveniencia: ausente ja e lista vazia.
                # O daemon sobe; a falha esta no log e volta na primeira gravacao.
                pass

    # ── public API ────────────────────────────────────────────────────────────

    def _cobrir(self, texto):
        """Sem credencial: o arquivo e texto claro, e o brief de toda sessao le daqui."""
        from .segredos import proteger
        return proteger(self._cfg, texto)[0] if isinstance(texto, str) else texto

    @contextmanager
    def _travado(self):
        """Trava de thread E de processo: daemon, painel e CLI gravam o mesmo
        arquivo, e o claim so e atomico se ninguem ler no meio.

        As duas num `with` so: se a de arquivo falha (o `.lock` nao abre, ou o
        prazo acaba), a de thread e solta. Numa pilha devolvida sem fechar ela
        ficava presa e a escrita seguinte pendurava (medido em 29/12/2026)."""
        from .locking import arquivo_travado
        with self._lock, arquivo_travado(self.store_path):
            yield

    def create(self, name: str, description: str = "", steps: list | None = None,
               parent: str = "", blocked_by: list | None = None) -> dict:
        name, description = self._cobrir(name), self._cobrir(description)
        steps = [self._cobrir(s) for s in steps or []]
        with self._travado():
            processes = self._read(para_gravar=True)
            proc = {
                "id": "proc_" + uuid.uuid4().hex[:6],
                "name": name,
                "description": description,
                "status": "active",
                "created": _now(),
                "updated": _now(),
                "steps": [
                    {"index": i, "description": s, "done": False, "completed_at": None}
                    for i, s in enumerate(steps or [])
                ],
                "notes": [],
            }
            if parent:
                pai = _find_process(processes, parent)
                proc["parent"] = pai["id"] if pai else parent
            if blocked_by:
                proc["blocked_by"] = [(_find_process(processes, b) or {"id": b})["id"] for b in blocked_by]
            processes.append(proc)
            self._write(processes)
            logger.info("Process created: %s (%s)", proc["id"], name)
            return proc

    def list_processes(self, status: str = "active", query: str = "") -> list:
        processes = self._read()
        if status != "all":
            processes = [p for p in processes if p["status"] == status]
        if query:
            q = query.lower()
            processes = [
                p for p in processes
                if q in p["name"].lower() or q in p["description"].lower()
                or any(q in n["text"].lower() for n in p["notes"])
            ]
        return sorted(processes, key=lambda p: p["updated"], reverse=True)

    def get(self, process_id: str) -> dict | None:
        return _find_process(self._read(), process_id)

    def update(
        self,
        process_id: str,
        note: str = "",
        step_done: int = -1,
        status: str = "",
        evidence: str = "",
        blocked_by: list | None = None,
    ) -> dict | None:
        note, evidence = self._cobrir(note), self._cobrir(evidence)
        with self._travado():
            processes = self._read(para_gravar=True)
            proc = _find_process(processes, process_id)
            if proc is None:
                return None

            changed = False

            if note:
                proc["notes"].append({"text": note, "timestamp": _now()})
                changed = True

            if step_done >= 0:
                steps = proc["steps"]
                if step_done < len(steps):
                    if not steps[step_done].get("done"):  # refeito, o passo perdia a hora em que terminou
                        steps[step_done]["done"] = True
                        steps[step_done]["completed_at"] = _now()
                        changed = True
                else:
                    logger.warning(
                        "step_done=%d out of range for %s (has %d steps)",
                        step_done, process_id, len(steps),
                    )

            if evidence:
                proc.setdefault("evidence", []).append({"text": evidence, "timestamp": _now()})
                changed = True

            if blocked_by is not None:
                proc["blocked_by"] = [(_find_process(processes, b) or {"id": b})["id"]
                                      for b in blocked_by if b]
                changed = True

            if status:
                if status not in VALID_STATUSES:
                    logger.warning("Invalid status '%s' ignored", status)
                else:
                    proc["status"] = status
                    changed = True
                    if status == "done":
                        # O vigia de verificacao do Paperclip: "feito" sem
                        # evidencia fica marcado, nao recusado.
                        proc["verification"] = "verified" if proc.get("evidence") else "missing_evidence"
                    if status in ("done", "cancelled"):
                        proc.pop("owner", None)
                        proc.pop("claimed_at", None)
            if evidence and proc["status"] == "done":  # a evidencia que chega depois do "feito" tambem vale
                proc["verification"] = "verified"

            if changed:
                proc["updated"] = _now()
                self._write(processes)

            return proc

    def claim(self, process_id: str, owner: str, stale_hours: float = 24.0,
              force: bool = False) -> dict:
        """Pega o processo para `owner`, atomico entre processos.

        {"process": ...} se pegou (ou ja era dele); {"error": ..., "owner": ...}
        se outro tem e o claim nao esta velho. Claim velho (sem atualizacao ha
        `stale_hours`) pode ser tomado, e a nota registra de quem.
        """
        from datetime import timedelta
        with self._travado():
            processes = self._read(para_gravar=True)
            proc = _find_process(processes, process_id)
            if proc is None:
                return {"error": f"Process not found: {process_id}"}
            if proc["status"] != "active":
                return {"error": f"process is {proc['status']}, not active"}
            dono = proc.get("owner")
            if dono and dono != owner and not force:
                ref = proc.get("claimed_at") or proc["updated"]
                if proc["updated"] > ref:
                    ref = proc["updated"]
                velho = datetime.fromisoformat(ref) < datetime.now() - timedelta(hours=stale_hours)
                if not velho:
                    return {"error": f"already claimed by {dono}", "owner": dono, "claimed_at": proc.get("claimed_at")}
                proc["notes"].append({"text": f"claim taken from {dono} (stale) by {owner}", "timestamp": _now()})
            abertos = [b for b in proc.get("blocked_by", [])
                       if (_achar_sem_levantar(processes, b) or {}).get("status") != "done"]
            if abertos and not force:
                return {"error": "blocked", "blocked_by": abertos}
            proc["owner"] = owner
            proc["claimed_at"] = _now()
            proc["updated"] = _now()
            self._write(processes)
            return {"process": proc}

    def release(self, process_id: str, owner: str) -> dict:
        with self._travado():
            processes = self._read(para_gravar=True)
            proc = _find_process(processes, process_id)
            if proc is None:
                return {"error": f"Process not found: {process_id}"}
            if proc.get("owner") not in (None, owner):
                return {"error": f"claimed by {proc['owner']}, not {owner}"}
            proc.pop("owner", None)
            proc.pop("claimed_at", None)
            proc["updated"] = _now()
            self._write(processes)
            return {"process": proc}

    def watchdog(self, stale_days: float = 7.0) -> dict:
        """O que precisa de olho: parado, claim esquecido, feito sem evidencia,
        bloqueado por processo cancelado ou inexistente, e ciclo de bloqueio."""
        from datetime import timedelta
        processes = self._read()
        por_id = {p["id"]: p for p in processes}
        corte = (datetime.now() - timedelta(days=stale_days)).isoformat(timespec="seconds")
        achados = {"stale": [], "stale_claims": [], "done_without_evidence": [],
                   "bad_blockers": [], "blocked": [], "cycles": []}
        for p in processes:
            ref = {"id": p["id"], "name": p["name"]}
            if p["status"] == "active" and p["updated"] < corte:
                achados["stale"].append({**ref, "updated": p["updated"]})
                if p.get("owner"):
                    achados["stale_claims"].append({**ref, "owner": p["owner"]})
            if p["status"] == "done" and p.get("verification") == "missing_evidence":
                achados["done_without_evidence"].append(ref)
            if p["status"] == "active":
                for b in p.get("blocked_by", []):
                    alvo = por_id.get(b)
                    if alvo is None or alvo["status"] == "cancelled":
                        achados["bad_blockers"].append({**ref, "blocker": b,
                                                        "reason": "missing" if alvo is None else "cancelled"})
                    elif alvo["status"] != "done":
                        achados["blocked"].append({**ref, "blocker": b})
        # Busca em profundidade por todas as arestas, nao so a primeira de cada no.
        cor: dict[str, int] = {}
        pilha: list[str] = []
        vistos: set = set()

        for raiz in por_id:
            if cor.get(raiz):
                continue
            cor[raiz] = 1
            pilha.append(raiz)
            abertos = [iter(por_id[raiz].get("blocked_by", []))]  # sem recursao: uma cadeia longa a estourava
            while abertos:
                b = next(abertos[-1], None)
                if b is None:
                    abertos.pop()
                    cor[pilha.pop()] = 2
                elif b in por_id and cor.get(b) == 1:
                    ciclo = pilha[pilha.index(b):]
                    if frozenset(ciclo) not in vistos:
                        vistos.add(frozenset(ciclo))
                        achados["cycles"].append(list(ciclo))
                elif b in por_id and not cor.get(b):
                    cor[b] = 1
                    pilha.append(b)
                    abertos.append(iter(por_id[b].get("blocked_by", [])))
        achados["count"] = sum(len(v) for v in achados.values())
        return achados

    def children(self, process_id: str) -> list:
        return [p for p in self._read() if p.get("parent") == process_id]

    def summary(self, max_dias: float = 0, listar: bool = True) -> dict:
        """Compact summary for heartbeat: counts and the most recently updated active processes.

        `max_dias` > 0 leaves an active process not updated for longer out of `active` and counts it in
        `stale_count`, the rule the SessionStart brief uses. `listar=False` (registry off) returns counts only.
        Ate 29/12/2026 saiam os cinco primeiros do arquivo, que sao os mais antigos.
        """
        processes = self._read()
        active = [p for p in processes if p["status"] == "active"]
        paused = [p for p in processes if p["status"] == "paused"]
        contagem = {"active_count": len(active), "paused_count": len(paused)}
        if not listar:
            return {**contagem, "active": []}
        from .hooks.session_start_brief import _separar_parados
        recentes, parados, _ = _separar_parados(active, {"brief_processos_max_dias": max_dias}, datetime.now())
        if parados:
            contagem["stale_count"] = parados
        recentes = sorted(recentes, key=lambda p: str(p.get("updated") or ""), reverse=True)
        return {
            **contagem,
            "active": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "steps_done": f"{sum(s['done'] for s in p['steps'])}/{len(p['steps'])}"
                    if p["steps"] else "open",
                    "updated": p["updated"][:10],
                }
                for p in recentes[:5]  # surface at most 5 in heartbeat
            ],
        }

    # ── internals ─────────────────────────────────────────────────────────────

    def _read(self, para_gravar: bool = False) -> list:
        """Os processos gravados, ou lista vazia quando o arquivo nao serve.

        `para_gravar`: quem vai gravar a lista de volta. Para esse, arquivo que
        existe e nao da para ler levanta `ArmazemIlegivel` no lugar de virar
        lista vazia. Arquivo ausente ou em branco nao guarda processo nenhum e
        segue como lista vazia para todo mundo.

        A checagem de TIPO existe porque tratar so "nao parseia" deixa passar o
        caso pior: um JSON valido do tipo errado. Medido com o arquivo contendo
        `{}`, antes desta guarda:

            ProcessTracker.create(...)  ->  AttributeError: 'dict' object has
                                            no attribute 'append'

        Os outros dois armazens JSON deste projeto ja faziam a mesma checagem --
        `jobs.py` com `isinstance(data, dict)` e `localqueue.py` com
        `isinstance(data, list)` -- e este, que guarda os 129 KB do estado que
        atravessa sessoes, era o unico sem.

        Descarta em voz alta: sobrescrever o estado de processos do usuario em
        silencio seria pior que estourar, porque pelo menos o AttributeError
        aparecia.
        """
        try:
            texto = self.store_path.read_text(encoding="utf-8")
            dados = json.loads(texto) if texto.strip() else []
        except FileNotFoundError:
            return []
        except Exception as e:
            logger.error("Could not read processes store: %s", e)
            if para_gravar:
                transitorio = isinstance(e, OSError)
                raise ArmazemIlegivel(
                    f"processes store at {self.store_path} exists but could not be read ({e}); nothing was "
                    "written. " + ("Try again." if transitorio else
                                   "Fix the file or move it aside, then try again."),
                    transitorio) from e
            return []
        if not isinstance(dados, list):
            logger.error(
                "processes store at %s holds %s, not a list - ignoring it. The "
                "file was not deleted; move it aside if the content matters.",
                self.store_path, type(dados).__name__)
            if para_gravar and dados:
                self._guardar_original()
            return []
        processos = [p for p in dados if _e_processo(p)]
        if para_gravar and len(processos) < len(dados):
            self._guardar_original()
        return [_completo(p) for p in processos]

    def _guardar_original(self) -> None:
        """Copia do arquivo antes de uma gravacao que deixaria de fora o que nao e processo."""
        copia = self.store_path.with_name(f"{self.store_path.name}.malformed-{datetime.now():%Y%m%d-%H%M%S}")
        try:
            shutil.copy2(self.store_path, copia)
        except OSError as e:
            raise ArmazemIlegivel(f"processes store at {self.store_path} holds entries that are not processes and "
                                  f"a copy could not be kept ({e}); nothing was written. Try again.", True) from e
        logger.warning("processes store: the file as it was is kept in %s", copia)

    def _write(self, processes: list):
        """Grava a lista inteira, ou levanta: quem chamou nao pode responder sucesso sem o disco.

        Ate 22/12/2026 a falha ficava so no log e o `create` devolvia o processo
        montado na memoria: `process_create` respondia um id e `active` de um
        processo que nao existia em lugar nenhum.
        """
        tmp = self.store_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(processes, indent=2), encoding="utf-8")
            substituir(tmp, self.store_path)  # atomic on POSIX and Windows
        except Exception as e:
            logger.error("Could not write processes store: %s", e)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
