"""Gera uma página HTML local com os anúncios salvos, cada um linkando pro site de origem."""
import csv
import hashlib
import html
import json
import os
from datetime import datetime

from procurador.nucleo import cidades
from procurador.nucleo.condominio import ROTULO_ESTADO, custo_total_confirmado, status_condominio
from procurador.nucleo import caminhos, estado_fontes

CAMINHO_CSV = caminhos.arquivo("anuncios.csv")
CAMINHO_HTML = caminhos.arquivo("anuncios.html")

# Com milhares de anúncios (venda passou de 11 mil), montar todos os cards no HTML
# levava a página a ~25 MB e 13-23 s pra abrir. Agora os dados vão como JSON e o
# navegador monta só os cards que aparecem (lotes de 48, mais ao rolar); filtros e
# ordenação trabalham sobre os dados, não sobre milhares de elementos na tela.
SCRIPT = r"""
(function () {
  var cfg = JSON.parse(document.getElementById('config').textContent);
  var dados = JSON.parse(document.getElementById('dados').textContent);
  var POR_LOTE = 48;
  var $ = function (id) { return document.getElementById(id); };
  var grid = $('grid'), elMais = $('mais'), elVazio = $('vazio'), elContador = $('f-contador');
  var elBusca = $('f-busca'), elCidade = $('f-cidade'), elPreco = $('f-preco'), elArea = $('f-area'),
      elQuartos = $('f-quartos'), elSite = $('f-site'), elTipo = $('f-tipo'), elCusto = $('f-custo'), elOrdem = $('f-ordem'),
      elSoFavoritos = $('f-so-favoritos'), elMarcados = $('f-marcados'), elSoFinanciamento = $('f-financiamento'),
      elMostrarDescartados = $('f-mostrar-descartados'), elEsconderVistos = $('f-esconder-vistos'),
      elSoNovos = $('f-so-novos'), elBaixou = $('f-baixou');
  var porId = {};
  dados.forEach(function (d) {
    d.busca = (d.t + ' ' + d.l + (d.o ? ' ' + d.o.map(function (o) { return o.t; }).join(' ') : '')).toLowerCase();
    porId[d.i] = d;
  });
  // Excluídos pelo sistema (preço, cidade, pet, parte do imóvel, removido...): ficam numa
  // lista à parte e só aparecem quando o filtro "Excluídos pelo sistema" é escolhido
  var elExcluidos = $('f-excluidos');
  var excluidos = JSON.parse(($('excluidos') || { textContent: '[]' }).textContent);
  excluidos.forEach(function (d) { d.busca = (d.t + ' ' + d.l).toLowerCase(); d.novo = false; porId[d.i] = d; });
  function fonte() {
    var v = elExcluidos ? elExcluidos.value : '';
    if (!v) return dados;
    return excluidos.filter(function (d) { return v === '*' || d.x === v; });
  }

  function ler(chave) { try { return localStorage.getItem(chave); } catch (e) { return null; } }
  function gravar(chave, valor) { try { localStorage.setItem(chave, valor); } catch (e) {} }

  // --- Novo desde a última visita (por navegador)
  // "Visita" = um período de uso. A base ("novos desde") só avança quando você volta depois de
  // HORAS_NOVA_VISITA sem usar a página; antes ela avançava a cada carregamento, então abrir a
  // página de novo minutos depois (ou outra aba recarregar sozinha) zerava os novos.
  var CHAVE_ULTIMA_VISITA = 'procurador_imoveis_ultima_visita';  // última vez que você USOU a página
  var CHAVE_NOVOS_DESDE = 'procurador_imoveis_novos_desde';      // base da comparação
  var CHAVE_RECARGA_AUTO = 'procurador_imoveis_recarga_auto';
  var HORAS_NOVA_VISITA = 2, HORAS_PRIMEIRA_VISITA = 24;
  var pad = function (n) { return String(n).padStart(2, '0'); };
  function carimbo(t) {
    var x = new Date(t);
    return x.getFullYear() + '-' + pad(x.getMonth() + 1) + '-' + pad(x.getDate()) + ' ' + pad(x.getHours()) + ':' + pad(x.getMinutes());
  }
  function instante(c) { var t = c ? new Date(c.replace(' ', 'T')).getTime() : NaN; return isNaN(t) ? null : t; }
  var agoraMs = Date.now();
  var usoAnterior = instante(ler(CHAVE_ULTIMA_VISITA));
  var ultimaVisita = ler(CHAVE_NOVOS_DESDE);
  if (instante(ultimaVisita) == null) {
    // 1ª visita (ou navegador que ainda não tinha a base): novo = entrou nas últimas 24 h
    ultimaVisita = carimbo(agoraMs - HORAS_PRIMEIRA_VISITA * 3600000);
    gravar(CHAVE_NOVOS_DESDE, ultimaVisita);
  } else if (usoAnterior != null && agoraMs - usoAnterior > HORAS_NOVA_VISITA * 3600000 && ler(CHAVE_ULTIMA_VISITA) > ultimaVisita) {
    ultimaVisita = ler(CHAVE_ULTIMA_VISITA);  // voltou depois de um tempo: nova visita
    gravar(CHAVE_NOVOS_DESDE, ultimaVisita);
  }
  var totalNovos = 0;
  dados.forEach(function (d) { d.novo = d.e > ultimaVisita; if (d.novo) totalNovos++; });
  var desdeTexto = ultimaVisita.slice(8, 10) + '/' + ultimaVisita.slice(5, 7) + ' ' + ultimaVisita.slice(11);
  if (totalNovos > 0) {
    $('resumo-novos').textContent = totalNovos + ' anúncio(s) novo(s) desde sua última visita (' + desdeTexto + ')';
    $('resumo-novos').hidden = false;
  }
  if ($('f-so-novos-rotulo')) $('f-so-novos-rotulo').textContent = 'Só novos desde a última visita (' + totalNovos + ' desde ' + desdeTexto + ')';
  // só conta como uso quando tem alguém olhando: a recarga automática e a aba em 2º plano não contam
  var ultimoUso = 0;
  function registrarUso() {
    if (document.hidden || Date.now() - ultimoUso < 30000) return;
    ultimoUso = Date.now();
    gravar(CHAVE_ULTIMA_VISITA, carimbo(ultimoUso));
  }
  var recargaAuto = false;
  try { recargaAuto = sessionStorage.getItem(CHAVE_RECARGA_AUTO) === '1'; sessionStorage.removeItem(CHAVE_RECARGA_AUTO); } catch (e) {}
  if (!recargaAuto) registrarUso();
  document.addEventListener('visibilitychange', registrarUso);
  ['pointerdown', 'keydown', 'scroll'].forEach(function (ev) { addEventListener(ev, registrarUso, { passive: true }); });

  // --- Favoritar / descartar / visto (localStorage, por aparelho)
  var CHAVE_ESTADO = 'procurador_imoveis_estado';
  var estado = {};
  try { estado = JSON.parse(ler(CHAVE_ESTADO)) || {}; } catch (e) { estado = {}; }
  // Card que junta o mesmo imóvel de vários portais: a marcação vale pro grupo todo (se o
  // anúncio "dono" do card sair do ar e outro assumir, o que você ocultou continua oculto).
  function idsDoCard(id) {
    var d = porId[id];
    return d && d.o ? [id].concat(d.o.map(function (o) { return o.i; })) : [id];
  }
  function st(id) {
    var ids = idsDoCard(id);
    if (ids.length === 1) return estado[id] || {};
    var s = {};
    ids.forEach(function (x) { var e = estado[x] || {}; for (var k in e) if (e[k]) s[k] = e[k]; });
    return s;
  }
  function marcar(id, campo, valor) {
    estado[id] = estado[id] || {};
    estado[id][campo] = valor;
    if (!valor) idsDoCard(id).forEach(function (x) { if (estado[x]) estado[x][campo] = false; });
    gravar(CHAVE_ESTADO, JSON.stringify(estado));
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // Condomínio não confirmado: o preço conhecido (só o aluguel) vai pro corpo do card, com o
  // selo ao lado e o aviso embaixo — em cima da foto o selo ficava por cima do preço e o
  // escondia. Sem preço extraído, diz isso em vez de inventar um valor.
  function precoPendente(d) {
    return '<div class="preco-linha" title="' + esc(d.ob) + '">'
      + '<span class="preco pendente">' + (d.p ? esc(d.p) : 'preço não informado') + ' *</span>'
      + (d.p ? '<span class="preco-sufixo">/mês · só aluguel</span>' : '')
      + '<span class="selo-pendente" title="' + esc(d.ob) + '">custo total pendente</span></div>'
      + '<p class="aviso-pendente">* Condomínio não confirmado. O custo mensal total pode ser maior.</p>';
  }

  function htmlCard(d) {
    var s = st(d.i);
    var fotos = d.f.length ? d.f : ['https://static.olx.com.br/img/no-logo.png'];
    var nav = fotos.length > 1
      ? '<button class="nav prev" type="button" aria-label="Foto anterior">‹</button>'
        + '<button class="nav next" type="button" aria-label="Próxima foto">›</button>'
        + '<span class="contagem">1/' + fotos.length + '</span>'
      : '';
    return '<div class="card" data-id="' + esc(d.i) + '" data-favorito="' + (s.favorito ? 1 : 0)
      + '" data-descartado="' + (s.descartado ? 1 : 0) + '" data-visto="' + (s.visto ? 1 : 0)
      + '" data-novo="' + (d.novo ? 1 : 0) + '">'
      + '<div class="card-img"><div class="fotos"><img src="' + esc(fotos[0]) + '" alt="' + esc(d.t) + '" loading="lazy"></div>'
      + nav
      + (d.cs ? '' : '<span class="preco"' + (d.ob ? ' title="' + esc(d.ob) + '"' : '') + '>' + esc(d.p) + (d.ob ? ' ⓘ' : '') + '</span>')
      + '<span class="selo-site">' + esc(d.s) + (d.o ? ' +' + d.o.length : '') + '</span>'
      + '<span class="selo-novo">novo</span>'
      + (d.d ? '<span class="selo-duplicata" title="Outro anúncio com mesma cidade, preço e quartos — pode ser o mesmo imóvel em outro site">⚠ possível duplicata</span>' : '')
      + '<span class="selo-visto">visto</span>'
      + '<div class="acoes">'
      + '<button class="acao favoritar' + (s.favorito ? ' ativo' : '') + '" type="button" title="Favoritar">' + (s.favorito ? '★' : '☆') + '</button>'
      + '<button class="acao visto' + (s.visto ? ' ativo' : '') + '" type="button" title="Marcar como visto">👁</button>'
      + '<button class="acao descartar' + (s.descartado ? ' ativo' : '') + '" type="button" title="Descartar">✕</button>'
      + '</div></div>'
      + '<a class="card-body" href="' + esc(d.k) + '" target="_blank" rel="noopener">'
      + (d.x ? '<p class="selo-excluido">excluído: ' + esc(d.x) + '</p>' : '')
      + '<h2>' + esc(d.t) + '</h2><p class="local">' + esc(d.l) + '</p>'
      + (d.cs ? precoPendente(d) : '')
      + (d.pa ? '<p class="mudou-preco ' + (d.pa > d.pn ? 'baixou">↓ baixou ' : 'subiu">↑ subiu ') + reais(Math.abs(d.pa - d.pn))
          + ' <span>(era ' + reais(d.pa) + ')</span></p>' : '')
      + '<p class="detalhes">' + esc(d.q || '?') + ' qts · ' + esc(d.b || '?') + ' banh · ' + esc(d.a) + '</p>'
      + '</a>'
      + (d.o ? '<p class="outros-portais">Mesmo imóvel em: ' + d.o.map(function (o) {
          return '<a href="' + esc(o.k) + '" target="_blank" rel="noopener">' + esc(o.s) + '</a>'; }).join(' · ') + '</p>' : '')
      + (d.pv || d.dl ? '<p class="avisos-card">'
          + (d.dl ? '<span title="A página do anúncio ainda não foi lida: os filtros de pet e de imóvel inteiro não foram aplicados, e o condomínio pode faltar">descrição ainda não lida</span>' : '')
          + (d.pv ? '<span title="O sistema não conseguiu confirmar no portal se este anúncio continua no ar">página não conferida há ' + d.pv + ' dias</span>' : '')
          + '</p>' : '')
      + '</div>';
  }
  function reais(n) { return 'R$ ' + String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }

  function passa(d) {
    var s = st(d.i);
    var busca = elBusca.value.trim().toLowerCase();
    if (busca && d.busca.indexOf(busca) === -1) return false;
    if (elCidade.value && d.c !== elCidade.value) return false;
    if (elPreco.value && (!d.pn || d.pn > Number(elPreco.value))) return false;
    if (elArea.value && (!d.an || d.an < Number(elArea.value))) return false;
    if (Number(elQuartos.value) > 0 && d.qn < Number(elQuartos.value)) return false;
    if (elSite.value && d.s !== elSite.value
        && !(d.o && d.o.some(function (o) { return o.s === elSite.value; }))) return false;
    if (elBaixou && elBaixou.checked && !(d.pa && d.pa > d.pn)) return false;
    if (elTipo && elTipo.value && d.ti !== elTipo.value) return false;
    if (elCusto && elCusto.value === 'confirmado' && d.cs) return false;
    if (elCusto && elCusto.value === 'pendente' && !d.cs) return false;
    if (elSoFavoritos.checked && !s.favorito) return false;
    if (elSoFinanciamento && elSoFinanciamento.checked && d.fi !== '1') return false;
    // "Meus marcados": ver só o que foi ocultado (✕) ou visto (👁), pra revisar/desfazer
    if (elMarcados.value === 'ocultados') { if (!s.descartado) return false; }
    else if (elMarcados.value === 'vistos') { if (!s.visto) return false; }
    else {
      if (!elMostrarDescartados.checked && s.descartado) return false;
      if (elEsconderVistos.checked && s.visto) return false;
    }
    if (elSoNovos.checked && !d.novo) return false;
    return true;
  }

  function ordenar(lista) {
    var ordem = elOrdem.value;
    return lista.sort(function (a, b) {
      if (ordem === 'preco-asc') return (a.pn || 0) - (b.pn || 0);
      if (ordem === 'preco-desc') return (b.pn || 0) - (a.pn || 0);
      return a.e < b.e ? 1 : a.e > b.e ? -1 : 0;
    });
  }

  var filtrados = [], mostrados = 0;
  function mostrarMais() {
    var fatia = filtrados.slice(mostrados, mostrados + POR_LOTE);
    grid.insertAdjacentHTML('beforeend', fatia.map(htmlCard).join(''));
    mostrados += fatia.length;
    elMais.hidden = mostrados >= filtrados.length;
    elMais.textContent = 'Mostrar mais (' + (filtrados.length - mostrados) + ' restantes)';
  }
  // --- Filtros na URL (#area=200&quartos=3): sobrevivem à recarga automática, a voltar pra
  // aba depois de abrir um anúncio e ao navegador descartar a aba em segundo plano (celular)
  var CAMPOS_URL = { q: elBusca, cidade: elCidade, preco: elPreco, area: elArea, quartos: elQuartos, site: elSite,
    tipo: elTipo, custo: elCusto, ordem: elOrdem, favoritos: elSoFavoritos, marcados: elMarcados, excluidos: elExcluidos, financiamento: elSoFinanciamento,
    descartados: elMostrarDescartados, sem_vistos: elEsconderVistos, novos: elSoNovos, baixou: elBaixou };
  var padroes = {};
  Object.keys(CAMPOS_URL).forEach(function (k) {
    var el = CAMPOS_URL[k];
    if (!el) return;
    if (el.type === 'checkbox') padroes[k] = el.defaultChecked;
    else if (el.tagName === 'SELECT') padroes[k] = (Array.prototype.find.call(el.options, function (o) { return o.defaultSelected; }) || el.options[0]).value;
    else padroes[k] = el.defaultValue;
  });
  function lerFiltrosDaUrl() {
    var p = new URLSearchParams(location.hash.slice(1));
    Object.keys(padroes).forEach(function (k) {
      var el = CAMPOS_URL[k];
      if (el.type === 'checkbox') { el.checked = p.has(k) ? p.get(k) === '1' : padroes[k]; return; }
      el.value = p.has(k) ? p.get(k) : padroes[k];
      if (el.tagName === 'SELECT' && el.selectedIndex < 0) el.value = padroes[k];  // opção que sumiu
    });
  }
  function gravarFiltrosNaUrl() {
    var p = new URLSearchParams();
    Object.keys(padroes).forEach(function (k) {
      var el = CAMPOS_URL[k];
      if (el.type === 'checkbox') { if (el.checked !== padroes[k]) p.set(k, el.checked ? '1' : '0'); }
      else if (el.value !== padroes[k]) p.set(k, el.value);
    });
    var hash = p.toString();
    try { history.replaceState(null, '', hash ? '#' + hash : location.pathname + location.search); } catch (e) {}
  }

  // "Ainda não abri": os mais recentes primeiro, sem os que já abri (👁) nem os que ocultei (✕)
  var elNaoAbertos = $('f-nao-abertos');
  function soNaoAbertos() {
    return elEsconderVistos.checked && !elMostrarDescartados.checked && !elMarcados.value
      && elOrdem.value === 'recentes' && !(elExcluidos && elExcluidos.value);
  }
  elNaoAbertos.addEventListener('click', function () {
    var ligar = !soNaoAbertos();
    elEsconderVistos.checked = ligar;
    if (ligar) {
      elMostrarDescartados.checked = false; elMarcados.value = ''; elOrdem.value = 'recentes';
      if (elExcluidos) elExcluidos.value = '';
    }
    aplicar();
    window.scrollTo(0, 0);
  });
  function atualizarContagemMarcados() {
    var oc = 0, vi = 0;
    dados.forEach(function (d) { var x = st(d.i); if (x.descartado) oc++; if (x.visto) vi++; });
    elMarcados.options[1].textContent = 'Só ocultados (' + oc + ')';
    elMarcados.options[2].textContent = 'Só vistos (' + vi + ')';
    var na = 0;
    dados.forEach(function (d) { var x = st(d.i); if (!x.descartado && !x.visto) na++; });
    elNaoAbertos.textContent = 'Ainda não abri (' + na + ')';
    elNaoAbertos.classList.toggle('ligado', soNaoAbertos());
  }
  function aplicar() {
    atualizarContagemMarcados();
    gravarFiltrosNaUrl();
    var base = fonte(), vendoExcluidos = base !== dados;
    filtrados = ordenar(base.filter(passa));
    grid.innerHTML = '';
    mostrados = 0;
    mostrarMais();
    var pendentes = filtrados.filter(function (d) { return d.cs; }).length;
    elContador.textContent = filtrados.length + ' de ' + base.length + (vendoExcluidos ? ' anúncios excluídos pelo sistema' : ' anúncios')
      + (elCusto && !vendoExcluidos ? ' · ' + (filtrados.length - pendentes) + ' com custo total confirmado, ' + pendentes + ' com custo pendente' : '');
    elVazio.style.display = filtrados.length ? 'none' : 'block';
    atualizarMapa();
  }

  elMais.addEventListener('click', mostrarMais);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (entradas) {
      if (entradas[0].isIntersecting && !elMais.hidden) mostrarMais();
    }, { rootMargin: '800px' }).observe(elMais);
  }

  // --- cliques nos cards (delegação: os cards são criados e recriados pelo filtro)
  var CAMPO_POR_CLASSE = { favoritar: 'favorito', descartar: 'descartado', visto: 'visto' };
  grid.addEventListener('click', function (e) {
    var card = e.target.closest('.card');
    if (!card) return;
    var d = porId[card.dataset.id];
    var botaoNav = e.target.closest('.nav');
    if (botaoNav) {
      e.preventDefault();
      if (d.f.length < 2) return;
      var atual = Number(card.dataset.foto || 0);
      var proximo = botaoNav.classList.contains('next')
        ? (atual + 1) % d.f.length : (atual - 1 + d.f.length) % d.f.length;
      card.dataset.foto = proximo;
      card.querySelector('.fotos img').src = d.f[proximo];
      card.querySelector('.contagem').textContent = (proximo + 1) + '/' + d.f.length;
      return;
    }
    var acao = e.target.closest('.acao');
    if (acao) {
      e.preventDefault();
      var classe = Object.keys(CAMPO_POR_CLASSE).find(function (c) { return acao.classList.contains(c); });
      var campo = CAMPO_POR_CLASSE[classe];
      marcar(d.i, campo, !st(d.i)[campo]);
    } else if (e.target.closest('.card-body')) {
      marcar(d.i, 'visto', true);  // abriu o anúncio = visto
    } else {
      return;
    }
    // atualiza só esse card (sem redesenhar a lista e perder a rolagem)
    var novo = document.createElement('div');
    novo.innerHTML = htmlCard(d);
    novo = novo.firstChild;
    novo.hidden = !passa(d);
    card.replaceWith(novo);
    atualizarContagemMarcados();
  });

  [elBusca, elCidade, elPreco, elArea, elQuartos, elSite, elTipo, elCusto, elOrdem, elSoFavoritos, elMarcados, elExcluidos, elSoFinanciamento,
   elMostrarDescartados, elEsconderVistos, elSoNovos, elBaixou].forEach(function (el) {
    if (!el) return;
    el.addEventListener(el.tagName === 'INPUT' && el.type !== 'checkbox' ? 'input' : 'change', aplicar);
  });

  $('f-limpar').addEventListener('click', function () {
    elBusca.value = ''; elCidade.value = ''; elPreco.value = ''; elArea.value = '';
    elQuartos.value = '0'; elSite.value = ''; if (elTipo) elTipo.value = ''; if (elCusto) elCusto.value = ''; elOrdem.value = 'recentes';
    elSoFavoritos.checked = false; elMarcados.value = ''; if (elExcluidos) elExcluidos.value = ''; elMostrarDescartados.checked = false; elEsconderVistos.checked = false;
    elSoNovos.checked = false; if (elBaixou) elBaixou.checked = false; if (elSoFinanciamento) elSoFinanciamento.checked = false;
    aplicar();
  });

  // --- Mapa (Leaflet; pontos em canvas pra aguentar milhares de anúncios)
  var elMapa = $('mapa'), mapaLeaflet = null, camada = null;
  function atualizarMapa() {
    if (!mapaLeaflet) return;
    camada.clearLayers();
    filtrados.forEach(function (d) {
      if (d.la == null) return;
      L.circleMarker([d.la, d.lo], d.cs
          ? { radius: 6, weight: 1, color: '#b26a00', fillColor: '#f0a030', fillOpacity: 0.8 }
          : { radius: 6, weight: 1, color: '#1d5fa8', fillColor: '#2d7dd2', fillOpacity: 0.8 })
        .bindPopup('<div class="mapa-popup"><div class="preco">' + esc(d.p) + (d.cs ? ' *' : '') + '</div>'
          + (d.cs ? '<div><em>custo total pendente: ' + esc(d.ob) + '</em></div>' : '') + '<div>' + esc(d.t)
          + '</div><a href="' + esc(d.k) + '" target="_blank" rel="noopener">ver anúncio →</a></div>')
        .addTo(camada);
    });
  }
  $('f-mapa').addEventListener('click', function () {
    var abrir = elMapa.hidden;
    elMapa.hidden = !abrir;
    this.textContent = abrir ? 'Ver em lista' : 'Ver no mapa';
    if (!abrir) return;
    if (!mapaLeaflet) {
      mapaLeaflet = L.map('mapa-leaflet', { preferCanvas: true }).setView([-15.79, -47.93], 10);
      // Esri: grátis e sem chave. OSM direto bloqueou (a página manda no-referrer
      // e a política do OSM exige Referer); CARTO passou a exigir chave.
      L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', {
        attribution: 'Tiles © Esri', maxZoom: 19,
      }).addTo(mapaLeaflet);
      camada = L.layerGroup().addTo(mapaLeaflet);
      atualizarMapa();
    }
    setTimeout(function () { mapaLeaflet.invalidateSize(); }, 50);
  });

  lerFiltrosDaUrl();
  aplicar();

  // --- Volta pro mesmo ponto da lista quando a aba é recarregada com os mesmos filtros
  var CHAVE_POSICAO = 'procurador_imoveis_posicao:' + location.pathname;
  function guardarPosicao() {
    try { sessionStorage.setItem(CHAVE_POSICAO, JSON.stringify({ h: location.hash, n: mostrados, y: window.scrollY })); } catch (e) {}
  }
  addEventListener('pagehide', guardarPosicao);
  document.addEventListener('visibilitychange', function () { if (document.hidden) guardarPosicao(); });
  try {
    var posicao = JSON.parse(sessionStorage.getItem(CHAVE_POSICAO));
    if (posicao && posicao.h === location.hash && posicao.y > 0) {
      if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
      while (mostrados < Math.min(posicao.n, filtrados.length)) mostrarMais();
      window.scrollTo(0, posicao.y);
    }
  } catch (e) {}

  // --- Recarrega sozinha (conta a partir de quando a página foi GERADA)
  var alvoRecarregar = new Date(cfg.gerado_em).getTime() + cfg.horas_refresh * 3600 * 1000;
  var elContagem = $('contagem-refresh');
  var tentandoDeNovo = false;
  setInterval(function () {
    var restante = Math.round((alvoRecarregar - Date.now()) / 1000);
    if (restante <= 0) {
      elContagem.textContent = 'atualizando...';
      if (!tentandoDeNovo) { tentandoDeNovo = true; setTimeout(function () { try { sessionStorage.setItem(CHAVE_RECARGA_AUTO, '1'); } catch (e) {} location.reload(); }, 60000); }
      return;
    }
    var h = Math.floor(restante / 3600);
    var min = String(Math.floor((restante % 3600) / 60)).padStart(2, '0');
    var seg = String(restante % 60).padStart(2, '0');
    elContagem.textContent = h > 0 ? (h + ':' + min + ':' + seg) : (min + ':' + seg);
  }, 1000);
})();
"""


