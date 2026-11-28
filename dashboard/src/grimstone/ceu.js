// O ceu do Observatorio: o grafo do vault desenhado como mapa de estrelas.
//
// Cada nota e uma estrela, cada pasta e uma constelacao (as notas da mesma pasta sao puxadas para a mesma
// regiao do ceu) e cada [[ligacao]] e uma linha fina. O tamanho da estrela e o numero de ligacoes dela.
// Nada de biblioteca de grafo: um canvas 2D e uma simulacao de forcas pequena, com a repulsao calculada
// so entre vizinhas de uma grade, para 1.500 notas rodarem sem travar a janela.
"use strict";

class Ceu {
  constructor(tela, { aoEscolher, aoPassar }) {
    this.tela = tela;
    this.ctx = tela.getContext("2d");
    this.aoEscolher = aoEscolher;
    this.aoPassar = aoPassar;
    this.nos = [];
    this.arestas = [];
    this.porId = new Map();
    this.pastas = [];
    this.vista = { x: 0, y: 0, k: 1 };
    this.calor = 0;
    this.corte = null;          // data limite da linha do tempo ("2026-10-25") ou null
    this.escolhida = null;
    this.sobre = null;
    this.vizinhas = new Set();
    this.poeira = [];
    this.cores = {};
    this.sujo = true;
    this.mexeu = false;         // a pessoa ja moveu a camera? enquanto nao, o ceu se reenquadra sozinho
    this._quadro = this._quadro.bind(this);
    this._ligarEventos();
    this.lerCores();
    this.ajustarTamanho();
    // A tela muda de tamanho sem a janela mudar: o aviso do topo aparece, a fonte carrega, a coluna abre.
    // Sem isto o ceu ficava enquadrado para o tamanho antigo e cortado na borda (visto em 400 px de largura).
    if (window.ResizeObserver) new ResizeObserver(() => { this.ajustarTamanho(); if (!this.mexeu) this.enquadrar(true); }).observe(tela);
    requestAnimationFrame(this._quadro);
  }

  lerCores() {
    const cs = getComputedStyle(document.documentElement);
    const v = (n) => cs.getPropertyValue(n).trim();
    this.cores = { fundo: v("--fundo"), tinta: v("--tinta"), apagado: v("--apagado"), sumido: v("--sumido"),
                   laranja: v("--laranja"), linha: v("--linha") };
    this.sujo = true;
  }

  ajustarTamanho() {
    const r = this.tela.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.larg = Math.max(1, r.width);
    this.alt = Math.max(1, r.height);
    this.tela.width = Math.round(this.larg * dpr);
    this.tela.height = Math.round(this.alt * dpr);
    this.dpr = dpr;
    if (!this.poeira.length) {
      let s = 20261128;
      const acaso = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
      for (let i = 0; i < 260; i++) this.poeira.push([acaso(), acaso(), acaso()]);
    }
    this.sujo = true;
  }

  // ---------------------------------------------------------------- dados

  carregar(grafo) {
    const nos = grafo.nodes || [];
    const pastas = [...new Set(nos.map((n) => n.folder || ""))].sort();
    const raio = 170 + Math.sqrt(nos.length) * 34;
    this.pastas = pastas.map((nome, i) => {
      const a = (i / Math.max(1, pastas.length)) * Math.PI * 2 - Math.PI / 2;
      return { nome, x: Math.cos(a) * raio, y: Math.sin(a) * raio, n: 0, cx: 0, cy: 0 };
    });
    const ancora = new Map(this.pastas.map((p) => [p.nome, p]));
    this.porId = new Map();
    this.nos = nos.map((n) => {
      const p = ancora.get(n.folder || "");
      const h = Ceu.hash(n.id);
      const a = (h % 3600) / 3600 * Math.PI * 2;
      const d = 30 + ((h >>> 12) % 1000) / 1000 * (60 + Math.sqrt(nos.length) * 6);
      const data = (/(\d{4}-\d{2}-\d{2})/.exec((n.path || "").split("/").pop() || "") || [])[1] || "";
      const no = { id: n.id, titulo: n.title || n.id, pasta: n.folder || "", caminho: n.path, data,
                   x: p.x + Math.cos(a) * d, y: p.y + Math.sin(a) * d, vx: 0, vy: 0, grau: 0, ancora: p };
      this.porId.set(no.id, no);
      return no;
    });
    this.arestas = [];
    for (const e of grafo.edges || []) {
      const a = this.porId.get(e.source), b = this.porId.get(e.target);
      if (!a || !b) continue;
      a.grau++; b.grau++;
      this.arestas.push([a, b]);
    }
    this.vizinhanca = new Map();
    for (const [a, b] of this.arestas) {
      (this.vizinhanca.get(a) || this.vizinhanca.set(a, new Set()).get(a)).add(b);
      (this.vizinhanca.get(b) || this.vizinhanca.set(b, new Set()).get(b)).add(a);
    }
    this.datas = [...new Set(this.nos.map((n) => n.data).filter(Boolean))].sort();
    this.calor = 1;
    this.escolhida = this.sobre = null;
    this.vizinhas = new Set();
    this.enquadrar(true);
  }

