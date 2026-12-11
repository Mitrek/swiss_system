"use strict";
(() => {
  const csrf = document.querySelector("meta[name=csrf]").content;
  const espera = document.getElementById("espera");
  const dialogo = document.getElementById("dialogo");
  let ocupado = false;

  function mostrarEspera(texto) {
    espera.querySelector("p").textContent = texto;
    espera.hidden = false;
  }

  /* Pergunta com botões; resolve com o valor escolhido ou null. */
  function perguntar(texto, opcoes) {
    return new Promise((resolver) => {
      dialogo.querySelector("p").textContent = texto;
      const area = dialogo.querySelector(".botoes");
      area.replaceChildren();
      let escolha = null;
      for (const [valor, rotulo, classe] of opcoes) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "botao " + (classe || "");
        b.textContent = rotulo;
        b.onclick = () => { escolha = valor; dialogo.close(); };
        area.append(b);
      }
      dialogo.onclose = () => resolver(escolha);
      dialogo.showModal();
    });
  }

  const avisar = (texto) => perguntar(texto, [[null, "Entendi", "primario"]]);

  /* Recarrega só o conteúdo, sem perder a posição da tela. */
  async function atualizar() {
    const resp = await fetch(location.href, { headers: { Accept: "text/html" } });
    if (resp.redirected && !resp.url.startsWith(location.href.split("#")[0])) { location.reload(); return; }
    const doc = new DOMParser().parseFromString(await resp.text(), "text/html");
    const novo = doc.getElementById("conteudo");
    if (!novo) { location.reload(); return; }
    const abertos = [...document.querySelectorAll("main > details.cartao")].map((d) => d.open);
    document.getElementById("conteudo").replaceWith(novo);
    [...novo.querySelectorAll(":scope > details.cartao")].forEach((d, i) => { if (i in abertos) d.open = abertos[i]; });
    document.body.dataset.versao = doc.body.dataset.versao;
    const marca = doc.querySelector(".marca");
    if (marca) document.querySelector(".marca").replaceWith(marca);
    const faixa = doc.querySelector(".faixa-demo");
    if (faixa) document.querySelector(".faixa-demo").replaceWith(faixa);
  }

  /* --- Lançamento de resultados ------------------------------------------------ */
  async function enviarResultado(mesa, resultado, decisao) {
    const base = document.body.dataset.urlVersao.replace(/versao$/, "");
    const resp = await fetch(`${base}partida/${mesa.dataset.partida}/resultado`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF": csrf },
      body: JSON.stringify({ resultado, revisao: Number(mesa.dataset.revisao), decisao: decisao || null }),
    });
    return { ok: resp.ok, dados: await resp.json().catch(() => ({ erro: "Resposta inesperada do servidor." })) };
  }

  async function lancar(botao) {
    const mesa = botao.closest(".mesa");
    const novo = botao.dataset.res || null;
    const atual = mesa.dataset.resultado || null;
    if (ocupado || novo === atual) return;
    if (atual !== null) {
      const ok = await perguntar(`${mesa.dataset.nomes}\n\nAlterar o resultado já lançado?`,
        [[true, "Sim, alterar", "primario"], [null, "Não"]]);
      if (!ok) return;
    }
    ocupado = true;
    mesa.classList.add("enviando");
    try {
      let r = await enviarResultado(mesa, novo);
      if (!r.ok && r.dados.codigo === "decisao") {
        const n = r.dados.rodada_publicada;
        const opcoes = [["manter", `Manter os confrontos da rodada ${n}`, "primario"]];
        if (r.dados.pode_cancelar) opcoes.push(["cancelar", `Cancelar a rodada ${n} e refazer`, "perigo"]);
        opcoes.push([null, "Não corrigir"]);
        const decisao = await perguntar(`A rodada ${n} já foi publicada com base no resultado anterior.\n\n` +
          "A pontuação e a classificação serão recalculadas. O que fazer com os confrontos?", opcoes);
        if (!decisao) return;
        r = await enviarResultado(mesa, novo, decisao);
      }
      if (!r.ok) await avisar(r.dados.erro || "Não foi possível salvar.");
      await atualizar();
    } catch {
      await avisar("Sem conexão com o servidor. O resultado NÃO foi salvo.");
    } finally {
      ocupado = false;
      mesa.classList.remove("enviando");
    }
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-res]");
    if (b) { lancar(b); return; }
    const inv = e.target.closest(".inverter");
    if (inv) { inverter(inv); return; }
    const link = e.target.closest("a[data-espera]");
    if (link) mostrarEspera(link.dataset.espera);
    // fecha os menus abertos ao clicar fora
    document.querySelectorAll("details.mais[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
  });

  /* --- Formulários: confirmação e bloqueio de clique duplo ------------------------ */
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (form.dataset.enviado) { e.preventDefault(); return; }
    if (form.dataset.confirmar && !form.dataset.confirmado) {
      e.preventDefault();
      if (await perguntar(form.dataset.confirmar, [[true, "Confirmar", "primario"], [null, "Voltar"]])) {
        form.dataset.confirmado = "1";
        form.requestSubmit();
      }
      return;
    }
    form.dataset.enviado = "1";
    if (form.dataset.espera) mostrarEspera(form.dataset.espera);
  });

  // ao voltar pelo navegador, desfaz os bloqueios
  window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

  /* --- Ajuste manual --------------------------------------------------------------- */
  const ajuste = document.querySelector("form.ajuste");
  const selects = ajuste ? [...ajuste.querySelectorAll("select")] : [];

  function marcarRepetidos() {
    const ja = new Set(JSON.parse(ajuste.dataset.ja).map((p) => p.join("-")));
    ajuste.querySelectorAll(".confronto").forEach((f) => {
      const [a, b] = [...f.querySelectorAll("select")].map((s) => Number(s.value)).sort((x, y) => x - y);
      const ruim = ja.has(`${a}-${b}`);
      f.classList.toggle("ruim", ruim);
      f.querySelector(".repetido").hidden = !ruim;
    });
  }

  function inverter(botao) {
    const [a, b] = botao.closest(".confronto").querySelectorAll("select");
    [a.value, b.value] = [b.value, a.value];
    a.dataset.anterior = a.value;
    b.dataset.anterior = b.value;
  }

  if (ajuste) {
    ajuste.addEventListener("change", (e) => {
      const s = e.target;
      if (s.tagName !== "SELECT") return;
      const outro = selects.find((x) => x !== s && x.value === s.value);
      if (outro) { outro.value = s.dataset.anterior; outro.dataset.anterior = outro.value; }
      s.dataset.anterior = s.value;
      marcarRepetidos();
    });
    marcarRepetidos();
  }

  /* --- Outro aparelho alterou algo: atualiza esta tela ------------------------------- */
  const urlVersao = document.body.dataset.urlVersao;
  if (urlVersao && !ajuste) {
    setInterval(async () => {
      const ativo = document.activeElement;
      const editando = ativo && ["INPUT", "SELECT"].includes(ativo.tagName) && ativo.value !== ativo.defaultValue;
      if (ocupado || dialogo.open || !espera.hidden || editando || document.hidden
          || document.querySelector("details.mais[open]")) return;
      try {
        const r = await fetch(urlVersao, { headers: { Accept: "application/json" } });
        if (r.ok && String((await r.json()).versao) !== document.body.dataset.versao && !ocupado) await atualizar();
      } catch { /* sem conexão: tenta de novo no próximo ciclo */ }
    }, 4000);
  }
})();