OPCAO = '<option value="{valor}">{rotulo}</option>'

FILTRO_TIPO = """
    <label>Tipo
      <select id="f-tipo"><option value="">Todos</option><option value="casa">Casa</option><option value="lote">Lote/Terreno</option></select>
    </label>
"""

FILTRO_CUSTO = """
    <label>Custo total
      <select id="f-custo"><option value="">Todos</option><option value="confirmado">Confirmado (aluguel + condomínio)</option><option value="pendente">Pendente (condomínio não confirmado)</option></select>
    </label>
"""

FILTRO_FINANCIAMENTO = """
    <label class="check">
      <input type="checkbox" id="f-financiamento"> Aceita financiamento
    </label>
"""

PAGINA = """<!doctype html>
<html lang="pt-br">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{titulo_pagina}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
  :root {{ color-scheme: light dark; }}
  body {{
    margin: 0; padding: 24px; background: #f4f4f2; color: #1a1a1a;
    font-family: -apple-system, system-ui, sans-serif;
  }}
  h1 {{ font-size: 1.4rem; margin: 0 0 4px; }}
  .topo {{ display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }}
  .links-topo {{ display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; }}
  .link-config {{ color: #2d7dd2; text-decoration: none; font-size: .82rem; white-space: nowrap; }}
  .link-config:hover {{ text-decoration: underline; }}
  .resumo {{ color: #666; margin: 0 0 20px; }}
  .resumo.destaque-novos {{ color: #17994e; font-weight: 600; margin-top: -14px; }}
  .aviso-fonte {{ margin: 0 0 14px; padding: 9px 12px; border-radius: 8px; font-size: .82rem; line-height: 1.45;
    background: rgba(240,160,48,.16); color: #7a4a00; border: 1px solid rgba(240,160,48,.45); }}
  .aviso-fonte a {{ color: #2d7dd2; font-weight: 600; white-space: nowrap; }}
  @media (prefers-color-scheme: dark) {{ .aviso-fonte {{ color: #f0c070; }} .aviso-fonte a {{ color: #5b9fe0; }} }}
  .filtros {{
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
    margin: 0 0 20px; padding: 14px; background: #fff; border-radius: 10px;
    box-shadow: 0 1px 3px rgba(0,0,0,.1);
  }}
  .filtros input, .filtros select {{
    padding: 7px 10px; border: 1px solid #ddd; border-radius: 6px;
    background: #fff; color: inherit; font-size: .85rem; width: 100%;
    box-sizing: border-box;
  }}
  .filtros label {{
    font-size: .78rem; color: #666; display: flex; flex-direction: column; gap: 3px;
    flex: 0 0 auto;
  }}
  .filtros label.cresce {{ flex: 1 1 180px; min-width: 140px; }}
  .filtros label.check {{
    flex-direction: row; align-items: center; gap: 6px; font-size: .85rem; color: inherit;
  }}
  .filtros label.check input {{ width: auto; }}
  .filtros button {{
    padding: 7px 12px; border: 1px solid #ddd; border-radius: 6px; background: #f0f0f0;
    cursor: pointer; font-size: .82rem; align-self: flex-end;
  }}
  .filtros button:hover {{ background: #e4e4e4; }}
  .filtros button.ligado, .filtros button.ligado:hover {{ background: #2d7dd2; border-color: #2d7dd2; color: #fff; }}
  .contador {{ font-size: .82rem; color: #666; margin-left: auto; align-self: flex-end; }}
  .grid {{
    display: grid; gap: 16px;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  }}
  .card {{
    background: #fff; border-radius: 10px; overflow: hidden;
    box-shadow: 0 1px 3px rgba(0,0,0,.12);
  }}
  .card[hidden] {{ display: none; }}
  .mais {{
    display: block; margin: 20px auto; padding: 10px 22px; border: 1px solid #ccc;
    border-radius: 8px; background: #fff; cursor: pointer; font-size: .9rem; color: inherit;
  }}
  .mais[hidden] {{ display: none; }}
  .card-img {{ position: relative; aspect-ratio: 4/3; background: #ddd; }}
  .fotos {{ width: 100%; height: 100%; }}
  .fotos img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .fotos img[hidden] {{ display: none; }}
  .preco {{
    position: absolute; bottom: 8px; left: 8px; background: rgba(0,0,0,.75);
    color: #fff; padding: 4px 8px; border-radius: 6px; font-weight: 600; font-size: .95rem;
    pointer-events: none;
  }}
  .selo-site {{
    position: absolute; bottom: 8px; right: 8px; background: rgba(255,255,255,.9);
    color: #333; padding: 3px 7px; border-radius: 6px; font-weight: 600; font-size: .68rem;
    pointer-events: none; text-transform: uppercase; letter-spacing: .02em;
  }}
  .nav {{
    position: absolute; top: 50%; transform: translateY(-50%); border: none;
    width: 30px; height: 30px; border-radius: 50%; background: rgba(0,0,0,.45);
    color: #fff; font-size: 1.1rem; line-height: 1; cursor: pointer;
  }}
  .nav:hover {{ background: rgba(0,0,0,.7); }}
  .nav.prev {{ left: 8px; }}
  .nav.next {{ right: 8px; }}
  .contagem {{
    position: absolute; top: 8px; right: 8px; background: rgba(0,0,0,.55);
    color: #fff; font-size: .72rem; padding: 2px 6px; border-radius: 8px;
    pointer-events: none;
  }}
  .acoes {{ position: absolute; top: 8px; left: 8px; display: flex; gap: 6px; z-index: 2; }}
  .acao {{
    width: 26px; height: 26px; border-radius: 50%; border: none; cursor: pointer;
    background: rgba(0,0,0,.5); color: #fff; font-size: .95rem; line-height: 1;
  }}
  .acao:hover {{ background: rgba(0,0,0,.75); }}
  .acao.favoritar.ativo {{ background: #e8b100; color: #fff; }}
  .acao.descartar.ativo {{ background: #c0392b; color: #fff; }}
  .acao.visto.ativo {{ background: #2d7dd2; color: #fff; }}
  .selo-duplicata {{
    position: absolute; top: 0; left: 0; right: 0; text-align: center;
    background: rgba(180,120,0,.9); color: #fff; font-size: .68rem; font-weight: 600;
    padding: 3px 6px; pointer-events: none;
  }}
  .selo-visto {{
    display: none; position: absolute; bottom: 0; left: 0; right: 0; text-align: center;
    background: rgba(20,20,20,.72); color: #fff; font-size: .68rem; font-weight: 600;
    padding: 3px 6px; pointer-events: none; text-transform: uppercase; letter-spacing: .03em;
  }}
  .card[data-visto="1"] .selo-visto {{ display: block; }}
  .card[data-visto="1"] .fotos {{ filter: grayscale(.4); }}
  .card[data-favorito="1"] {{ outline: 2px solid #e8b100; outline-offset: -2px; }}
  .card[data-descartado="1"] {{ opacity: .45; }}
  .card[data-novo="1"] {{ border-left: 4px solid #2ecc71; }}
  .preco-linha {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin: 2px 0 4px;
  }}
  .preco.pendente {{
    position: static; background: none; color: #8a4f00; padding: 0;
    font-size: 1.1rem; font-weight: 700;
  }}
  .preco-sufixo {{ font-size: .78rem; color: #8a4f00; }}
  .selo-excluido {{
    display: inline-block; margin: 0 0 6px; background: #fde8e8; color: #8a1c1c; border: 1px solid #e0a0a0;
    font-size: .72rem; font-weight: 700; padding: 2px 7px; border-radius: 6px;
  }}
  .selo-pendente {{
    background: #fff3d6; color: #7a4a00; border: 1px dashed #b26a00;
    font-size: .66rem; font-weight: 700; padding: 2px 6px; border-radius: 6px;
    text-transform: uppercase; letter-spacing: .02em; white-space: nowrap;
  }}
  .aviso-pendente {{ margin: 0 0 6px; font-size: .74rem; line-height: 1.3; color: #7a4a00; }}
  .selo-novo {{
    display: none; position: absolute; top: 8px; right: 8px; background: #2ecc71;
    color: #fff; font-size: .68rem; font-weight: 700; padding: 3px 7px; border-radius: 6px;
    pointer-events: none; text-transform: uppercase; letter-spacing: .03em;
  }}
  .card[data-novo="1"] .selo-novo {{ display: block; }}
  .card[data-novo="1"] .contagem {{ top: 32px; }}
  .card-body {{ display: block; padding: 12px 14px; text-decoration: none; color: inherit; }}
  .card-body h2 {{
    font-size: .95rem; margin: 0 0 6px; font-weight: 600; line-height: 1.3;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  }}
  .local {{ margin: 0 0 4px; font-size: .85rem; color: #555; }}
  .mudou-preco {{ margin: 0 0 4px; font-size: .8rem; font-weight: 600; }}
  .mudou-preco.baixou {{ color: #17994e; }} .mudou-preco.subiu {{ color: #c0392b; }}
  .mudou-preco span {{ font-weight: 400; color: #888; }}
  .outros-portais {{ margin: 0; padding: 0 14px 8px; font-size: .78rem; color: #777; }}
  .outros-portais a {{ color: #2d7dd2; text-decoration: none; }}
  .avisos-card {{ margin: 0; padding: 0 14px 10px; display: flex; flex-wrap: wrap; gap: 6px; }}
  .avisos-card span {{ font-size: .7rem; padding: 2px 7px; border-radius: 10px; background: rgba(240,160,48,.18); color: #9a5b00; cursor: help; }}
  @media (prefers-color-scheme: dark) {{ .avisos-card span {{ color: #f0b860; }} }}
  .detalhes {{ margin: 0; font-size: .8rem; color: #777; }}
  .vazio {{ color: #888; padding: 40px 0; text-align: center; display: none; }}
  #mapa {{ margin: 0 0 20px; }}
  #mapa[hidden] {{ display: none; }}
  .mapa-aviso {{ font-size: .78rem; color: #888; margin: 0 0 8px; }}
  #mapa-leaflet {{ height: 480px; border-radius: 10px; overflow: hidden; }}
  .mapa-popup {{ font-size: .85rem; }}
  .mapa-popup a {{ color: inherit; }}
  .mapa-popup .preco {{ font-weight: 700; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #16161a; color: #eee; }}
    .card {{ background: #232327; box-shadow: none; border: 1px solid #333; }}
    .filtros {{ background: #232327; border: 1px solid #333; }}
    .filtros input, .filtros select {{ background: #16161a; border-color: #3a3a3a; }}
    .filtros button {{ background: #2c2c30; border-color: #3a3a3a; color: #eee; }}
    .filtros button:hover {{ background: #38383d; }}
    .filtros label {{ color: #999; }}
    .contador {{ color: #999; }}
    .selo-site {{ background: rgba(30,30,30,.85); color: #eee; }}
    .local {{ color: #aaa; }}
    .detalhes {{ color: #888; }}
    .preco.pendente, .preco-sufixo {{ color: #f0a030; }}
    .selo-pendente {{ background: #3a2a10; color: #ffcf7a; border-color: #c88a2a; }}
    .aviso-pendente {{ color: #e0b070; }}
    .resumo {{ color: #999; }}
    .link-config {{ color: #5b9fe0; }}
  }}
</style>
</head>
<body>
  <div class="topo">
    <h1>{titulo_pagina}</h1>
    <div class="links-topo">
      {link_alternativa_html}
      <a class="link-config" href="{link_config}">⚙ Configuração</a>
    </div>
  </div>
  <p class="resumo">{total} anúncios · atualizado em {atualizado_em} · próxima atualização em <span id="contagem-refresh">--</span></p>
  {aviso_fontes_html}
  <p class="resumo destaque-novos" id="resumo-novos" hidden></p>

  <div class="filtros">
    <label class="cresce">Buscar
      <input type="text" id="f-busca" placeholder="título ou bairro">
    </label>
    <label>Cidade
      <select id="f-cidade"><option value="">Todas</option>{opcoes_cidade}</select>
    </label>
    <label>Preço até
      <input type="number" id="f-preco" placeholder="ex: 3000" min="0" step="50">
    </label>
    <label>Área mín. (m²)
      <input type="number" id="f-area" placeholder="ex: 100" min="0" step="10">
    </label>
    <label>Quartos (mín.)
      <select id="f-quartos">
        <option value="0">Qualquer</option>
        <option value="1">1+</option>
        <option value="2">2+</option>
        <option value="3">3+</option>
        <option value="4">4+</option>
      </select>
    </label>
    <label>Site
      <select id="f-site"><option value="">Todos</option>{opcoes_site}</select>
    </label>
    {filtro_tipo}
    {filtro_custo}
    <label>Ordenar por
      <select id="f-ordem">
        <option value="recentes">Mais recentes</option>
        <option value="preco-asc">Menor preço</option>
        <option value="preco-desc">Maior preço</option>
      </select>
    </label>
    <label class="check">
      <input type="checkbox" id="f-so-favoritos"> Só favoritos
    </label>
    {filtro_financiamento}
    <label>Excluídos pelo sistema
      <select id="f-excluidos"><option value="">Não mostrar</option>{opcoes_excluidos}</select>
    </label>
    <label>Meus marcados
      <select id="f-marcados"><option value="">Todos</option><option value="ocultados">Só ocultados</option><option value="vistos">Só vistos</option></select>
    </label>
    <label class="check">
      <input type="checkbox" id="f-mostrar-descartados"> Mostrar descartados
    </label>
    <label class="check">
      <input type="checkbox" id="f-esconder-vistos"> Esconder vistos
    </label>
    <label class="check">
      <input type="checkbox" id="f-so-novos"> <span id="f-so-novos-rotulo">Só novos desde a última visita</span>
    </label>
    <label class="check">
      <input type="checkbox" id="f-baixou"> Baixaram de preço
    </label>
    <button type="button" id="f-nao-abertos" title="Mostra só os anúncios que você ainda não abriu nem ocultou, do mais recente pro mais antigo">Ainda não abri</button>
    <button type="button" id="f-mapa">Ver no mapa</button>
    <button type="button" id="f-limpar">Limpar filtros</button>
    <span class="contador" id="f-contador"></span>
  </div>

  <div id="mapa" hidden>
    <p class="mapa-aviso">Localização aproximada (pelo bairro/RA, não é o endereço exato).</p>
    <div id="mapa-leaflet"></div>
  </div>

  <div class="grid" id="grid"></div>
  <p class="vazio" id="vazio">Nenhum anúncio bate com esses filtros.</p>
  <button type="button" class="mais" id="mais" hidden>Mostrar mais</button>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script id="config" type="application/json">{config_json}</script>
<script id="dados" type="application/json">{dados_json}</script>
<script id="excluidos" type="application/json">{excluidos_json}</script>
<script>{script}</script>
</body>
</html>
"""


