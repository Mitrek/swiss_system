"use strict";
/* Chess Arcade. O servidor é a autoridade: este arquivo só desenha, envia o lance pretendido
   e anima o resultado. Não há solução, pontuação nem tempo oficial calculados aqui. */
(() => {
  const $ = (id) => document.getElementById(id);
  const API = document.body.dataset.api;
  const CSRF = document.querySelector("meta[name=csrf]").content;
  const LIMITE = 10000;
  const OCIOSO_JOGO = 5 * 60 * 1000, OCIOSO_FIM = 2 * 60 * 1000;   // quiosque volta sozinho
  const GLIFO = { k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" };
  const NOME = { k: "rei", q: "dama", r: "torre", b: "bispo", n: "cavalo", p: "peão" };
  const TEXTO = "︎";            // impede que o celular desenhe a peça como emoji

  let estado = null;                 // última resposta do servidor
  let selecionada = null, girado = false, ocupado = false, demoAtiva = false;
  let faseVista = null, ultimaFinal = null;
  let relogio = { base: 0, desde: 0, ativo: false };
  let atividade = Date.now();
  let somLigado = localStorage.getItem("museu-som") !== "0";

  function el(tag, classe, texto) {
    const x = document.createElement(tag);
    if (classe) x.className = classe;
    if (texto !== undefined) x.textContent = texto;
    return x;
  }

  /* --- Servidor ------------------------------------------------------------------------ */
  async function api(caminho, corpo) {
    const opcoes = corpo === undefined
      ? { cache: "no-store", headers: { Accept: "application/json" } }
      : { method: "POST", cache: "no-store", body: JSON.stringify(corpo),
          headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF": CSRF } };
    opcoes.signal = AbortSignal.timeout(LIMITE);
    let r;
    try {
      r = await fetch(API + caminho, opcoes);
    } catch (e) {
      $("conexao").hidden = false;
      setTimeout(() => { $("conexao").hidden = true; }, 4000);
      throw Object.assign(new Error("Sem conexão"), { status: 0, dados: {} });
    }
    $("conexao").hidden = true;
    let dados = {};
    try { dados = await r.json(); } catch { /* resposta sem corpo */ }
    if (!r.ok) throw Object.assign(new Error(dados.erro || "Falha no servidor"), { status: r.status, dados });
    return dados;
  }

  /* --- Som: bipes de fliperama gerados na hora, sem arquivos ------------------------------- */
  let audio = null;
  const SONS = {
    clique: [[660, .04]], ok: [[523, .07], [784, .1]], erro: [[196, .12, "sawtooth"], [147, .22, "sawtooth"]],
    acerto: [[523, .08], [659, .08], [784, .08], [1047, .2]], fase: [[392, .09], [523, .09], [659, .14]],
    fim: [[523, .12], [659, .12], [784, .12], [1047, .12], [784, .1], [1047, .35]], resposta: [[440, .05]],
  };
  function tocar(nome) {
    if (!somLigado) return;
    try {
      audio ??= new AudioContext();
      let t = audio.currentTime + .01;
      for (const [freq, dur, tipo] of SONS[nome]) {
        const o = audio.createOscillator(), g = audio.createGain();
        o.type = tipo || "square";
        o.frequency.value = freq;
        g.gain.setValueAtTime(.05, t);
        g.gain.exponentialRampToValueAtTime(.0001, t + dur);
        o.connect(g).connect(audio.destination);
        o.start(t);
        o.stop(t + dur);
        t += dur;
      }
    } catch { /* navegador sem áudio */ }
  }

  /* --- Telas ------------------------------------------------------------------------------- */
  function mostrarTela(qual) {
    for (const t of ["inicio", "jogo", "fim"]) $(`tela-${t}`).hidden = t !== qual;
    $("hud").hidden = qual !== "jogo";
    window.scrollTo({ top: 0 });
  }

  const doisDigitos = (n) => String(n).padStart(2, "0");
  function relogioTexto(ms) {
    const s = Math.floor(ms / 1000);
    return s >= 3600 ? `${Math.floor(s / 3600)}:${doisDigitos(Math.floor(s / 60) % 60)}:${doisDigitos(s % 60)}`
      : `${doisDigitos(Math.floor(s / 60))}:${doisDigitos(s % 60)}`;
  }
  const placar = (n) => String(n).padStart(6, "0");

  /* --- Ranking ------------------------------------------------------------------------------ */
  async function carregarRanking() {
    try {
      const { ranking } = await api("ranking");
      const linhas = () => {
        if (!ranking.length) {
          const tr = el("tr"), td = el("td", "vazio", "Seja o primeiro do ranking!");
          td.colSpan = 4;
          tr.append(td);
          return [tr];
        }
        return ranking.map((x) => {
          const tr = el("tr", x.posicao === 1 ? "primeiro" : "");
          if (ultimaFinal && x.posicao === ultimaFinal.posicao) tr.classList.add("eu");
          tr.append(el("td", "", `${x.posicao}º`), el("td", "", x.apelido),
            el("td", "", x.pontos.toLocaleString("pt-BR")), el("td", "", relogioTexto(x.tempo_ms)));
          return tr;
        });
      };
      for (const corpo of document.querySelectorAll(".ranking-corpo")) corpo.replaceChildren(...linhas());
      const topo = ranking[0];
      $("high-score").textContent = topo ? placar(topo.pontos) : "------";
      $("high-nome").textContent = topo ? `${topo.apelido} · ${relogioTexto(topo.tempo_ms)}` : "";
    } catch { /* o ranking volta na próxima vez */ }
  }

  /* --- Tabuleiro ------------------------------------------------------------------------------ */
  const COLUNAS = "abcdefgh";
  function lerFen(fen) {
    const pos = {};
    fen.split(" ")[0].split("/").forEach((linha, i) => {
      let c = 0;
      for (const ch of linha) {
        if (/\d/.test(ch)) c += Number(ch);
        else {
          pos[COLUNAS[c] + (8 - i)] = { t: ch.toLowerCase(), cor: ch === ch.toUpperCase() ? "w" : "b" };
          c += 1;
        }
      }
    });
    return pos;
  }

  function desenharTabuleiro(fen, opcoes = {}) {
    const pos = opcoes.posicao || lerFen(fen);
    const legais = opcoes.legais || [];
    const ultimo = opcoes.ultimo;
    const destinos = selecionada ? legais.filter((u) => u.startsWith(selecionada)).map((u) => u.slice(2, 4)) : [];
    const linhas = girado ? [1, 2, 3, 4, 5, 6, 7, 8] : [8, 7, 6, 5, 4, 3, 2, 1];
    const cols = girado ? [...COLUNAS].reverse() : [...COLUNAS];
    const casas = [];
    linhas.forEach((lin, i) => cols.forEach((col, j) => {
      const nome = col + lin, peca = pos[nome];
      const b = el("button", (COLUNAS.indexOf(col) + lin) % 2 === 1 ? "casa escura" : "casa");
      b.type = "button";
      b.dataset.casa = nome;
      b.setAttribute("role", "gridcell");
      if (peca) b.append(el("span", `p ${peca.cor}`, GLIFO[peca.t] + TEXTO));
      if (j === 0) b.append(el("span", "coord lin", String(lin)));
      if (i === 7) b.append(el("span", "coord col", col));
      if (ultimo && (ultimo.slice(0, 2) === nome || ultimo.slice(2, 4) === nome)) b.classList.add("ultimo");
      if (opcoes.xeque === nome) b.classList.add("xeque");
      if (selecionada === nome) b.classList.add("sel");
      if (destinos.includes(nome)) b.classList.add("destino", ...(peca ? ["captura"] : []));
      b.setAttribute("aria-label", `${nome}, ${peca ? `${NOME[peca.t]} ${peca.cor === "w" ? "branco" : "preto"}` : "vazia"}`
        + (destinos.includes(nome) ? ", destino possível" : ""));
      casas.push(b);
    }));
    const tab = $("tabuleiro");
    tab.replaceChildren(...casas);
    tab.classList.toggle("bloqueado", !!opcoes.bloqueado);
  }

  function redesenhar() {
    const d = estado?.desafio;
    if (!d) return;
    desenharTabuleiro(d.fen, { legais: d.legais, ultimo: d.ultimo, xeque: d.xeque, bloqueado: ocupado || !d.legais.length });
  }

  $("tabuleiro").addEventListener("click", (e) => {
    const casa = e.target.closest(".casa");
    const d = estado?.desafio;
    if (!casa || !d || ocupado || demoAtiva || !d.legais.length) return;
    const nome = casa.dataset.casa;
    if (selecionada && d.legais.some((u) => u.startsWith(selecionada + nome))) {
      jogar(selecionada, nome);
      return;
    }
    selecionada = d.legais.some((u) => u.startsWith(nome)) && selecionada !== nome ? nome : null;
    if (selecionada) tocar("clique");
    redesenhar();
    if (selecionada) document.querySelector(`.casa[data-casa="${selecionada}"]`)?.focus();
  });

  /* --- Partida ----------------------------------------------------------------------------- */
  function carimbo(texto, classe) {
    const c = $("carimbo");
    c.hidden = true;
    c.className = `carimbo ${classe}`;
    c.textContent = texto;
    void c.offsetWidth;             // reinicia a animação
    c.hidden = false;
  }

  function mensagem(texto, classe = "") {
    const m = $("mensagem");
    m.textContent = texto || " ";
    m.className = `mensagem ${classe}`;
  }

  function sequencia(lista, historico) {
    lista.replaceChildren(...[...historico].map((ch) => {
      const li = el("li", ch, { A: "✓", E: "✗", P: "»" }[ch]);
      li.title = { A: "Acerto", E: "Erro", P: "Fase pulada" }[ch];
      return li;
    }));
  }

  function atualizarHud(s, saltar) {
    $("hud-player").textContent = s.apelido;
    const score = $("hud-score");
    if (score.textContent !== placar(s.pontos)) {
      score.textContent = placar(s.pontos);
      if (saltar) { score.classList.remove("salto"); void score.offsetWidth; score.classList.add("salto"); }
    }
    $("hud-stage").textContent = `${Math.min(s.fase + 1, s.total)}/${s.total}`;
    relogio = { base: s.tempo_ms, desde: performance.now(), ativo: s.relogio };
    tique();
  }

  function tique() {
    const ms = relogio.base + (relogio.ativo ? performance.now() - relogio.desde : 0);
    $("hud-time").textContent = relogioTexto(ms);
  }
  setInterval(tique, 250);

  function aplicar(novo, { saltar = false } = {}) {
    estado = novo;
    if (!novo) { irInicio(); return; }
    const s = novo.sessao;
    if (s.situacao === "concluida") { mostrarFim(novo); return; }
    const d = novo.desafio;
    const novaFase = faseVista !== s.fase;
    if (novaFase) {
      faseVista = s.fase;
      selecionada = null;
      girado = d.lado === "pretas";
      mensagem("");
    }
    mostrarTela("jogo");
    atualizarHud(s, saltar);

    $("fase-num").textContent = `STAGE ${s.fase + 1}/${s.total}`;
    $("estrelas").textContent = "★".repeat(d.dificuldade) + "☆".repeat(3 - d.dificuldade)
      + (d.multiplicador > 1 ? ` ×${String(d.multiplicador).replace(".", ",")}` : "");
    $("personalidade").textContent = d.personalidade;
    $("titulo-desafio").textContent = d.titulo;
    $("contexto").textContent = d.contexto;
    $("enunciado").textContent = d.enunciado;
    const vez = $("vez");
    vez.textContent = d.lado === "brancas" ? "BRANCAS JOGAM" : "PRETAS JOGAM";
    vez.className = `vez ${d.lado}`;
    const resolvido = s.situacao === "resolvido";
    $("progresso-lances").textContent = resolvido ? "✓ RESOLVIDO"
      : d.exigidos > 1 ? `LANCE ${Math.min(d.achados + 1, d.exigidos)} DE ${d.exigidos}` : "UM LANCE";

    const ultima = s.fase + 1 >= s.total;
    const next = $("next");
    next.hidden = !(resolvido || d.pode_pular);
    next.textContent = resolvido ? (ultima ? "FINISH ▸" : "NEXT ▸") : "SKIP ▸";
    next.classList.toggle("primario", resolvido);
    if (!resolvido && d.pode_pular && !$("mensagem").textContent.trim())
      mensagem("Travou? Você já pode pular a fase (SKIP).");

    sequencia($("sequencia"), s.historico);
    mostrarRevelado(d);
    redesenhar();
    if (novaFase) faixaFase(`STAGE ${s.fase + 1}`);
  }

  function mostrarRevelado(d) {
    const r = d.revelado;
    $("revelado").hidden = !r;
    document.querySelector(".moldura").classList.toggle("acerto", !!r);
    if (!r) return;
    $("pontos-fase").textContent = `+${d.pontos_fase.toLocaleString("pt-BR")} PONTOS`
      + (d.bonus ? ` (bônus de velocidade: ${d.bonus})` : "") + (d.erros ? ` · ${d.erros} erro(s)` : "");
    $("explicacao").textContent = r.explicacao;
    $("variantes-titulo").textContent = r.mate ? "ÁRVORE DE VARIANTES" : "LANCES";
    $("variantes").replaceChildren(...r.variantes.map((v) => el("li", "", v)));
    $("demo").textContent = r.mate ? "▶ VER O MATE" : "▶ VER A SEQUÊNCIA";
    $("ressalva").textContent = r.ressalva;
    $("fonte").textContent = r.fonte ? `Fonte: ${r.fonte}` : "";
  }

  function faixaFase(texto) {
    const f = $("faixa-fase");
    f.querySelector("p").textContent = texto;
    f.hidden = true;
    void f.offsetWidth;
    f.hidden = false;
    tocar("fase");
    clearTimeout(faixaFase.t);
    faixaFase.t = setTimeout(() => { f.hidden = true; }, 1500);
  }

  const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

  async function jogar(de, para) {
    const d = estado.desafio;
    const uci = d.legais.find((u) => u === de + para) || d.legais.find((u) => u === de + para + "q")
      || d.legais.find((u) => u.startsWith(de + para));
    ocupado = true;
    selecionada = null;
    // mostra a peça no destino enquanto o servidor confere
    const pos = lerFen(d.fen);
    pos[para] = pos[de];
    delete pos[de];
    desenharTabuleiro(d.fen, { posicao: pos, ultimo: uci, bloqueado: true });
    tocar("clique");
    try {
      const r = await api("lance", { fase: estado.sessao.fase, passo: d.lances.length, uci });
      if (r.resultado === "errado") {
        tocar("erro");
        carimbo(`MISS! −${r.desconto}`, "nao");
        mensagem("TRY AGAIN! Esse não é o lance.", "nao");
        $("tabuleiro").classList.remove("tremer");
        void $("tabuleiro").offsetWidth;
        $("tabuleiro").classList.add("tremer");
        await esperar(450);
        aplicar(r.estado);
      } else if (r.resultado === "correto") {
        tocar("ok");
        mensagem(`GOOD MOVE! ${r.lance.san}`, "ok");
        await esperar(650);
        tocar("resposta");
        mensagem(`Resposta: ${r.resposta.san}. Sua vez!`, "ok");
        aplicar(r.estado);
      } else {
        tocar("acerto");
        carimbo("CORRECT!", "ok");
        mensagem(`${r.lance.san} · +${r.pontos_fase.toLocaleString("pt-BR")}`, "ok");
        aplicar(r.estado, { saltar: true });
        setTimeout(() => $("revelado").scrollIntoView({ behavior: "smooth", block: "nearest" }), 900);
      }
    } catch (e) {
      tratarErro(e);
    } finally {
      ocupado = false;
      redesenhar();
    }
  }

  async function tratarErro(e) {
    if (e.status === 410) { irInicio(e.message); return; }
    if (e.dados?.estado) { aplicar(e.dados.estado); return; }
    mensagem(e.message, "nao");
    if (e.status === 409) {
      try { aplicar((await api("estado")).estado); } catch { /* segue com o que há */ }
    }
  }

  $("next").onclick = async () => {
    if (ocupado || !estado) return;
    ocupado = true;
    try {
      aplicar((await api("proximo", { fase: estado.sessao.fase })).estado);
    } catch (e) {
      tratarErro(e);
    } finally {
      ocupado = false;
    }
  };

  $("demo").onclick = async () => {
    const d = estado?.desafio;
    if (!d?.revelado || demoAtiva) return;
    demoAtiva = true;
    $("demo").disabled = true;
    document.querySelector(".area-tabuleiro").scrollIntoView({ behavior: "smooth", block: "nearest" });
    for (const passo of d.revelado.demonstracao) {
      if (!demoAtiva) break;
      desenharTabuleiro(passo.fen, { ultimo: passo.uci, bloqueado: true });
      mensagem(passo.san || "Posição inicial", "ok");
      if (passo.san) tocar("resposta");
      await esperar(passo.san ? 1100 : 900);
    }
    if (d.revelado.mate) carimbo("MATE!", "ok");
    demoAtiva = false;
    $("demo").disabled = false;
  };

  $("girar").onclick = () => { girado = !girado; redesenhar(); };
  const marcarSom = () => { $("som").setAttribute("aria-pressed", String(somLigado)); };
  $("som").onclick = () => {
    somLigado = !somLigado;
    localStorage.setItem("museu-som", somLigado ? "1" : "0");
    marcarSom();
    tocar("clique");
  };
  marcarSom();

  /* --- Diálogo de confirmação --------------------------------------------------------------- */
  function confirmar(texto) {
    const dlg = $("dialogo");
    dlg.querySelector("p").textContent = texto;
    return new Promise((resolver) => {
      dlg.querySelectorAll("button").forEach((b) => { b.onclick = () => dlg.close(b.value); });
      dlg.onclose = () => resolver(dlg.returnValue === "sim");
      dlg.returnValue = "";
      dlg.showModal();
    });
  }

  /* --- Início e encerramento ---------------------------------------------------------------- */
  async function comecar(apelido) {
    const erro = $("erro-inicio");
    erro.hidden = true;
    faseVista = null;
    ultimaFinal = null;
    try {
      const r = await api("iniciar", { apelido });
      tocar("fase");
      aplicar(r.estado);
    } catch (e) {
      if (!$("tela-inicio").hidden) { erro.textContent = e.message; erro.hidden = false; }
      else irInicio(e.message);
    }
  }

  $("form-inicio").addEventListener("submit", (e) => {
    e.preventDefault();
    const apelido = $("apelido").value.trim();
    if (!apelido) { $("apelido").focus(); return; }
    comecar(apelido);
  });

  $("restart").onclick = async () => {
    if (await confirmar("Recomeçar do STAGE 1? A pontuação desta partida será perdida.")) comecar(estado.sessao.apelido);
  };
  $("sair").onclick = async () => {
    if (await confirmar("Sair para a tela inicial? A partida em andamento será abandonada.")) sair();
  };

  async function sair() {
    try { await api("sair", {}); } catch { /* nada a desfazer */ }
    irInicio();
  }

  function irInicio(aviso) {
    estado = null;
    faseVista = null;
    relogio.ativo = false;
    mostrarTela("inicio");
    $("apelido").value = "";
    const erro = $("erro-inicio");
    erro.hidden = !aviso;
    erro.textContent = aviso || "";
    carregarRanking();
  }

  function mostrarFim(e) {
    const f = e.final, s = e.sessao;
    ultimaFinal = f;
    relogio.ativo = false;
    mostrarTela("fim");
    const campeao = f.resolvidos === f.total;
    document.querySelector(".fim").classList.toggle("campeao", campeao);
    $("fim-selo").textContent = campeao ? "GAME OVER · TODAS AS FASES" : "FIM DE JOGO";
    $("fim-titulo").textContent = campeao ? "CHAMPION!" : "GAME OVER";
    $("fim-recorde").hidden = !f.recorde;
    $("fim-nome").textContent = s.apelido;
    $("fim-pontos").textContent = f.pontos.toLocaleString("pt-BR");
    $("fim-tempo").textContent = relogioTexto(f.tempo_ms);
    $("fim-resolvidos").textContent = `${f.resolvidos}/${f.total}`;
    $("fim-erros").textContent = String(f.erros);
    $("fim-posicao").textContent = `${f.posicao}º`;
    sequencia($("fim-sequencia"), s.historico);
    $("fim-ranking").hidden = true;
    tocar("fim");
    if (f.top) festa(f.recorde ? 90 : 50);
    carregarRanking();
  }

  function festa(n) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const area = $("festa");
    const cores = ["#FC803F", "#ECE3DB", "#ffd36a", "#5fe08a", "#ff5d4f"];
    area.replaceChildren(...Array.from({ length: n }, (_, k) => {
      const i = el("i");
      i.style.left = `${Math.random() * 100}vw`;
      i.style.background = cores[k % cores.length];
      i.style.setProperty("--dx", `${(Math.random() - .5) * 30}vw`);
      i.style.animationDuration = `${2.2 + Math.random() * 2}s`;
      i.style.animationDelay = `${Math.random() * .8}s`;
      return i;
    }));
    setTimeout(() => area.replaceChildren(), 5500);
  }

  $("de-novo").onclick = () => comecar($("fim-nome").textContent);
  $("ver-ranking").onclick = () => {
    $("fim-ranking").hidden = false;
    $("fim-ranking").scrollIntoView({ behavior: "smooth" });
  };
  $("voltar").onclick = sair;

  /* --- Quiosque: volta sozinho à tela inicial ---------------------------------------------- */
  for (const ev of ["pointerdown", "keydown", "scroll"]) addEventListener(ev, () => { atividade = Date.now(); }, { passive: true });
  setInterval(() => {
    const parado = Date.now() - atividade;
    if ((!$("tela-jogo").hidden && parado > OCIOSO_JOGO) || (!$("tela-fim").hidden && parado > OCIOSO_FIM)) {
      atividade = Date.now();
      sair();
    }
  }, 5000);

  /* --- Abertura: retoma a partida deste aparelho, se houver ------------------------------ */
  (async () => {
    try {
      const { estado: e } = await api("estado");
      if (e && e.sessao.situacao !== "concluida") aplicar(e);
      else irInicio();
    } catch {
      irInicio();
    }
  })();
})();
