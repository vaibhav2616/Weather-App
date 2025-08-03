const state = {
  units: "celsius",
  activeLocation: null,
  favorites: [],
  forecast: null,
};

const el = {
  unitToggle: document.getElementById("unit-toggle"),
  searchForm: document.getElementById("search-form"),
  cityQuery: document.getElementById("city-query"),
  searchSubmit: document.getElementById("search-submit"),
  searchResults: document.getElementById("search-results"),
  statusText: document.getElementById("status-text"),
  demoFallbackBtn: document.getElementById("demo-fallback-btn"),
  heroLocation: document.getElementById("hero-heading"),
  heroMeta: document.getElementById("hero-meta"),
  heroTemp: document.getElementById("hero-temp"),
  heroCond: document.getElementById("hero-cond"),
  heroIcon: document.getElementById("hero-icon"),
  pinBtn: document.getElementById("pin-btn"),
  metricFeels: document.getElementById("metric-feels"),
  metricHumidity: document.getElementById("metric-humidity"),
  metricWind: document.getElementById("metric-wind"),
  metricUv: document.getElementById("metric-uv"),
  cacheBadge: document.getElementById("cache-badge"),
  sparklineWrap: document.getElementById("sparkline-wrap"),
  sparklineCaption: document.getElementById("sparkline-caption"),
  dailyList: document.getElementById("daily-list"),
  favoritesList: document.getElementById("favorites-list"),
};

// Centralized polite live region for deferred error/status announcements
const announcer = document.createElement("div");
announcer.setAttribute("aria-live", "polite");
announcer.className = "visually-hidden";
document.body.append(announcer);
let announceTimer = null;

function announce(text) {
  clearTimeout(announceTimer);
  announcer.textContent = "";
  announceTimer = setTimeout(() => {
    announcer.textContent = text;
  }, 150);
}