  static hash(texto) {
    let h = 2166136261;
    for (let i = 0; i < texto.length; i++) { h ^= texto.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }

  visivel(no) { return !this.corte || !no.data || no.data <= this.corte; }

  contarVisiveis() {
    let n = 0;
    for (const no of this.nos) if (this.visivel(no)) n++;
    return n;
  }

  // ---------------------------------------------------------------- forcas

  _passo() {
    const nos = this.nos, calor = this.calor;
    const CELULA = 70, grade = new Map();
    for (const n of nos) {
      const chave = Math.floor(n.x / CELULA) + "," + Math.floor(n.y / CELULA);
      (grade.get(chave) || grade.set(chave, []).get(chave)).push(n);
    }
    for (const n of nos) {
      const gx = Math.floor(n.x / CELULA), gy = Math.floor(n.y / CELULA);
      for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) {
        const vizinhos = grade.get((gx + dx) + "," + (gy + dy));
        if (!vizinhos) continue;
        for (const m of vizinhos) {
          if (m === n) continue;
          let ex = n.x - m.x, ey = n.y - m.y;
          let d2 = ex * ex + ey * ey;
          if (d2 < 0.01) { ex = (Ceu.hash(n.id) % 7) - 3; ey = (Ceu.hash(m.id) % 7) - 3; d2 = ex * ex + ey * ey + 1; }
          if (d2 > CELULA * CELULA) continue;
          const f = 260 / d2;
          n.vx += ex * f; n.vy += ey * f;
        }
      }
      n.vx += (n.ancora.x - n.x) * 0.03;
      n.vy += (n.ancora.y - n.y) * 0.03;
    }
    for (const [a, b] of this.arestas) {
      const ex = b.x - a.x, ey = b.y - a.y;
      const d = Math.sqrt(ex * ex + ey * ey) || 1;
      const f = (d - 46) * (a.ancora === b.ancora ? 0.02 : 0.0025);
      const fx = ex / d * f, fy = ey / d * f;
      a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
    }
    for (const n of nos) {
      n.vx *= 0.82; n.vy *= 0.82;
      const v = Math.sqrt(n.vx * n.vx + n.vy * n.vy);
      const teto = 30 * calor + 2;
      if (v > teto) { n.vx *= teto / v; n.vy *= teto / v; }
      n.x += n.vx * calor; n.y += n.vy * calor;
    }
    this.calor *= 0.985;
    if (this.calor < 0.02) this.calor = 0;
  }

  // ---------------------------------------------------------------- camera

  enquadrar(imediato) {
    if (!this.nos.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of this.nos) {
      x0 = Math.min(x0, n.ancora.x - 190); y0 = Math.min(y0, n.ancora.y - 190);
      x1 = Math.max(x1, n.ancora.x + 190); y1 = Math.max(y1, n.ancora.y + 190);
    }
    const k = Math.min(this.larg / (x1 - x0), (this.alt - 60) / (y1 - y0), 2.2);
    this.alvo = { k, x: this.larg / 2 - (x0 + x1) / 2 * k, y: (this.alt - 40) / 2 - (y0 + y1) / 2 * k };
    if (imediato) { this.vista = { ...this.alvo }; this.alvo = null; }
    this.sujo = true;
  }

  centrarEm(no) {
    this.mexeu = true;
    const k = Math.max(this.vista.k, 1.25);
    this.alvo = { k, x: this.larg / 2 - no.x * k, y: this.alt / 2 - no.y * k };
  }

  aproximar(fator, px = this.larg / 2, py = this.alt / 2) {
    const k = Math.min(6, Math.max(0.08, this.vista.k * fator));
    const r = k / this.vista.k;
    this.vista = { k, x: px - (px - this.vista.x) * r, y: py - (py - this.vista.y) * r };
    this.alvo = null;
    this.sujo = true;
  }

  paraTela(n) { return [n.x * this.vista.k + this.vista.x, n.y * this.vista.k + this.vista.y]; }

  raio(n) { return 1.1 + Math.min(5, Math.sqrt(n.grau) * 0.75); }

  // ---------------------------------------------------------------- selecao