DIAS_AVISO_SEM_CONFERIR = 3      # selo "página não conferida há N dias" a partir daqui
DIAS_MOSTRAR_MUDANCA_PRECO = 30  # "baixou de R$ X" aparece por este tempo depois da mudança


def _composicao_preco(a: dict, aluguel_pagina: bool = False) -> str:
    """"aluguel R$ 3.800 + condomínio R$ 600" quando o preço mostrado é o total.

    Na página de aluguel, anúncio sem condomínio confirmado (QuintoAndar já traz o
    custo total) é sinalizado: o preço mostrado pode estar abaixo do total real."""
    if aluguel_pagina and not custo_total_confirmado(a):
        return (f"Condomínio não confirmado ({ROTULO_ESTADO[status_condominio(a)]}): o total por mês "
                "pode ser maior que o preço mostrado")
    try:
        aluguel, cond = int(a.get("preco_aluguel") or 0), int(a.get("condominio") or 0)
    except ValueError:
        return ""
    if not aluguel or not cond:
        return ""
    fmt = lambda n: f"R$ {n:,}".replace(",", ".")
    return f"Total por mês: aluguel {fmt(aluguel)} + condomínio {fmt(cond)}"


def _json_no_html(valor) -> str:
    # dentro de <script>, "</" fecharia a tag antes da hora
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _posicao_no_mapa(id_unico: str, cidade: str) -> tuple[str, str]:
    """Coordenada aproximada (centro da cidade/RA + um espalhamento leve e
    determinístico, só pra não desenhar vários pins exatamente empilhados)."""
    centro = cidades.centroide(cidade)
    if not centro:
        return "", ""
    digest = hashlib.md5(id_unico.encode()).hexdigest()
    dx = (int(digest[:8], 16) / 0xFFFFFFFF - 0.5) * 0.02
    dy = (int(digest[8:16], 16) / 0xFFFFFFFF - 0.5) * 0.02
    return f"{centro[0] + dx:.5f}", f"{centro[1] + dy:.5f}"