// Sync aria-invalid & aria-describedby with :user-invalid without premature warnings
function syncFieldAria(field, shouldAnnounce = false) {
  const errorId = field.dataset.error;
  const invalid = field.matches(":user-invalid") || field.classList.contains("user-invalid-fallback");
  field.setAttribute("aria-invalid", invalid ? "true" : "false");

  if (errorId) {
    const ids = (field.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter((id) => id && id !== errorId);
    if (invalid) ids.push(errorId);
    if (ids.length) field.setAttribute("aria-describedby", ids.join(" "));
    else field.removeAttribute("aria-describedby");

    if (invalid && shouldAnnounce) {
      const errNode = document.getElementById(errorId);
      if (errNode) announce(errNode.textContent.trim());
    }
  }
}

el.cityQuery.setAttribute("aria-invalid", "false");
el.cityQuery.addEventListener("blur", () => {
  if (!el.cityQuery.checkValidity()) el.cityQuery.classList.add("user-invalid-fallback");
  syncFieldAria(el.cityQuery, true);
});
el.cityQuery.addEventListener("input", () => {
  if (el.cityQuery.checkValidity()) el.cityQuery.classList.remove("user-invalid-fallback");
  syncFieldAria(el.cityQuery, false);
});
el.cityQuery.addEventListener("invalid", () => {
  el.cityQuery.classList.add("user-invalid-fallback");
  syncFieldAria(el.cityQuery, false);
});

async function apiJson(url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => d.msg).join(", ")
      : data.detail || `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data;
}

function unitSymbol() {
  return state.units === "fahrenheit" ? "°F" : "°C";
}

function buildStaticWeatherIcon(iconKey, label) {
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("width", "52");
  svg.setAttribute("height", "52");
  svg.setAttribute("viewBox", "0 0 48 48");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", label || "Weather icon");

  const makeCircle = (cx, cy, r, fill) => {
    const c = document.createElementNS(svgNS, "circle");
    c.setAttribute("cx", String(cx));
    c.setAttribute("cy", String(cy));
    c.setAttribute("r", String(r));
    c.setAttribute("fill", fill);
    return c;
  };

  const makeCloud = (fill) => {
    const p = document.createElementNS(svgNS, "path");
    p.setAttribute("d", "M14 34h21a7 7 0 0 0 1-14 10 10 0 0 0-19-2A8 8 0 0 0 14 34z");
    p.setAttribute("fill", fill);
    return p;
  };

  if (iconKey === "sun") {
    svg.appendChild(makeCircle(24, 24, 11, "#f59e0b"));
  } else if (iconKey === "partly_cloudy") {
    svg.appendChild(makeCircle(15, 16, 7, "#f59e0b"));
    svg.appendChild(makeCloud("#60a5fa"));
  } else if (iconKey === "rain" || iconKey === "storm") {
    svg.appendChild(makeCloud("#64748b"));
    for (const x of [17, 24, 31]) {
      const drop = document.createElementNS(svgNS, "line");
      drop.setAttribute("x1", String(x));
      drop.setAttribute("y1", "36");
      drop.setAttribute("x2", String(x - 2));
      drop.setAttribute("y2", "43");
      drop.setAttribute("stroke", iconKey === "storm" ? "#f59e0b" : "#38bdf8");
      drop.setAttribute("stroke-width", "2.5");
      drop.setAttribute("stroke-linecap", "round");
      svg.appendChild(drop);
    }
  } else {
    svg.appendChild(makeCloud("#94a3b8"));
  }
  return svg;
}

function renderSparkline(hourly) {
  el.sparklineWrap.innerHTML = "";
  const valid = (hourly || []).filter((h) => Number.isFinite(Number(h.temperature)));
  if (valid.length === 0) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "Hourly forecast unavailable.";
    el.sparklineWrap.appendChild(p);
    return;
  }

  // Sample every 3 hours (up to 8 points) for clean spacing
  const sampled = valid.filter((_, idx) => idx % 3 === 0).slice(0, 8);
  const temps = sampled.map((item) => Number(item.temperature));
  const minT = Math.min(...temps);
  const maxT = Math.max(...temps);
  const isFlat = maxT === minT;
  const span = isFlat ? 2 : maxT - minT;

  const w = 560;
  const h = 136;
  const padX = 34;
  const padTop = 26;
  const padBot = 30;

  const pts = sampled.map((item, idx) => {
    const x =
      sampled.length === 1
        ? w / 2
        : padX + (idx * (w - padX * 2)) / (sampled.length - 1);
    const ratio = isFlat ? 0.5 : (Number(item.temperature) - minT) / span;
    const y = padTop + (1 - ratio) * (h - padTop - padBot);
    const label = String(item.time || "").slice(11, 16) || `${idx * 3}:00`;
    return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)), temp: Number(item.temperature), label };
  });

  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "24-hour temperature curve");
  svg.style.display = "block";
  svg.style.width = "100%";
  svg.style.minWidth = "420px";

  const poly = document.createElementNS(svgNS, "polyline");
  poly.setAttribute("fill", "none");
  poly.setAttribute("stroke", "var(--accent)");
  poly.setAttribute("stroke-width", "3");
  poly.setAttribute("stroke-linecap", "round");
  poly.setAttribute("stroke-linejoin", "round");
  poly.setAttribute("points", pts.map((p) => `${p.x},${p.y}`).join(" "));
  svg.appendChild(poly);

  for (const p of pts) {
    const dot = document.createElementNS(svgNS, "circle");
    dot.setAttribute("cx", String(p.x));
    dot.setAttribute("cy", String(p.y));
    dot.setAttribute("r", "4");
    dot.setAttribute("fill", "var(--accent)");
    svg.appendChild(dot);

    const tLabel = document.createElementNS(svgNS, "text");
    tLabel.setAttribute("x", String(p.x));
    tLabel.setAttribute("y", String(p.y - 9));
    tLabel.setAttribute("text-anchor", "middle");
    tLabel.setAttribute("font-size", "12");
    tLabel.setAttribute("fill", "var(--text)");
    tLabel.textContent = `${Math.round(p.temp)}°`;
    svg.appendChild(tLabel);

    const xLabel = document.createElementNS(svgNS, "text");
    xLabel.setAttribute("x", String(p.x));
    xLabel.setAttribute("y", String(h - 6));
    xLabel.setAttribute("text-anchor", "middle");
    xLabel.setAttribute("font-size", "12");
    xLabel.setAttribute("fill", "var(--muted)");
    xLabel.textContent = p.label;
    svg.appendChild(xLabel);
  }

  el.sparklineWrap.appendChild(svg);
  el.sparklineCaption.textContent = `24-hour range: ${minT.toFixed(1)}${unitSymbol()} to ${maxT.toFixed(1)}${unitSymbol()}.`;
}

function renderDaily(daily) {
  el.dailyList.innerHTML = "";
  if (!daily || daily.length === 0) return;

  const weekMin = Math.min(...daily.map((d) => Number(d.temp_min)));
  const weekMax = Math.max(...daily.map((d) => Number(d.temp_max)));
  const totalSpan = Math.max(weekMax - weekMin, 1);

  for (const day of daily) {
    const row = document.createElement("div");
    row.className = "daily-row";

    const dateEl = document.createElement("strong");
    dateEl.textContent = day.date;

    const condEl = document.createElement("span");
    condEl.className = "hint";
    condEl.textContent = day.condition;

    const loEl = document.createElement("span");
    loEl.className = "hint";
    loEl.textContent = `${Math.round(day.temp_min)}°`;

    const track = document.createElement("div");
    track.className = "range-track";
    const bar = document.createElement("div");
    bar.className = "range-bar";
    bar.style.left = `${((Number(day.temp_min) - weekMin) / totalSpan) * 100}%`;
    bar.style.width = `${Math.max(((Number(day.temp_max) - Number(day.temp_min)) / totalSpan) * 100, 10)}%`;
    track.appendChild(bar);

    const hiEl = document.createElement("strong");
    hiEl.textContent = `${Math.round(day.temp_max)}°`;

    row.append(dateEl, condEl, loEl, track, hiEl);
    el.dailyList.appendChild(row);
  }
}

function renderForecast(data) {
  state.forecast = data;
  const loc = state.activeLocation;
  const placeLabel = loc.country ? `${loc.name}, ${loc.country}` : loc.name;
  el.heroLocation.textContent = placeLabel;
  el.heroMeta.textContent = `lat ${Number(loc.lat).toFixed(3)}, lon ${Number(loc.lon).toFixed(3)} • ${data.timezone}`;
  el.heroTemp.textContent = `${data.current.temperature}${unitSymbol()}`;
  el.heroCond.textContent = data.current.condition;

  el.heroIcon.innerHTML = "";
  el.heroIcon.appendChild(buildStaticWeatherIcon(data.current.icon, data.current.condition));

  el.metricFeels.textContent = `${data.current.feels_like}${unitSymbol()}`;
  el.metricHumidity.textContent = `${data.current.humidity}%`;
  el.metricWind.textContent = `${data.current.wind_kmh} km/h`;
  el.metricUv.textContent = String(data.current.uv_index);
  el.cacheBadge.textContent = data.cached ? "Cache Hit" : "Live API";

  renderSparkline(data.hourly);
  renderDaily(data.daily);
  updatePinButtonState();
}

