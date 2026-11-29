/* Corona 1967 Explorer
 * Two stacked, view-synced MapLibre maps:
 *   map-today (bottom)  Esri World Imagery
 *   map-1967  (top)     CORONA mosaic (PMTiles on R2), clipped by the swipe handle
 */
(function () {
  "use strict";

  const C = window.VIEWER_CONFIG;
  const STORIES = window.STORIES || [];
  const $ = (id) => document.getElementById(id);
  const mapsEl = $("maps");

  if (!C) { notice("config.js not found (template: config.example.js)."); return; }
  const keyOk = C.ESRI_API_KEY && !C.ESRI_API_KEY.startsWith("PASTE");
  if (!keyOk) notice("Esri API key missing in config.js; today's imagery is unavailable.");

  // ---------- data sources ----------
  const protocol = new pmtiles.Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);
  const pmUrl = C.DATA_BASE + "/" + C.PMTILES;
  const archive = new pmtiles.PMTiles(pmUrl);
  protocol.add(archive);

  const withKey = (u) => u + "?token=" + encodeURIComponent(C.ESRI_API_KEY || "");
  const ATTRIBUTION =
    '1967: CORONA imagery courtesy of <a href="https://www.usgs.gov/" target="_blank" rel="noopener">U.S. Geological Survey</a> | ' +
    'Today: Powered by <a href="https://www.esri.com/" target="_blank" rel="noopener">Esri</a>. ' +
    'Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community';

  // Glyph PBFs for symbol labels
  const GLYPHS = C.GLYPHS || "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf";

  const todayStyle = {
    version: 8,
    glyphs: GLYPHS,
    sources: {
      imagery: { type: "raster", tiles: [withKey(C.ESRI_IMAGERY)], tileSize: 256, maxzoom: 19 }
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#1d2a33" } },
      { id: "imagery", type: "raster", source: "imagery" }
    ]
  };

  const pastStyle = {
    version: 8,
    glyphs: GLYPHS,
    sources: {
      corona: { type: "raster", url: "pmtiles://" + pmUrl, tileSize: 256 }
    },
    layers: [
      // No background layer: the today map shows through outside the 1967 coverage
      { id: "corona", type: "raster", source: "corona" }
    ]
  };

  // ---------- maps ----------
  const common = {
    center: [73.0, 20.8], zoom: 8.5, minZoom: 7, maxZoom: 17,
    attributionControl: false, dragRotate: false, pitchWithRotate: false, touchPitch: false
  };
  // hash: view state in the URL (#zoom/lat/lon) for shareable links
  const today = new maplibregl.Map({ container: "map-today", style: todayStyle, ...common, hash: true });
  const past = new maplibregl.Map({ container: "map-1967", style: pastStyle, ...common });
  [today, past].forEach((m) => m.touchZoomRotate.disableRotation());
  const todayReady = new Promise((res) => today.once("load", () => res(today)));
  const pastReady = new Promise((res) => past.once("load", () => res(past)));

  // Single attribution line, built from the layers enabled in config
  const credits = [];
  if (C.PLACES) credits.push("Place names © OpenStreetMap contributors");
  if (C.DISTRICTS) credits.push(C.DISTRICTS_CREDIT || "District boundaries: Survey of India");
  credits.push(ATTRIBUTION);
  today.addControl(new maplibregl.AttributionControl({ compact: false, customAttribution: credits.join(" | ") }), "bottom-right");
  // Phone: one-line credits; the full attribution opens from the (i) button
  const shortCredits = ["Powered by Esri"];
  if (C.PLACES) shortCredits.push("© OpenStreetMap");
  shortCredits.push("USGS");
  if (C.DISTRICTS) shortCredits.push("Survey of India");
  $("credits-short-text").textContent = shortCredits.join(" | ");
  $("credits-toggle").addEventListener("click", () => {
    const open = mapsEl.classList.toggle("credits-open");
    $("credits-toggle").setAttribute("aria-expanded", String(open));
  });
  today.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
  today.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  // Controls are moved into #maps so the clipped top map never covers them
  mapsEl.appendChild(today.getContainer().querySelector(".maplibregl-control-container"));

  // Two-way view sync; the flag prevents feedback loops
  let syncing = false;
  function link(a, b) {
    a.on("move", () => {
      if (syncing) return;
      syncing = true;
      b.jumpTo({ center: a.getCenter(), zoom: a.getZoom(), bearing: 0, pitch: 0 });
      syncing = false;
    });
  }
  link(today, past);
  link(past, today);

  // Fit to the archive bounds (unless the URL sets a view) and restrict panning to them
  archive.getHeader().then((h) => {
    const pad = 0.6;
    const bounds = [[h.minLon - pad, h.minLat - pad], [h.maxLon + pad, h.maxLat + pad]];
    today.setMaxBounds(bounds);
    past.setMaxBounds(bounds);
    if (!location.hash) today.fitBounds([[h.minLon, h.minLat], [h.maxLon, h.maxLat]], { padding: 40, animate: false });
  }).catch((e) => console.warn("Could not read PMTiles header", e));

  today.on("error", (e) => console.warn("today map:", e.error || e));
  past.on("error", (e) => console.warn("1967 map:", e.error || e));

  // ---------- swipe / fade ----------
  const handle = $("swipe-handle"), line = $("swipe-line");
  const fadeCtl = $("fade-control"), fadeRange = $("fade-range");
  let pos = 0.5, mode = "swipe", dragging = false;

  function applyCompare() {
    const top = past.getContainer();
    if (mode === "swipe") {
      top.style.clipPath = `inset(0 ${(1 - pos) * 100}% 0 0)`;
      top.style.opacity = 1;
      line.style.left = handle.style.left = pos * 100 + "%";
    } else {
      top.style.clipPath = "none";
      top.style.opacity = fadeRange.value / 100;
    }
    line.hidden = handle.hidden = mode !== "swipe";
    fadeCtl.hidden = mode !== "fade";
  }
  function setMode(m) {
    mode = m;
    $("mode-swipe").classList.toggle("active", m === "swipe");
    $("mode-fade").classList.toggle("active", m === "fade");
    $("mode-swipe").setAttribute("aria-pressed", m === "swipe");
    $("mode-fade").setAttribute("aria-pressed", m === "fade");
    applyCompare();
  }
  $("mode-swipe").addEventListener("click", () => setMode("swipe"));
  $("mode-fade").addEventListener("click", () => setMode("fade"));
  fadeRange.addEventListener("input", applyCompare);

  handle.addEventListener("pointerdown", (e) => { dragging = true; handle.setPointerCapture(e.pointerId); });
  handle.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const r = mapsEl.getBoundingClientRect();
    pos = Math.min(0.98, Math.max(0.02, (e.clientX - r.left) / r.width));
    applyCompare();
  });
  handle.addEventListener("pointerup", () => { dragging = false; });
  handle.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -0.05, ArrowRight: 0.05 }[e.key];
    if (step) { pos = Math.min(0.98, Math.max(0.02, pos + step)); applyCompare(); e.preventDefault(); }
    if (e.key === "Home") { pos = 0.02; applyCompare(); }
    if (e.key === "End") { pos = 0.98; applyCompare(); }
  });
  applyCompare();

  // ---------- overlays (added to both maps) ----------
  // Load promises instead of map.loaded(), which is false while tiles are still loading
  const both = (fn) => [todayReady, pastReady].forEach((p) => p.then(fn));

  if (C.DISTRICTS) {
    both((m) => {
      m.addSource("districts", { type: "geojson", data: C.DATA_BASE + "/" + C.DISTRICTS });
      m.addLayer({ id: "districts", type: "line", source: "districts", paint: { "line-color": "#FFFFFF", "line-opacity": 0.6, "line-width": 1.5, "line-dasharray": [4, 3] } });
    });
  }



  // ---------- stories ----------
  const list = $("stories");
  const panel = $("panel");
  let current = -1;
  const pins = [];
  STORIES.forEach((s, i) => {
    const li = document.createElement("li");
    li.innerHTML = `<button type="button"><span class="num">${i + 1}</span>
      <span><span class="title">${esc(s.title)}</span><span class="text">${esc(s.text)}</span></span></button>`;
    li.querySelector("button").addEventListener("click", () => {
      // Phone: tapping the current story toggles its full text
      const reopen = i === current && !panel.classList.contains("expanded");
      selectStory(i);
      panel.classList.toggle("expanded", reopen);
    });
    list.appendChild(li);
    [today, past].forEach((m) => {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "story-pin";
      el.setAttribute("aria-label", `Story ${i + 1}: ${s.title}`);
      // MapLibre positions markers via transform on el; the rotated pin shape needs an inner element
      el.innerHTML = `<span class="pin-shape"><span>${i + 1}</span></span>`;
      el.addEventListener("click", (ev) => { ev.stopPropagation(); selectStory(i); });
      new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat(s.center).addTo(m);
      pins.push({ el, i });
    });
  });

  function selectStory(i) {
    if (!STORIES.length) return;
    current = (i + STORIES.length) % STORIES.length;
    list.querySelectorAll("button").forEach((b, j) => b.setAttribute("aria-current", j === current));
    pins.forEach((p) => p.el.classList.toggle("active", p.i === current));
    panel.classList.remove("expanded");
    updateCount();
    const s = STORIES[current];
    today.flyTo({ center: s.center, zoom: s.zoom, essential: true });
  }
  function updateCount() {
    $("story-count").textContent = `STORY ${current + 1} / ${STORIES.length}`;
  }
  $("prev-story").addEventListener("click", () => selectStory(current - 1));
  $("next-story").addEventListener("click", () => selectStory(current + 1));
  if (STORIES.length) {
    list.querySelector("button").setAttribute("aria-current", "true"); // story 1 highlighted, no fly-to
    current = 0;
    pins.forEach((p) => p.el.classList.toggle("active", p.i === 0));
    updateCount();
  }

  // ---------- search (client-side, over places.geojson) ----------
  if (C.PLACES) {
    const box = $("search"), input = $("search-input"), results = $("search-results");
    const toggle = $("search-toggle");
    let places = [], shown = [], active = -1;
    box.hidden = false;
    toggle.hidden = false;
    // Phone: the search box opens from the top-bar icon
    const setOpen = (open) => {
      box.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", String(open));
      if (open) input.focus();
    };
    toggle.addEventListener("click", () => setOpen(!box.classList.contains("open")));
    fetch(C.DATA_BASE + "/" + C.PLACES).then((r) => r.json()).then((g) => {
      addPlaceLabels(g);
      places = g.features
        .filter((f) => f.properties && f.properties.name && f.geometry && f.geometry.type === "Point")
        .map((f) => ({ name: f.properties.name, key: (f.properties.name + " " + (f.properties.name_local || "")).toLowerCase(), at: f.geometry.coordinates }));
    }).catch((e) => console.warn("places:", e));

    const close = () => { results.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
    const go = (p) => { input.value = p.name; close(); setOpen(false); input.blur(); today.flyTo({ center: p.at, zoom: 14, essential: true }); };
    const render = () => {
      results.innerHTML = "";
      shown.forEach((p, i) => {
        const li = document.createElement("li");
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", i === active);
        li.textContent = p.name;
        li.addEventListener("mousedown", (e) => { e.preventDefault(); go(p); });
        results.appendChild(li);
      });
      results.hidden = !shown.length;
      input.setAttribute("aria-expanded", String(!!shown.length));
    };
    input.addEventListener("input", () => {
      const q = input.value.trim().toLowerCase();
      active = -1;
      if (q.length < 2) { shown = []; render(); return; }
      const starts = places.filter((p) => p.key.startsWith(q));
      const contains = places.filter((p) => !p.key.startsWith(q) && p.key.includes(q));
      shown = starts.concat(contains).slice(0, 8);
      render();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" && shown.length) { active = (active + 1) % shown.length; render(); e.preventDefault(); }
      else if (e.key === "ArrowUp" && shown.length) { active = (active - 1 + shown.length) % shown.length; render(); e.preventDefault(); }
      else if (e.key === "Enter" && shown.length) { go(shown[Math.max(active, 0)]); }
      else if (e.key === "Escape") { close(); if (box.classList.contains("open")) { setOpen(false); toggle.focus(); } }
    });
    input.addEventListener("blur", close);
  }

  // Place labels from the search gazetteer; rank-based filter by zoom
  function addPlaceLabels(g) {
    both((m) => {
      m.addSource("places", { type: "geojson", data: g });
      m.addLayer({
        id: "labels", type: "symbol", source: "places",
        filter: ["any",
          ["match", ["get", "place"], ["city", "town"], true, false],
          ["all", ["==", ["get", "place"], "village"], [">=", ["zoom"], 11]],
          [">=", ["zoom"], 13]],
        layout: {
          "text-field": ["get", "name"],
          "text-font": ["Noto Sans Medium"],
          "text-size": ["match", ["get", "place"], "city", 16, "town", 14, 12],
          "text-padding": 4,
          "symbol-sort-key": ["match", ["get", "place"], "city", 0, "town", 1, "village", 2, 3]
        },
        paint: { "text-color": "#FFFFFF", "text-halo-color": "rgba(0,0,0,0.85)", "text-halo-width": 1.5 }
      });
    });
  }

  // ---------- helpers ----------
  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function notice(msg) {
    const d = document.createElement("div");
    d.textContent = msg;
    d.style.cssText = "position:absolute;left:50%;top:70px;transform:translateX(-50%);z-index:20;background:#5c1f1f;color:#fff;padding:10px 14px;border-radius:10px;font-size:14px;max-width:90%";
    mapsEl.appendChild(d);
  }
})();
