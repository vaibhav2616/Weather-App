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

