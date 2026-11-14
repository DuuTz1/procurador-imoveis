// Acompanhamento da busca manual ("Salvar e buscar agora"), usado pelas duas páginas de
// configuração. acompanharBusca("aluguel" | "venda") consulta /api/status-busca e desenha
// em #andamento: se está rodando, o que cada site trouxe e os anúncios que entraram.
(function () {
  var timer = null;
  function esc(t) { return String(t == null ? "" : t).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function tempo(s) { return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s"; }
  var TITULO = {
    aguardando: "⏳ Na fila: outra busca (a agendada) está usando os arquivos. Começa sozinha quando ela terminar.",
    rodando: "🔄 Busca rodando",
    terminou: "✅ Busca terminada",
    erro: "⚠ A busca parou com erro"
  };
  function desenhar(d, modo) {
    var el = document.getElementById("andamento");
    if (!el || d.estado === "nenhuma") { if (el) el.hidden = true; return; }
    el.hidden = false;
    var visiveis = d.novos.filter(function (n) { return !n.excluido; });
    var ocultos = d.novos.length - visiveis.length;
    var h = '<p class="and-titulo">' + TITULO[d.estado] + ' <span class="and-tempo">(iniciada ' + esc(d.inicio)
      + (d.estado === "terminou" || d.estado === "erro" ? "" : ", há " + tempo(d.segundos)) + ")</span></p>";
    if (d.sites.length) {
      h += '<table class="and-sites"><tr><th>Site</th><th>Achou</th><th>Novos</th><th>Saíram</th><th>Situação</th></tr>'
        + d.sites.map(function (s) {
          return "<tr><td>" + esc(s.site) + "</td><td>" + esc(s.encontrados == null ? "–" : s.encontrados) + "</td><td>"
            + esc(s.novos == null ? "–" : s.novos) + "</td><td>" + esc(s.removidos_agora == null ? "–" : s.removidos_agora)
            + "</td><td>" + esc(s.estado === "concluida" ? "completa" : s.estado) + "</td></tr>";
        }).join("") + "</table>";
    }
    if (d.estado === "rodando" || d.estado === "erro") {
      h += '<pre class="and-log">' + esc(d.log.join("\n")) + "</pre>";
    }
    if (d.estado !== "aguardando") {
      h += '<p class="and-sub">' + visiveis.length + " anúncio(s) novo(s) nesta busca"
        + (ocultos ? " (+ " + ocultos + " que entraram mas foram ocultados pelos seus filtros)" : "") + "</p>";
      h += '<ul class="and-novos">' + visiveis.map(function (n) {
        return '<li><a href="' + esc(n.link) + '" target="_blank" rel="noopener">' + esc(n.preco) + " · " + esc(n.cidade || "?")
          + " · " + esc(n.quartos || "?") + " qts — " + esc((n.titulo || "").slice(0, 70)) + "</a> <span>" + esc(n.site) + "</span></li>";
      }).join("") + "</ul>";
    }
    if (d.estado === "terminou") {
      h += '<p><a href="' + (modo === "venda" ? "/anuncios_venda.html" : "/anuncios.html") + '">Ver na página de anúncios →</a></p>';
    }
    el.innerHTML = h;
  }
  window.acompanharBusca = function (modo) {
    clearTimeout(timer);
    fetch("/api/status-busca?modo=" + modo).then(function (r) { return r.json(); }).then(function (d) {
      desenhar(d, modo);
      var botao = document.getElementById("buscar-agora");
      var ativa = d.estado === "rodando" || d.estado === "aguardando";
      if (botao) botao.disabled = ativa;
      if (ativa) timer = setTimeout(function () { window.acompanharBusca(modo); }, 3000);
    }).catch(function () { timer = setTimeout(function () { window.acompanharBusca(modo); }, 8000); });
  };
})();