  escolher(id, { centrar = true } = {}) {
    const no = typeof id === "string" ? this.porId.get(id) : id;
    this.escolhida = no || null;
    this.vizinhas = no ? (this.vizinhanca.get(no) || new Set()) : new Set();
    if (no && centrar) this.centrarEm(no);
    this.sujo = true;
    return no || null;
  }

  porCaminho(caminho) { return this.nos.find((n) => n.caminho === caminho) || null; }

  _noEm(px, py) {
    let melhor = null, dist = 14 * 14;
    for (const n of this.nos) {
      if (!this.visivel(n)) continue;
      const [x, y] = this.paraTela(n);
      const d = (x - px) * (x - px) + (y - py) * (y - py);
      if (d < dist) { dist = d; melhor = n; }
    }
    return melhor;
  }

  _ligarEventos() {
    const t = this.tela;
    let arrasto = null;
    const pos = (e) => { const r = t.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    t.addEventListener("pointerdown", (e) => {
      const [x, y] = pos(e);
      arrasto = { x, y, vx: this.vista.x, vy: this.vista.y, andou: false };
      t.setPointerCapture(e.pointerId);
    });
    t.addEventListener("pointermove", (e) => {
      const [x, y] = pos(e);
      if (arrasto) {
        if (Math.abs(x - arrasto.x) + Math.abs(y - arrasto.y) > 4) arrasto.andou = true;
        if (arrasto.andou) {
          t.classList.add("arrastando");
          this.vista.x = arrasto.vx + (x - arrasto.x);
          this.vista.y = arrasto.vy + (y - arrasto.y);
          this.alvo = null;
          this.mexeu = true;
          this.sujo = true;
        }
        return;
      }
      const no = this._noEm(x, y);
      if (no !== this.sobre) {
        this.sobre = no;
        this.sujo = true;
        this.aoPassar(no, no ? this.paraTela(no) : null);
      }
    });
    const soltar = (e) => {
      if (!arrasto) return;
      const [x, y] = pos(e);
      const foiClique = !arrasto.andou;
      arrasto = null;
      t.classList.remove("arrastando");
      if (foiClique) {
        const no = this._noEm(x, y);
        if (no) { this.escolher(no, { centrar: false }); this.aoEscolher(no); }
      }
    };
    t.addEventListener("pointerup", soltar);
    t.addEventListener("pointercancel", () => { arrasto = null; t.classList.remove("arrastando"); });
    t.addEventListener("pointerleave", () => { if (this.sobre) { this.sobre = null; this.sujo = true; this.aoPassar(null, null); } });
    t.addEventListener("wheel", (e) => {
      e.preventDefault();
      const [x, y] = pos(e);
      this.aproximar(Math.exp(-e.deltaY * 0.0016), x, y);
      this.mexeu = true;
    }, { passive: false });
    t.addEventListener("dblclick", () => { this.mexeu = false; this.enquadrar(false); });
  }

  // ---------------------------------------------------------------- desenho

  _quadro() {
    if (this.calor > 0 && this.nos.length) {
      const passos = this.nos.length > 900 ? 1 : 2;
      for (let i = 0; i < passos; i++) this._passo();
      this.sujo = true;
    }
    if (this.alvo) {
      const v = this.vista, a = this.alvo;
      v.x += (a.x - v.x) * 0.16; v.y += (a.y - v.y) * 0.16; v.k += (a.k - v.k) * 0.16;
      if (Math.abs(a.x - v.x) + Math.abs(a.y - v.y) < 0.5 && Math.abs(a.k - v.k) < 0.002) { this.vista = { ...a }; this.alvo = null; }
      this.sujo = true;
    }
    if (this.sujo && !this.tela.closest("[hidden]")) { this._desenhar(); this.sujo = false; }
    requestAnimationFrame(this._quadro);
  }

  _estrela(x, y, r) {
    const c = this.ctx, fino = r * 0.22;
    c.beginPath();
    c.moveTo(x, y - r * 2.4); c.quadraticCurveTo(x + fino, y - fino, x + r * 2.4, y);
    c.quadraticCurveTo(x + fino, y + fino, x, y + r * 2.4);
    c.quadraticCurveTo(x - fino, y + fino, x - r * 2.4, y);
    c.quadraticCurveTo(x - fino, y - fino, x, y - r * 2.4);
    c.fill();
  }

  _desenhar() {
    const c = this.ctx, k = this.vista.k, co = this.cores;
    c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    c.fillStyle = co.fundo;
    c.fillRect(0, 0, this.larg, this.alt);

    // Poeira: pontos fixos na tela, para o ceu nao parecer vazio quando o vault e pequeno.
    c.fillStyle = co.sumido;
    for (const [px, py, pt] of this.poeira) {
      c.globalAlpha = 0.18 + pt * 0.35;
      c.fillRect(Math.round(px * this.larg), Math.round(py * this.alt), 1, 1);
    }
    c.globalAlpha = 1;
    if (!this.nos.length) return;

    const foco = this.escolhida || this.sobre;
    const perto = foco ? (this.vizinhanca.get(foco) || new Set()) : null;

    // Linhas das constelacoes.
    c.lineWidth = 1;
    c.strokeStyle = co.tinta;
    c.globalAlpha = foco ? 0.035 : Math.min(0.13, 0.05 + 0.05 * k);
    c.beginPath();
    for (const [a, b] of this.arestas) {
      if (!this.visivel(a) || !this.visivel(b)) continue;
      if (foco && (a === foco || b === foco)) continue;
      const [ax, ay] = this.paraTela(a), [bx, by] = this.paraTela(b);
      if ((ax < 0 && bx < 0) || (ay < 0 && by < 0) || (ax > this.larg && bx > this.larg) || (ay > this.alt && by > this.alt)) continue;
      c.moveTo(ax, ay); c.lineTo(bx, by);
    }
    c.stroke();
    if (foco) {
      c.globalAlpha = 0.9;
      c.strokeStyle = co.laranja;
      c.beginPath();
      for (const [a, b] of this.arestas) {
        if (a !== foco && b !== foco) continue;
        if (!this.visivel(a) || !this.visivel(b)) continue;
        const [ax, ay] = this.paraTela(a), [bx, by] = this.paraTela(b);
        c.moveTo(ax, ay); c.lineTo(bx, by);
      }
      c.stroke();
    }
    c.globalAlpha = 1;

    // Estrelas. As pastas guardam o centro das suas, para o rotulo da constelacao.
    for (const p of this.pastas) { p.n = 0; p.cx = 0; p.cy = 0; }
    for (const n of this.nos) {
      if (!this.visivel(n)) continue;
      const [x, y] = this.paraTela(n);
      n.ancora.n++; n.ancora.cx += x; n.ancora.cy += y;
      if (x < -20 || y < -20 || x > this.larg + 20 || y > this.alt + 20) continue;
      const r = this.raio(n) * Math.min(1.8, Math.max(0.55, Math.sqrt(k)));
      const eFoco = n === foco, eVizinha = perto && perto.has(n);
      c.globalAlpha = foco && !eFoco && !eVizinha ? 0.28 : 1;
      c.fillStyle = eFoco || n === this.escolhida ? co.laranja : co.tinta;
      if (n.grau >= 6 || eFoco) this._estrela(x, y, Math.max(1.6, r * 0.8));
      else { c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill(); }
    }
    c.globalAlpha = 1;

    // Rotulos: o nome das constelacoes de longe, o titulo das vizinhas de perto.
    c.textBaseline = "middle";
    c.font = `500 11px ${getComputedStyle(document.documentElement).getPropertyValue("--mono")}`;
    if (k < 1.7) {
      c.textAlign = "center";
      c.fillStyle = co.apagado;
      c.globalAlpha = foco ? 0.4 : 0.85;
      for (const p of this.pastas) {
        if (!p.n) continue;
        const rotulo = "[ " + (p.nome || "/").toUpperCase() + " ]";
        const x = p.cx / p.n, y = p.cy / p.n - (60 + Math.sqrt(p.n) * 5) * Math.min(1, k * 1.4);
        c.fillText(rotulo, x, y);
      }
      c.globalAlpha = 1;
    }
    c.textAlign = "left";
    if (foco) {
      c.fillStyle = co.tinta;
      const mostrar = [foco, ...(perto ? [...perto].filter((n) => this.visivel(n)).slice(0, 14) : [])];
      for (const n of mostrar) {
        const [x, y] = this.paraTela(n);
        c.globalAlpha = n === foco ? 1 : 0.8;
        c.fillStyle = n === foco ? co.laranja : co.tinta;
        c.fillText(Ceu.cortar(n.titulo, 46), x + this.raio(n) * 2.4 + 6, y);
      }
      c.globalAlpha = 1;
    } else if (k > 1.9) {
      c.fillStyle = co.apagado;
      for (const n of this.nos) {
        if (n.grau < 3 || !this.visivel(n)) continue;
        const [x, y] = this.paraTela(n);
        if (x < 0 || y < 0 || x > this.larg || y > this.alt) continue;
        c.fillText(Ceu.cortar(n.titulo, 38), x + 8, y);
      }
    }
  }

  static cortar(texto, n) { return texto.length > n ? texto.slice(0, n - 1) + "…" : texto; }
}

window.Ceu = Ceu;
