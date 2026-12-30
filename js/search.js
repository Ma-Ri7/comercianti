/* Motor de cautare produse — vanilla JS, fara biblioteci.
   Nu foloseste innerHTML pentru datele din feed; valideaza URL-urile. */
(function () {
  "use strict";

  var INDEX_URL = "data/search-index.json";
  var PAGE_SIZE = 24;
  var HOME_RESULTS_LIMIT = 6;
  var HOME_RECOMMENDED_LIMIT = 10;
  var HOME_RECOMMENDED_MIN = 8;

  var index = null;
  var indexPromise = null;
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

  // Homepage (PROD-074B): cautare inline + produse recomandate.
  var homeSearchForm = $("home-search-form");
  var homeSearchInput = $("home-search-input");
  var homeResultsSection = $("home-results-section");
  var homeResultsEl = $("home-results");
  var homeResultsCount = $("home-results-count");
  var homeResultsEmpty = $("home-results-empty");
  var homeResultsAll = $("home-results-all");
  var homeRecommendedEl = $("home-recommended");
  var homeRecommendedStatus = $("home-recommended-status");
  var recommendedArmed = false;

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

  /* O singura promisiune/cache pentru indexul de produse (folosita si de produse.html). */
  function loadIndex() {
    if (!indexPromise) {
      indexPromise = fetch(INDEX_URL)
        .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then(function (data) {
          index = Array.isArray(data) ? data : [];
          index.forEach(function (o) {
            o.title_norm = normalizeTitle(o.title);
            o.merchant_slug = slugify(o.merchant);
          });
          return index;
        })
        .catch(function (err) {
          indexPromise = null;
          throw err;
        });
    }
    return indexPromise;
  }

  /* Selectie determinista pentru homepage: intai cate un produs per comerciant,
     apoi completare pana la minim 8 daca exista mai putini comercianti. */
  function selectRecommended(all, limit) {
    var chosen = [];
    var usedIds = {};
    var usedMerchants = {};

    function take(o) {
      if (!o || o.stale || usedIds[o.record_id]) return false;
      usedIds[o.record_id] = true;
      chosen.push(o);
      return true;
    }

    all.forEach(function (o) {
      if (chosen.length >= limit) return;
      var merchant = o.merchant_slug || slugify(o.merchant || "");
      if (usedMerchants[merchant]) return;
      if (take(o)) usedMerchants[merchant] = true;
    });

    if (chosen.length < HOME_RECOMMENDED_MIN) {
      all.forEach(function (o) {
        if (chosen.length >= limit) return;
        take(o);
      });
    }

    return chosen;
  }

  function renderRecommended() {
    if (!homeRecommendedEl || !index) return;
    var picks = selectRecommended(index, HOME_RECOMMENDED_LIMIT);
    homeRecommendedEl.textContent = "";
    homeRecommendedEl.setAttribute("aria-busy", "false");
    if (!picks.length) {
      if (homeRecommendedStatus) homeRecommendedStatus.textContent = "Momentan nu sunt produse disponibile.";
      return;
    }
    if (homeRecommendedStatus) homeRecommendedStatus.textContent = "";
    picks.forEach(function (o) { homeRecommendedEl.appendChild(buildCard(o)); });
  }

  function loadRecommended() {
    if (index) { renderRecommended(); return; }
    if (homeRecommendedEl) homeRecommendedEl.setAttribute("aria-busy", "true");
    if (homeRecommendedStatus) homeRecommendedStatus.textContent = "Se incarca produsele recomandate...";
    loadIndex()
      .then(function () { renderRecommended(); })
      .catch(function () {
        if (homeRecommendedEl) homeRecommendedEl.setAttribute("aria-busy", "false");
        if (homeRecommendedStatus) homeRecommendedStatus.textContent = "Produsele recomandate nu sunt disponibile momentan.";
      });
  }

  /* Indexul nu se descarca la incarcarea paginii: sectiunea recomandata este
     activata la prima interactiune a utilizatorului (scroll/atingere/tastatura). */
  function armRecommendedLoader() {
    if (recommendedArmed) return;
    recommendedArmed = true;
    if (!homeRecommendedEl) return;
    if (!("IntersectionObserver" in window)) {
      loadRecommended();
      return;
    }
    var observer = new IntersectionObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        if (entries[i].isIntersecting) {
          observer.disconnect();
          loadRecommended();
          break;
        }
      }
    }, { rootMargin: "120px" });
    observer.observe(homeRecommendedEl);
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

  function resetHomeResults() {
    if (!homeResultsSection) return;
    homeResultsSection.hidden = true;
    if (homeResultsEl) homeResultsEl.textContent = "";
    if (homeResultsCount) homeResultsCount.textContent = "";
    if (homeResultsEmpty) homeResultsEmpty.hidden = true;
    if (homeResultsAll) homeResultsAll.href = "produse.html";
  }

  function renderHomeSearch(query) {
    var tokens = tokenize(query);
    var list = index.filter(function (o) { return matches(o, tokens); });
    var total = list.length;
    homeResultsSection.hidden = false;
    homeResultsCount.textContent = total + (total === 1 ? " rezultat" : " rezultate");
    homeResultsEl.textContent = "";
    list.slice(0, HOME_RESULTS_LIMIT).forEach(function (o) {
      homeResultsEl.appendChild(buildCard(o));
    });
    homeResultsEmpty.hidden = total !== 0;
    if (homeResultsAll) {
      homeResultsAll.href = "produse.html?q=" + encodeURIComponent(query);
      homeResultsAll.hidden = false;
    }
  }

  function runHomeSearch() {
    var query = homeSearchInput.value.trim();
    if (!query) { resetHomeResults(); return; }
    if (!index) {
      homeResultsSection.hidden = false;
      homeResultsCount.textContent = "Se incarca produsele...";
      homeResultsEl.textContent = "";
      homeResultsEmpty.hidden = true;
      if (homeResultsAll) homeResultsAll.href = "produse.html?q=" + encodeURIComponent(query);
      loadIndex()
        .then(function () {
          renderHomeSearch(query);
          if (homeRecommendedEl) renderRecommended();
        })
        .catch(function () {
          homeResultsCount.textContent = "Indexul de produse nu a putut fi incarcat.";
          homeResultsEmpty.hidden = true;
          if (homeRecommendedEl) homeRecommendedEl.setAttribute("aria-busy", "false");
          if (homeRecommendedStatus) homeRecommendedStatus.textContent = "Produsele recomandate nu sunt disponibile momentan.";
        });
      return;
    }
    renderHomeSearch(query);
  }

  function preloadHomeIndex() {
    loadIndex()
      .then(function () {
        if (homeRecommendedEl) renderRecommended();
        if (homeSearchInput && homeSearchInput.value.trim()) {
          renderHomeSearch(homeSearchInput.value.trim());
        }
      })
      .catch(function () {
        if (homeRecommendedEl) homeRecommendedEl.setAttribute("aria-busy", "false");
        if (homeRecommendedStatus) homeRecommendedStatus.textContent = "Produsele recomandate nu sunt disponibile momentan.";
      });
  }

  function initHome() {
    if (!homeSearchForm || !homeSearchInput || !homeResultsSection || !homeResultsEl) return;
    var debouncedHomeSearch = debounce(function () {
      if (!homeSearchInput.value.trim()) { resetHomeResults(); } else { runHomeSearch(); }
    }, 250);

    homeSearchInput.addEventListener("input", debouncedHomeSearch);
    homeSearchInput.addEventListener("focus", preloadHomeIndex);
    homeSearchForm.addEventListener("submit", function (event) {
      event.preventDefault();
      runHomeSearch();
    });

    ["scroll", "pointerdown", "keydown", "focusin"].forEach(function (evt) {
      window.addEventListener(evt, armRecommendedLoader, { passive: true, once: true });
    });
  }

  function init() {
    if (homeSearchForm && homeSearchInput && homeResultsSection && homeResultsEl) {
      initHome();
      return;
    }
    // Motorul de cautare complet ruleaza doar pe pagina produse.html.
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
    loadIndex()
      .then(function () {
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
