"use strict";
(() => {
  const INTERVALO = 3000, LIMITE = 8000;
  const $ = (id) => document.getElementById(id);
  const RETORNO = 120;            // segundos até voltar sozinho à rodada atual
  let etag = null, falhas = 0;
  let vivo = null;                // último estado recebido do servidor
  let vendo = null;               // rodada anterior em exibição; null = ao vivo
  let alvo = null;                // rodada pedida, ainda a caminho
  let pedido = 0, faltam = 0;

  function el(tag, classe, texto) {
    const x = document.createElement(tag);
    if (classe) x.className = classe;
    if (texto !== undefined) x.textContent = texto;
    return x;
  }

  function jogador(lado, cor) {
    const d = el("div", `jog ${cor}`);
    d.append(el("span", "nome", lado.nome), el("span", "pts", `${lado.pontos} pt · rating ${lado.rating}`));
    return d;
  }

  /* Cabeçalho: sempre reflete o torneio ao vivo, mais a rodada em exibição. */
  function desenharTopo() {
    document.title = vivo.nome;
    $("nome").textContent = vivo.nome;
    document.body.classList.toggle("anterior", vendo !== null);
    const atual = vendo ?? vivo.rodada;
    const concluidas = vivo.mesas.filter((m) => m.resultado).length;

    $("rodada").textContent = vivo.estado === "aguardando" ? "Aguardando início"
      : vivo.estado === "encerrado" && vendo === null ? "Torneio encerrado" : `Rodada ${atual} de ${vivo.total}`;
    $("barra").replaceChildren(...Array.from({ length: vivo.total }, (_, k) => {
      const n = k + 1, botao = el("button"), i = el("i"), b = el("b");
      const parte = n < vivo.rodada ? 1 : n === vivo.rodada ? concluidas / (vivo.mesas.length || 1) : 0;
      b.style.width = `${parte * 100}%`;
      i.append(b);
      botao.type = "button";
      botao.append(i);
      botao.disabled = n > vivo.rodada;
      botao.title = `Rodada ${n}`;
      botao.setAttribute("aria-label", `Ver a rodada ${n}`);
      if (vendo === n) botao.setAttribute("aria-current", "true");
      botao.onclick = () => ir(n);
      return botao;
    }));

    $("anterior").hidden = $("seguinte").hidden = vivo.rodada < 2;
    $("anterior").disabled = atual <= 1;
    $("seguinte").disabled = vendo === null;
    $("ao-vivo").hidden = vendo === null;
  }

  function desenharCorpo(d) {
    const concluidas = d.mesas.filter((m) => m.resultado).length;
    const vazio = d.estado === "aguardando";
    document.querySelector("main").hidden = vazio;
    $("vazio").hidden = !vazio;
    $("vazio-texto").textContent = d.inscritos ? `${d.inscritos} participantes inscritos. O torneio começará em breve.`
      : "O torneio começará em breve.";
    if (vazio) return;

    document.documentElement.style.setProperty("--linhas", Math.max(d.classificacao.length, 8));
    $("titulo-mesas").textContent = d.estado === "andamento"
      ? `Rodada ${d.rodada}: ${concluidas} de ${d.mesas.length} partidas concluídas`
      : `Resultados da rodada ${d.rodada}`;
    $("titulo-classificacao").textContent = vendo === null ? "Classificação" : `Classificação após a rodada ${d.rodada}`;
    $("mesas").replaceChildren(...d.mesas.map((m) => {
      const li = el("li");
      const res = el("div", m.placar ? "res" : "res espera", m.placar ? m.placar.join("–") : "x");
      if (m.wo) res.append(el("small", "", "W.O."));
      li.append(el("div", "n", String(m.mesa)), jogador(m.brancas, "b"), res, jogador(m.pretas, "p"));
      return li;
    }));

    const arb = $("arbitragem");
    arb.replaceChildren();
    const linha = (rotulo, nome, extra, classe) => {
      const s = el("span", classe || "");
      s.append(rotulo + " ", el("b", "", nome), extra || "");
      arb.append(s);
    };
    if (d.estado !== "encerrado") {
      if (d.folga) linha("Folga com W.O. administrativo:", d.folga, " (+1 ponto)", "folga");
      if (d.arbitro) linha("Árbitro:", d.arbitro, d.substituto ? ` · substituto: ${d.substituto}` : "");
    }

    $("tabela").replaceChildren(...d.classificacao.map((x) => {
      const tr = el("tr", `${x.pos <= 3 ? "podio" : ""}${x.fora ? " fora" : ""}`);
      tr.append(el("td", "", `${x.pos}º`), el("td", "", x.nome), el("td", "", x.pontos), el("td", "", x.corte),
        el("td", "", `${x.v}  ${x.e}  ${x.d}`));
      tr.lastChild.style.whiteSpace = "pre";
      return tr;
    }));
  }

  /* --- Rodadas anteriores ------------------------------------------------------- */
  function aoVivo(direcao) {
    vendo = alvo = null;
    pedido += 1;                    // descarta respostas ainda a caminho
    desenharTopo();
    desenharCorpo(vivo);
    if (direcao) deslizar(direcao);
  }

  /* Busca a rodada `n`; só troca a tela quando ela chega. */
  async function mostrar(n, direcao) {
    const meu = ++pedido;
    alvo = n;
    try {
      const r = await fetch(document.body.dataset.url.replace(/estado$/, `rodada/${n}`),
        { cache: "no-store", signal: AbortSignal.timeout(LIMITE) });
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (meu !== pedido) return;   // outra navegação aconteceu enquanto isso
      vendo = n;
      alvo = null;
      desenharTopo();
      desenharCorpo(d);
      if (direcao) deslizar(direcao);
    } catch {
      if (meu === pedido) aoVivo();
    }
  }

  const posicao = () => alvo ?? vendo ?? vivo.rodada;

  function ir(n) {
    if (!vivo || n < 1 || n > vivo.rodada) return;
    const atual = posicao();
    if (n === atual) return;
    faltam = RETORNO;
    contar();
    if (n === vivo.rodada) aoVivo(1);
    else mostrar(n, n < atual ? -1 : 1);
  }

  function deslizar(direcao) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    document.querySelector("main").animate(
      [{ transform: `translateX(${direcao * 5}vw)`, opacity: 0 }, { transform: "none", opacity: 1 }],
      { duration: 300, easing: "ease-out" });
  }

  function contar() {
    $("ao-vivo").querySelector("span").textContent = `(${Math.floor(faltam / 60)}:${String(faltam % 60).padStart(2, "0")})`;
  }

  setInterval(() => {
    if (vendo === null) return;
    faltam -= 1;
    if (faltam <= 0) aoVivo(1); else contar();
  }, 1000);

  const passo = (k) => vivo && ir(posicao() + k);
  $("anterior").onclick = () => passo(-1);
  $("seguinte").onclick = () => passo(1);
  $("ao-vivo").onclick = () => aoVivo(1);

  document.addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "ArrowLeft") passo(-1);
    else if (e.key === "ArrowRight") passo(1);
    else if (e.key === "Escape" && vendo !== null) aoVivo(1);
  });

  let toque = null;
  document.addEventListener("touchstart", (e) => {
    toque = e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : null;
  }, { passive: true });
  document.addEventListener("touchend", (e) => {
    if (!toque) return;
    const dx = e.changedTouches[0].clientX - toque.x, dy = e.changedTouches[0].clientY - toque.y;
    toque = null;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2 * Math.abs(dy)) passo(dx > 0 ? -1 : 1);
  }, { passive: true });

  /* --- Atualização ao vivo --------------------------------------------------------- */
  function receber(d) {
    vivo = d;
    if (vendo !== null && vendo >= d.rodada) vendo = null;      // rodada cancelada ou outro torneio
    desenharTopo();
    if (vendo === null) desenharCorpo(d);
    else if (alvo === null) mostrar(vendo);   // um resultado antigo pode ter sido corrigido
  }

  async function ciclo() {
    const corte = new AbortController();
    const relogio = setTimeout(() => corte.abort(), LIMITE);
    try {
      const r = await fetch(document.body.dataset.url, {
        headers: etag ? { "If-None-Match": etag } : {}, cache: "no-store", signal: corte.signal,
      });
      if (r.status === 200) {
        receber(await r.json());
        etag = r.headers.get("ETag");
      } else if (r.status !== 304) throw new Error(r.status);
      falhas = 0;
    } catch {
      falhas += 1;           // a última tela boa continua visível
    } finally {
      clearTimeout(relogio);
      $("conexao").hidden = falhas < 2;
      setTimeout(ciclo, INTERVALO);
    }
  }
  ciclo();
})();
