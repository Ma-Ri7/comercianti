/* Motor de cautare produse — vanilla JS, fara biblioteci.
   Nu foloseste innerHTML pentru datele din feed; valideaza URL-urile. */
(function () {
  "use strict";

  var INDEX_URL = "data/search-index.json";
  var PAGE_SIZE = 24;

  var index = null;
  var state = {
    query: "",
    merchant: "",      // merchant_slug ("" = toate)
    sort: "relevance", // relevance | price_asc | price_desc
    priceMin: null,
    priceMax: null,
    page: 1
  };

  function getQueryParam(name) {
    try {
      var params = new URLSearchParams(window.location.search);
      return params.get(name) || "";
    } catch (e) {
      return "";
    }
  }

  /* Cautarea globala din navbar (index.html + paginile de categorii):
     redirect catre pagina centralizata de rezultate, fara al doilea motor. */
  window.globalSearch = function (event) {
    if (event && typeof event.preventDefault === "function") {
      event.preventDefault();
    }
    var input = document.getElementById("global-search-input");
    var q = input ? input.value.trim() : "";
    if (q) {
      window.location.href = "produse.html?q=" + encodeURIComponent(q);
    } else {
      window.location.href = "produse.html";
    }
    return false;
  };

  function $(id) { return document.getElementById(id); }

  var searchInput = $("search-input");
  var merchantSelect = $("merchant-filter");
  var sortSelect = $("sort-select");
  var priceMinInput = $("price-min");
  var priceMaxInput = $("price-max");
  var countEl = $("results-count");
  var resultsEl = $("results");
  var paginationEl = $("pagination");
  var emptyEl = $("empty-state");
  var errorEl = $("error-state");
  var loadingEl = $("loading-state");

  function normalize(s) {
    return (s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }
  function tokenize(s) { return normalize(s).split(/\s+/).filter(Boolean); }

  function normalizeTitle(s) {
    var t = (s == null) ? "" : String(s);
    t = t.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    // Python re "\s" (Unicode White_Space) — excludes U+FEFF, unlike JS "\s".
    t = t.replace(/[\f\n\r\t\v\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/g, " ");
    return t.replace(/^ +| +$/g, "");
  }
  function slugify(value) {
    return (value || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  }

  function httpsUrl(url) {
    try {
      var u = new URL(url, window.location.href);
      return u.protocol === "https:" ? u.href : null;
    } catch (e) { return null; }
  }
  function safeLink(url) {
    try {
      var u = new URL(url, window.location.href);
      return (u.protocol === "http:" || u.protocol === "https:") ? u.href : null;
    } catch (e) { return null; }
  }

  function matches(offer, tokens) {
    if (!tokens.length) return true;
    var t = offer.title_norm || "";
    return tokens.every(function (tok) { return t.indexOf(tok) !== -1; });
  }

  function filteredList() {
    if (!index) return [];
    var tokens = tokenize(state.query);
    return index.filter(function (o) {
      if (!matches(o, tokens)) return false;
      if (state.merchant && o.merchant_slug !== state.merchant) return false;
      if (state.priceMin !== null && o.price_num < state.priceMin) return false;
      if (state.priceMax !== null && o.price_num > state.priceMax) return false;
      return true;
    });
  }

  function sortedList(list) {
    var a = list.slice();
    if (state.merchant && (state.sort === "price_asc" || state.sort === "price_desc")) {
      var asc = state.sort === "price_asc";
      a.sort(function (x, y) { return asc ? x.price_num - y.price_num : y.price_num - x.price_num; });
    }
    return a;
  }

  function buildCard(o) {
    var card = document.createElement("div");
    card.className = "product-card" + (o.stale ? " is-stale" : "");

    var imgWrap = document.createElement("div");
    imgWrap.className = "card-img";
    var imgUrl = httpsUrl(o.image_url);
    if (imgUrl) {
      var img = document.createElement("img");
      img.loading = "lazy";
      img.alt = o.title || "Imagine produs";
      img.src = imgUrl;
      img.addEventListener("error", function () { img.classList.add("img-failed"); });
      imgWrap.appendChild(img);
    }

    var body = document.createElement("div");
    body.className = "card-body";

    var title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = o.title || "";

    var merchant = document.createElement("div");
    merchant.className = "card-merchant";
    merchant.textContent = o.merchant || "";

    var price = document.createElement("div");
    price.className = "card-price";
    price.textContent = (o.price != null ? String(o.price) : "");

    if (o.stale) {
      var badge = document.createElement("span");
      badge.className = "stale-badge";
      badge.textContent = "Ofertă neactualizată";
      price.appendChild(badge);
    }

    body.appendChild(title);
    body.appendChild(merchant);
    body.appendChild(price);

    var href = safeLink(o.affiliate_url);
    if (href) {
      var link = document.createElement("a");
      link.href = href;
      link.target = "_blank";
      link.rel = "nofollow sponsored noopener";
      link.className = "card-link";
      link.textContent = "Vezi oferta";
      body.appendChild(link);
    }

    card.appendChild(imgWrap);
    card.appendChild(body);
    return card;
  }

function render() {
    var list = sortedList(filteredList());
    var total = list.length;
    countEl.textContent = total + (total === 1 ? " rezultat" : " rezultate");

    var pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    if (state.page > pages) state.page = pages;
    var start = (state.page - 1) * PAGE_SIZE;
    var pageItems = list.slice(start, start + PAGE_SIZE);

    resultsEl.textContent = "";
    emptyEl.style.display = (total === 0) ? "block" : "none";
    if (total > 0) {
      pageItems.forEach(function (o) { resultsEl.appendChild(buildCard(o)); });
    }
    renderPagination(pages);
  }

  function renderPagination(pages) {
    paginationEl.textContent = "";
    if (pages <= 1) return;

    var prev = document.createElement("button");
    prev.type = "button";
    prev.textContent = "‹ Înapoi";
    prev.disabled = state.page <= 1;
    prev.addEventListener("click", function () { if (state.page > 1) { state.page -= 1; render(); } });

    var label = document.createElement("span");
    label.className = "page-label";
    label.textContent = "Pagina " + state.page + " din " + pages;

    var next = document.createElement("button");
    next.type = "button";
    next.textContent = "Înainte ›";
    next.disabled = state.page >= pages;
    next.addEventListener("click", function () { if (state.page < pages) { state.page += 1; render(); } });

    paginationEl.appendChild(prev);
    paginationEl.appendChild(label);
    paginationEl.appendChild(next);
  }

  function updatePriceControls() {
    var single = !!state.merchant;
    priceMinInput.disabled = !single;
    priceMaxInput.disabled = !single;
    var opts = sortSelect.options;
    for (var i = 0; i < opts.length; i++) {
      if (opts[i].value === "price_asc" || opts[i].value === "price_desc") {
        opts[i].disabled = !single;
      }
    }
    if (!single && (state.sort === "price_asc" || state.sort === "price_desc")) {
      state.sort = "relevance";
      sortSelect.value = "relevance";
    }
  }

  function debounce(fn, ms) {
    var t;
    return function () { clearTimeout(t); t = setTimeout(fn, ms); };
  }

  function readPriceMin() {
    var v = priceMinInput.value.trim();
    var n = (v === "") ? null : Number(v);
    state.priceMin = (n !== null && isNaN(n)) ? null : n;
  }
  function readPriceMax() {
    var v = priceMaxInput.value.trim();
    var n = (v === "") ? null : Number(v);
    state.priceMax = (n !== null && isNaN(n)) ? null : n;
  }

  function initControls() {
    searchInput.addEventListener("input", debounce(function () {
      state.query = searchInput.value; state.page = 1; render();
    }, 250));

    merchantSelect.addEventListener("change", function () {
      state.merchant = merchantSelect.value; state.page = 1; updatePriceControls(); render();
    });

    sortSelect.addEventListener("change", function () {
      state.sort = sortSelect.value; state.page = 1; render();
    });

    priceMinInput.addEventListener("input", debounce(function () { readPriceMin(); state.page = 1; render(); }, 400));
    priceMaxInput.addEventListener("input", debounce(function () { readPriceMax(); state.page = 1; render(); }, 400));
  }

  function populateMerchants() {
    var map = {};
    index.forEach(function (o) { map[o.merchant_slug] = o.merchant; });
    Object.keys(map).sort().forEach(function (slug) {
      var opt = document.createElement("option");
      opt.value = slug;
      opt.textContent = map[slug] || slug;
      merchantSelect.appendChild(opt);
    });
  }

  function init() {
    // Motorul ruleaza doar pe pagina produse.html (elementele exista acolo).
    if (!searchInput || !merchantSelect || !sortSelect || !priceMinInput || !priceMaxInput ||
        !countEl || !resultsEl || !paginationEl || !emptyEl || !errorEl || !loadingEl) {
      return;
    }
    var initialQuery = getQueryParam("q");
    if (initialQuery) {
      searchInput.value = initialQuery;
      state.query = initialQuery;
    }
    initControls();
    updatePriceControls();
    loadingEl.style.display = "block";
    fetch(INDEX_URL)
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        index = Array.isArray(data) ? data : [];
        index.forEach(function (o) {
          o.title_norm = normalizeTitle(o.title);
          o.merchant_slug = slugify(o.merchant);
        });
        populateMerchants();
        loadingEl.style.display = "none";
        render();
      })
      .catch(function (e) {
        loadingEl.style.display = "none";
        errorEl.style.display = "block";
        errorEl.textContent = "Indexul de produse nu a putut fi încărcat (" +
          (e && e.message ? e.message : "eroare de rețea") + ").";
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