def gerar(
    horas_refresh: float = 1,
    caminho_csv: str = CAMINHO_CSV,
    caminho_html: str = CAMINHO_HTML,
    titulo_pagina: str = "Procurador de Imóveis",
    link_config: str = "/configuracao.html",
    link_alternativa: tuple[str, str] | None = ("/anuncios_venda.html", "🏷 Ver imóveis à venda"),
    mostrar_filtro_tipo: bool = False,
    mostrar_filtro_financiamento: bool = False,
):
    if not os.path.exists(caminho_csv):
        print(f"Nenhum {os.path.basename(caminho_csv)} encontrado ainda. Rode a busca primeiro.")
        return None

    with open(caminho_csv, newline="", encoding="utf-8") as f:
        todas = list(csv.DictReader(f))
    anuncios = [a for a in todas if not a.get("excluido")]
    # excluídos pelo sistema: vão numa lista separada (filtro "Excluídos pelo sistema")
    excluidos = sorted((a for a in todas if a.get("excluido")), key=lambda a: a.get("encontrado_em", ""), reverse=True)

    anuncios.sort(key=lambda a: a.get("encontrado_em", ""), reverse=True)

    cidades_disponiveis = sorted({a.get("cidade", "") for a in anuncios if a.get("cidade")})
    sites = sorted({a.get("site", "") for a in anuncios if a.get("site")})

    # Possíveis duplicatas: mesma cidade + bairro + preço + quartos + metragem, em
    # sites diferentes. Cada critério sozinho é fraco (muito lote tem metragem
    # padronizada, "Brasília" sozinho é genérico demais), mas os cinco juntos batendo
    # ao mesmo tempo é uma coincidência bem improvável. Anúncios sem metragem ou sem
    # bairro reconhecível não entram nessa checagem — não dá pra comparar direito.
    def _chave_duplicata(a):
        bairro = cidades.bairro(a.get("site", ""), a.get("localizacao", ""))
        if not bairro or not a.get("area_m2"):
            return None
        return (a.get("cidade", ""), bairro, a.get("preco_num", ""), a.get("quartos", ""), a.get("area_m2", ""))

    grupos = {}
    for a in anuncios:
        chave = _chave_duplicata(a)
        if chave:
            grupos.setdefault(chave, set()).add(a.get("site", ""))
    grupos_duplicados = {chave for chave, sites_no_grupo in grupos.items() if len(sites_no_grupo) > 1}

    # O mesmo imóvel em mais de um portal vira UM card (com o link de cada portal), em vez
    # de 2-3 cards iguais. O card é o do anúncio mais antigo do grupo (critério estável: não
    # troca de dono a cada busca); os outros entram em "o". Excluídos não são agrupados.
    membros = {}
    for a in anuncios:
        chave = _chave_duplicata(a)
        if chave in grupos_duplicados:
            membros.setdefault(chave, []).append(a)
    outros_do_principal, secundarios = {}, set()
    for grupo in membros.values():
        grupo.sort(key=lambda a: (a.get("encontrado_em", ""), a.get("site", ""), a["id"]))
        vistos_site, resto = {grupo[0].get("site", "")}, []
        for a in grupo[1:]:
            if a.get("site", "") in vistos_site:
                continue  # dois anúncios do MESMO portal no grupo: podem ser casas diferentes, ficam separados
            vistos_site.add(a.get("site", ""))
            resto.append(a)
            secundarios.add(id(a))
        outros_do_principal[id(grupo[0])] = resto
    agora = datetime.now()

    def _dias_desde(texto: str):
        try:
            return (agora - datetime.strptime(texto, "%Y-%m-%d %H:%M")).days
        except (ValueError, TypeError):
            return None

    lista, lista_excluidos = [], []
    for a in anuncios + excluidos:
        if id(a) in secundarios:
            continue  # aparece dentro do card do anúncio principal do grupo
        outros = outros_do_principal.get(id(a), [])
        fotos = [u for u in (a.get("imagens") or "").split("|") if u]
        if not fotos:
            fotos = next(([u for u in (o.get("imagens") or "").split("|") if u] for o in outros if o.get("imagens")), [])
        # selos de confiança (só anúncio ativo): há quantos dias a página não é conferida no
        # portal, e se a descrição já foi lida (sem ela, pet / lote compartilhado não foram checados)
        dias_sem_conferir = _dias_desde(a.get("pagina_verificada_em") or a.get("encontrado_em", ""))
        try:
            anterior = int(a.get("preco_anterior") or 0)
        except ValueError:
            anterior = 0
        dias_preco = _dias_desde(a.get("preco_mudou_em", ""))
        if a.get("excluido"):
            fotos = fotos[:3]  # são muitos: 3 fotos bastam pra reconhecer o imóvel
        try:
            quartos_num = int(a["quartos"])
        except (ValueError, TypeError):
            quartos_num = 0
        try:
            area_num = int(float(a["area_m2"]))
        except (ValueError, TypeError):
            area_num = 0

        area_terreno = a.get("area_terreno_m2")
        if area_terreno and a.get("area_m2") and area_terreno != a["area_m2"]:
            # área do card (o que o site destacou) pode ser só a construída —
            # quando a descrição menciona um terreno diferente, mostra os dois
            # em vez de confiar cegamente num número só (ver _extrair_area_terreno).
            area_texto = f"{a['area_m2']} m² constr. · terreno {area_terreno} m²"
        else:
            area_texto = f"{a.get('area_m2') or '?'} m²"

        chave_grupo = _chave_duplicata(a)
        id_unico = f"{a.get('site', '')}:{a['id']}"
        lat, lng = _posicao_no_mapa(id_unico, a.get("cidade", ""))
        try:
            preco_num = int(float(a.get("preco_num") or 0))
        except ValueError:
            preco_num = 0
        (lista_excluidos if a.get("excluido") else lista).append({
            **({"x": a["excluido"]} if a.get("excluido") else {}),
            "i": id_unico, "s": a.get("site", ""), "t": a["titulo"], "p": a["preco"], "pn": preco_num,
            "l": a["localizacao"], "c": a.get("cidade", ""), "q": a["quartos"], "qn": quartos_num,
            "b": a["banheiros"], "a": area_texto, "an": area_num, "k": a["link"], "f": fotos,
            "ti": a.get("tipo_imovel") or "casa", "fi": a.get("aceita_financiamento") or "",
            "e": a.get("encontrado_em", ""),
            # possível duplicata que NÃO foi juntada (dois anúncios do mesmo portal no grupo)
            "d": 1 if (chave_grupo in grupos_duplicados and not a.get("excluido") and not outros) else 0,
            **({"o": [{"i": f"{o.get('site', '')}:{o['id']}", "s": o.get("site", ""), "k": o["link"], "t": o["titulo"]} for o in outros]} if outros else {}),
            **({"pv": dias_sem_conferir} if (not a.get("excluido") and dias_sem_conferir is not None
                                              and dias_sem_conferir >= DIAS_AVISO_SEM_CONFERIR) else {}),
            **({"dl": 1} if (not a.get("excluido") and a.get("detalhe_ok") != "1") else {}),
            **({"pa": anterior} if (anterior and not a.get("excluido") and dias_preco is not None
                                    and dias_preco <= DIAS_MOSTRAR_MUDANCA_PRECO and anterior != preco_num) else {}),
            "ob": "" if a.get("excluido") else _composicao_preco(a, aluguel_pagina=not mostrar_filtro_tipo),
            "cs": 1 if (not mostrar_filtro_tipo and not a.get("excluido") and not custo_total_confirmado(a)) else 0,
            "la": float(lat) if lat else None, "lo": float(lng) if lng else None,
        })

    opcoes_cidade = "".join(OPCAO.format(valor=html.escape(c), rotulo=html.escape(c)) for c in cidades_disponiveis)
    opcoes_site = "".join(OPCAO.format(valor=html.escape(s), rotulo=html.escape(s)) for s in sites)

    por_motivo = {}
    for a in excluidos:
        por_motivo[a["excluido"]] = por_motivo.get(a["excluido"], 0) + 1
    opcoes_excluidos = OPCAO.format(valor="*", rotulo=f"Todos os excluídos ({len(excluidos)})") + "".join(
        OPCAO.format(valor=html.escape(m), rotulo=html.escape(f"{m} ({n})"))
        for m, n in sorted(por_motivo.items(), key=lambda x: -x[1]))
    filtro_tipo = FILTRO_TIPO if mostrar_filtro_tipo else ""
    filtro_custo = "" if mostrar_filtro_tipo else FILTRO_CUSTO
    filtro_financiamento = FILTRO_FINANCIAMENTO if mostrar_filtro_financiamento else ""
    link_alternativa_html = ""
    if link_alternativa:
        href, texto = link_alternativa
        link_alternativa_html = f'<a class="link-config" href="{html.escape(href)}">{html.escape(texto)}</a>'

    aviso = estado_fontes.aviso_dfimoveis()
    aviso_fontes_html = (f'<p class="aviso-fonte" role="note">⚠ {html.escape(aviso["texto"])} '
                         f'<a href="{html.escape(aviso["link"])}">{html.escape(aviso["rotulo_link"])}</a></p>') if aviso else ""

    gerado_em = datetime.now()
    pagina = PAGINA.format(
        total=len(anuncios), atualizado_em=gerado_em.strftime("%Y-%m-%d %H:%M"),
        opcoes_cidade=opcoes_cidade, opcoes_site=opcoes_site,
        config_json=_json_no_html({"gerado_em": gerado_em.isoformat(), "horas_refresh": horas_refresh}),
        dados_json=_json_no_html(lista), excluidos_json=_json_no_html(lista_excluidos),
        opcoes_excluidos=opcoes_excluidos, script=SCRIPT,
        titulo_pagina=html.escape(titulo_pagina), link_config=html.escape(link_config),
        link_alternativa_html=link_alternativa_html, aviso_fontes_html=aviso_fontes_html, filtro_tipo=filtro_tipo, filtro_custo=filtro_custo,
        filtro_financiamento=filtro_financiamento,
    )

    # atômico: o servidor local nunca serve uma página pela metade
    with open(caminho_html + ".tmp", "w", encoding="utf-8") as f:
        f.write(pagina)
    os.replace(caminho_html + ".tmp", caminho_html)

    return caminho_html


if __name__ == "__main__":
    caminho = gerar()
    if caminho:
        print(f"Página gerada em: {caminho}")
