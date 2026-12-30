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
    merchants: [],     // lista de ID-uri URL; [] = toate magazinele
    sort: "relevance", // relevance | price_asc | price_desc
    priceMin: null,
    priceMax: null,
    page: 1
  };

  // Mapare determinista comerciant (valoarea din index) <-> ID URL.
  var merchantMap = { idToName: {}, nameToId: {}, allIds: [], allNames: [] };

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
  var merchantFilterEl = $("merchant-filter");
  var sortSelect = $("sort-select");
  var priceMinInput = $("price-min");
  var priceMaxInput = $("price-max");
  var priceErrorEl = $("price-error");
  var countEl = $("results-count");
  var resultsEl = $("results");
  var paginationEl = $("pagination");
  var emptyEl = $("empty-state");
  var errorEl = $("error-state");
  var loadingEl = $("loading-state");
  var activeFiltersEl = $("active-filters");
  var resetFiltersBtn = $("reset-filters");
  var filtersToggle = $("filters-toggle");
  var filtersPanel = $("filters-panel");
  var filtersActiveCount = $("filters-active-count");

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

  /* Mapare stabila comerciant (valoarea din index) <-> ID URL.
     Rezolva coliziunile de slug determinist (sufix -2, -3, ...). */
  function buildMerchantMap() {
    var names = {};
    index.forEach(function (o) {
      if (o && typeof o.merchant === "string" && o.merchant) names[o.merchant] = true;
    });
    var allNames = Object.keys(names).sort();
    var used = {};
    var idToName = {};
    var nameToId = {};
    allNames.forEach(function (name) {
      var base = slugify(name) || "merchant";
      var id = base;
      var suffix = 2;
      while (used[id]) { id = base + "-" + suffix; suffix += 1; }
      used[id] = true;
      idToName[id] = name;
      nameToId[name] = id;
    });
    return {
      idToName: idToName,
      nameToId: nameToId,
      allIds: allNames.map(function (name) { return nameToId[name]; }),
      allNames: allNames
    };
  }

  /* Parsare valoare de pret: accepta punct si virgula zecimala, respinge
     negativele, textul, NaN si Infinity. Gol = null (fara filtru). */
  function parsePriceValue(raw) {
    if (raw === null || raw === undefined) return { ok: true, value: null };
    var s = String(raw).trim();
    if (s === "") return { ok: true, value: null };
    s = s.replace(/\s+/g, "").replace(",", ".");
    if (!/^(\d+(\.\d+)?|\.\d+)$/.test(s)) return { ok: false, value: null };
    var n = Number(s);
    if (!isFinite(n) || n < 0) return { ok: false, value: null };
    return { ok: true, value: n };
  }

  function sanitizeMerchantIds(raw) {
    var known = merchantMap.allIds;
    var out = [];
    var seen = {};
    if (raw) {
      String(raw).split(",").forEach(function (part) {
        var id = part.trim();
        if (id && known.indexOf(id) !== -1 && !seen[id]) {
          seen[id] = true;
          out.push(id);
        }
      });
    }
    if (known.length && out.length === known.length) return []; // toti = implicit
    return out;
  }

  function readStateFromUrl() {
    var params = new URLSearchParams(window.location.search);
    var q = (params.get("q") || "").trim();
    var merchants = sanitizeMerchantIds(params.get("merchant"));
    var minRes = parsePriceValue(params.get("min"));
    var maxRes = parsePriceValue(params.get("max"));
    var min = minRes.ok ? minRes.value : null;
    var max = maxRes.ok ? maxRes.value : null;
    if (min !== null && max !== null && min > max) { min = null; max = null; }
    var sort = params.get("sort");
    if (sort !== "price_asc" && sort !== "price_desc") sort = "relevance";
    var page = parseInt(params.get("page"), 10);
    if (!isFinite(page) || page < 1) page = 1;
    return {
      query: q,
      merchants: merchants,
      sort: sort,
      priceMin: min,
      priceMax: max,
      page: page
    };
  }

  function buildUrl() {
    var parts = [];
    function add(key, value) {
      parts.push(key + "=" + encodeURIComponent(String(value)).replace(/%2C/gi, ","));
    }
    var q = (state.query || "").trim();
    if (q) add("q", q);
    if (state.merchants.length) add("merchant", state.merchants.slice().sort().join(","));
    if (state.priceMin !== null) add("min", state.priceMin);
    if (state.priceMax !== null) add("max", state.priceMax);
    if (state.sort === "price_asc" || state.sort === "price_desc") add("sort", state.sort);
    if (state.page > 1) add("page", state.page);
    var qs = parts.join("&");
    return window.location.pathname + (qs ? "?" + qs : "") + (window.location.hash || "");
  }

  function syncUrl(mode) {
    if (!window.history || typeof window.history.pushState !== "function") return;
    var url = buildUrl();
    var current = window.location.pathname + window.location.search + window.location.hash;
    if (url === current) return;
    if (mode === "push") window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
  }

  function applyState(next) {
    state.query = next.query || "";
    state.merchants = Array.isArray(next.merchants) ? next.merchants.slice() : [];
    state.sort = next.sort || "relevance";
    state.priceMin = next.priceMin === undefined ? null : next.priceMin;
    state.priceMax = next.priceMax === undefined ? null : next.priceMax;
    state.page = next.page || 1;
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
      var merchant = o.merchant || "";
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
    var selectedNames = null;
    if (state.merchants.length) {
      selectedNames = {};
      state.merchants.forEach(function (id) {
        var name = merchantMap.idToName[id];
        if (name) selectedNames[name] = true;
      });
    }
    return index.filter(function (o) {
      if (!matches(o, tokens)) return false;
      if (selectedNames && !selectedNames[o.merchant]) return false;
      if (state.priceMin !== null && o.price_num < state.priceMin) return false;
      if (state.priceMax !== null && o.price_num > state.priceMax) return false;
      return true;
    });
  }

  function sortedList(list) {
    var a = list.slice();
    if (state.sort === "price_asc" || state.sort === "price_desc") {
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
    if (total === 0) {
      emptyEl.textContent = "Nu am găsit produse pentru filtrele selectate. Modifică sau resetează filtrele.";
    }
    emptyEl.style.display = (total === 0) ? "block" : "none";
    if (total > 0) {
      var frag = document.createDocumentFragment();
      pageItems.forEach(function (o) { frag.appendChild(buildCard(o)); });
      resultsEl.appendChild(frag);
    }
    renderPagination(pages);
    renderActiveFilters();
    updateResetButton();
  }

  function renderPagination(pages) {
    paginationEl.textContent = "";
    if (pages <= 1) return;

    var prev = document.createElement("button");
    prev.type = "button";
    prev.textContent = "‹ Înapoi";
    prev.disabled = state.page <= 1;
    prev.addEventListener("click", function () {
      if (state.page > 1) {
        state.page -= 1;
        render();
        syncUrl("push");
      }
    });

    var label = document.createElement("span");
    label.className = "page-label";
    label.textContent = "Pagina " + state.page + " din " + pages;

    var next = document.createElement("button");
    next.type = "button";
    next.textContent = "Înainte ›";
    next.disabled = state.page >= pages;
    next.addEventListener("click", function () {
      if (state.page < pages) {
        state.page += 1;
        render();
        syncUrl("push");
      }
    });

    paginationEl.appendChild(prev);
    paginationEl.appendChild(label);
    paginationEl.appendChild(next);
  }

  function showPriceError(message, minInvalid, maxInvalid) {
    if (priceErrorEl) {
      priceErrorEl.textContent = message;
      priceErrorEl.hidden = false;
    }
    if (priceMinInput) {
      if (minInvalid) priceMinInput.setAttribute("aria-invalid", "true");
      else priceMinInput.removeAttribute("aria-invalid");
    }
    if (priceMaxInput) {
      if (maxInvalid) priceMaxInput.setAttribute("aria-invalid", "true");
      else priceMaxInput.removeAttribute("aria-invalid");
    }
  }

  function clearPriceError() {
    if (priceErrorEl) {
      priceErrorEl.textContent = "";
      priceErrorEl.hidden = true;
    }
    if (priceMinInput) priceMinInput.removeAttribute("aria-invalid");
    if (priceMaxInput) priceMaxInput.removeAttribute("aria-invalid");
  }

  function readPriceInputs() {
    var minRes = parsePriceValue(priceMinInput.value);
    var maxRes = parsePriceValue(priceMaxInput.value);
    if (!minRes.ok || !maxRes.ok) {
      showPriceError("Introduceți valori numerice pozitive pentru preț (ex. 100 sau 199,99).", !minRes.ok, !maxRes.ok);
      return { valid: false };
    }
    if (minRes.value !== null && maxRes.value !== null && minRes.value > maxRes.value) {
      showPriceError("Prețul minim nu poate fi mai mare decât prețul maxim.", true, true);
      return { valid: false };
    }
    clearPriceError();
    return { valid: true, priceMin: minRes.value, priceMax: maxRes.value };
  }

  function applyPriceInputs(mode) {
    var res = readPriceInputs();
    if (!res.valid) return false;
    if (state.priceMin !== res.priceMin || state.priceMax !== res.priceMax) {
      state.priceMin = res.priceMin;
      state.priceMax = res.priceMax;
      state.page = 1;
    }
    render();
    syncUrl(mode);
    return true;
  }

  function debounce(fn, ms) {
    var t;
    return function () { clearTimeout(t); t = setTimeout(fn, ms); };
  }

  function syncMerchantControls() {
    if (!merchantFilterEl) return;
    var allInput = document.getElementById("merchant-all");
    if (allInput) allInput.checked = state.merchants.length === 0;
    var boxes = merchantFilterEl.querySelectorAll("input[data-merchant-id]");
    for (var i = 0; i < boxes.length; i++) {
      var id = boxes[i].getAttribute("data-merchant-id");
      boxes[i].checked = state.merchants.indexOf(id) !== -1;
    }
  }

  function syncControlsFromState() {
    if (searchInput) searchInput.value = state.query;
    if (merchantFilterEl) syncMerchantControls();
    if (priceMinInput) priceMinInput.value = state.priceMin === null ? "" : String(state.priceMin);
    if (priceMaxInput) priceMaxInput.value = state.priceMax === null ? "" : String(state.priceMax);
    if (sortSelect) sortSelect.value = state.sort;
    clearPriceError();
  }

  function populateMerchants() {
    if (!merchantFilterEl) return;
    merchantFilterEl.textContent = "";

    var allLabel = document.createElement("label");
    allLabel.className = "merchant-option merchant-option-all";
    var allInput = document.createElement("input");
    allInput.type = "checkbox";
    allInput.id = "merchant-all";
    allInput.value = "";
    var allText = document.createElement("span");
    allText.textContent = "Toate magazinele";
    allLabel.appendChild(allInput);
    allLabel.appendChild(allText);
    merchantFilterEl.appendChild(allLabel);

    merchantMap.allIds.forEach(function (id) {
      var label = document.createElement("label");
      label.className = "merchant-option";
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.name = "merchant";
      cb.value = id;
      cb.setAttribute("data-merchant-id", id);
      var span = document.createElement("span");
      span.textContent = merchantMap.idToName[id] || id;
      label.appendChild(cb);
      label.appendChild(span);
      merchantFilterEl.appendChild(label);
    });

    merchantFilterEl.addEventListener("change", function (event) {
      var target = event.target;
      if (!target || target.type !== "checkbox") return;
      if (target.id === "merchant-all") {
        state.merchants = [];
      } else {
        var id = target.getAttribute("data-merchant-id");
        var list = state.merchants.slice();
        if (target.checked) {
          if (id && list.indexOf(id) === -1) list.push(id);
        } else {
          list = list.filter(function (x) { return x !== id; });
        }
        if (merchantMap.allIds.length && list.length === merchantMap.allIds.length) list = [];
        state.merchants = list;
      }
      state.page = 1;
      syncMerchantControls();
      render();
      syncUrl("push");
    });
  }

  function filtersAreActive() {
    return !!(state.query.trim() || state.merchants.length || state.priceMin !== null ||
      state.priceMax !== null || state.sort !== "relevance" || state.page > 1);
  }

  function updateResetButton() {
    if (resetFiltersBtn) resetFiltersBtn.disabled = !filtersAreActive();
  }

  function makeFilterChip(label, kind, value) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "filter-chip";
    btn.setAttribute("data-filter-kind", kind);
    if (value !== undefined && value !== null) btn.setAttribute("data-filter-value", value);
    var text = document.createElement("span");
    text.textContent = label;
    var x = document.createElement("span");
    x.className = "filter-chip-x";
    x.setAttribute("aria-hidden", "true");
    x.textContent = "×";
    btn.appendChild(text);
    btn.appendChild(x);
    btn.setAttribute("aria-label", "Elimină filtrul: " + label);
    btn.addEventListener("click", function () { removeFilter(kind, value); });
    return btn;
  }

  function renderActiveFilters() {
    if (!activeFiltersEl) return;
    activeFiltersEl.textContent = "";
    var count = 0;

    if (state.query.trim()) {
      activeFiltersEl.appendChild(makeFilterChip("Căutare: " + state.query.trim(), "query", ""));
      count += 1;
    }
    state.merchants.forEach(function (id) {
      var name = merchantMap.idToName[id] || id;
      activeFiltersEl.appendChild(makeFilterChip("Magazin: " + name, "merchant", id));
      count += 1;
    });
    if (state.priceMin !== null) {
      activeFiltersEl.appendChild(makeFilterChip("Preț min: " + state.priceMin, "min", ""));
      count += 1;
    }
    if (state.priceMax !== null) {
      activeFiltersEl.appendChild(makeFilterChip("Preț max: " + state.priceMax, "max", ""));
      count += 1;
    }
    if (state.sort === "price_asc" || state.sort === "price_desc") {
      var sortLabel = state.sort === "price_asc" ? "Preț crescător" : "Preț descrescător";
      activeFiltersEl.appendChild(makeFilterChip("Sortare: " + sortLabel, "sort", state.sort));
      count += 1;
    }

    activeFiltersEl.hidden = count === 0;
    if (filtersActiveCount) {
      filtersActiveCount.textContent = count ? "(" + count + ")" : "";
      filtersActiveCount.hidden = count === 0;
    }
  }

  function removeFilter(kind, value) {
    if (kind === "query") state.query = "";
    else if (kind === "merchant") state.merchants = state.merchants.filter(function (id) { return id !== value; });
    else if (kind === "min") state.priceMin = null;
    else if (kind === "max") state.priceMax = null;
    else if (kind === "sort") state.sort = "relevance";
    state.page = 1;
    syncControlsFromState();
    render();
    syncUrl("push");
  }

  function resetFilters() {
    state.query = "";
    state.merchants = [];
    state.sort = "relevance";
    state.priceMin = null;
    state.priceMax = null;
    state.page = 1;
    syncControlsFromState();
    render();
    syncUrl("push");
  }

  function onPopState() {
    if (!index) return;
    applyState(readStateFromUrl());
    syncControlsFromState();
    render();
    syncUrl("replace");
  }

  function applyQueryFromInput(mode) {
    state.query = searchInput.value;
    state.page = 1;
    render();
    syncUrl(mode);
  }

  function initControls() {
    var debouncedQuery = debounce(function () { applyQueryFromInput("push"); }, 250);
    searchInput.addEventListener("input", debouncedQuery);

    sortSelect.addEventListener("change", function () {
      state.sort = sortSelect.value;
      state.page = 1;
      render();
      syncUrl("push");
    });

    var debouncedPrice = debounce(function () { applyPriceInputs("push"); }, 400);
    priceMinInput.addEventListener("input", debouncedPrice);
    priceMaxInput.addEventListener("input", debouncedPrice);
    priceMinInput.addEventListener("change", function () { applyPriceInputs("push"); });
    priceMaxInput.addEventListener("change", function () { applyPriceInputs("push"); });
    priceMinInput.addEventListener("blur", function () { applyPriceInputs("push"); });
    priceMaxInput.addEventListener("blur", function () { applyPriceInputs("push"); });

    if (resetFiltersBtn) {
      resetFiltersBtn.addEventListener("click", resetFilters);
    }
    if (filtersToggle && filtersPanel) {
      filtersToggle.addEventListener("click", function () {
        var open = filtersPanel.classList.toggle("is-open");
        filtersToggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }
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
    if (!searchInput || !merchantFilterEl || !sortSelect || !priceMinInput || !priceMaxInput ||
        !countEl || !resultsEl || !paginationEl || !emptyEl || !errorEl || !loadingEl) {
      return;
    }
    var initialQuery = getQueryParam("q");
    if (initialQuery) searchInput.value = initialQuery;
    initControls();
    window.addEventListener("popstate", onPopState);
    loadingEl.style.display = "block";
    loadIndex()
      .then(function () {
        merchantMap = buildMerchantMap();
        populateMerchants();
        applyState(readStateFromUrl());
        syncControlsFromState();
        loadingEl.style.display = "none";
        render();
        syncUrl("replace");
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
