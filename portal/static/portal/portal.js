/* Customs portal - small progressive-enhancement helpers. Pages work without JS
   except HS suggestions and charts, which degrade to plain forms/tables. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || ($("input[name=csrfmiddlewaretoken]") || {}).value || "";

  // Match the React app's persisted Catppuccin Frappe / Latte theme toggle.
  const themeToggle = $("#theme-toggle");
  const applyTheme = (value) => {
    const theme = value === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", theme);
    if (!themeToggle) return;
    themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
    const target = theme === "dark" ? "light" : "dark";
    const label = target === "light" ? "Light mode" : "Dark mode";
    themeToggle.setAttribute("aria-label", `Switch to ${label.toLowerCase()}`);
    themeToggle.setAttribute("title", `Switch to ${label.toLowerCase()}`);
    $(".theme-toggle-label", themeToggle).textContent = label;
  };
  try { applyTheme(localStorage.getItem("theme") || "dark"); } catch (e) { applyTheme("dark"); }
  themeToggle?.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("theme", next); } catch (e) { /* Theme remains active for this page. */ }
  });
  window.addEventListener("storage", (event) => {
    if (event.key === "theme") applyTheme(event.newValue);
  });

  // Collapsible desktop rail and mobile drawer.
  const sidebarToggle = $(".sidebar-toggle");
  const mobileNav = window.matchMedia("(max-width: 900px)");
  if (sidebarToggle) {
    const setToggleLabel = (label, expanded) => {
      sidebarToggle.setAttribute("aria-label", label);
      sidebarToggle.setAttribute("title", label);
      sidebarToggle.setAttribute("aria-expanded", String(expanded));
    };
    if (!mobileNav.matches) {
      try {
        if (localStorage.getItem("customs-sidebar-collapsed") === "true") {
          document.body.classList.add("sidebar-collapsed");
          setToggleLabel("Expand navigation", false);
        }
      } catch (e) { /* Storage may be disabled; keep the expanded default. */ }
    } else setToggleLabel("Open navigation", false);
    sidebarToggle.addEventListener("click", () => {
      if (mobileNav.matches) {
        const open = document.body.classList.toggle("nav-open");
        setToggleLabel(open ? "Close navigation" : "Open navigation", open);
      } else {
        const collapsed = document.body.classList.toggle("sidebar-collapsed");
        setToggleLabel(collapsed ? "Expand navigation" : "Collapse navigation", !collapsed);
        try { localStorage.setItem("customs-sidebar-collapsed", String(collapsed)); } catch (e) { /* Optional preference. */ }
      }
    });
    $("#primary-sidebar")?.querySelectorAll("nav a").forEach((link) => link.addEventListener("click", () => {
      if (mobileNav.matches) {
        document.body.classList.remove("nav-open");
        setToggleLabel("Open navigation", false);
      }
    }));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mobileNav.matches && document.body.classList.contains("nav-open")) {
        document.body.classList.remove("nav-open");
        setToggleLabel("Open navigation", false);
        sidebarToggle.focus();
      }
    });
  }

  // confirmation dialog for sensitive actions: <form data-confirm="Message">
  $$("form[data-confirm]").forEach((f) => {
    f.addEventListener("submit", (e) => {
      if (f.dataset.confirmed) return;
      e.preventDefault();
      const dlg = $("#confirm-dialog");
      if (!dlg || !dlg.showModal) { if (window.confirm(f.dataset.confirm)) { f.dataset.confirmed = 1; f.submit(); } return; }
      $("#confirm-text").textContent = f.dataset.confirm;
      dlg.showModal();
      $("#confirm-yes").onclick = () => { f.dataset.confirmed = 1; dlg.close(); f.submit(); };
    });
  });

  // show a loading state on submit and block double-submits
  $$("form").forEach((f) => f.addEventListener("submit", (e) => {
    if (e.defaultPrevented) return;
    $$("button[type=submit]", f).forEach((b) => { setTimeout(() => { b.disabled = true; }, 0); });
    f.classList.add("loading");
  }));

  // toggle dependent fields: <input data-toggle="#id">
  $$("[data-toggle]").forEach((c) => {
    const t = $(c.dataset.toggle); if (!t) return;
    const sync = () => { t.hidden = !c.checked; };
    c.addEventListener("change", sync); sync();
  });

  // Charts use one vivid, non-green palette (with a single parrot-green accent).
  $$("canvas[data-chart]").forEach((cv) => {
    if (!window.Chart) { cv.replaceWith(Object.assign(document.createElement("p"), { className: "muted small", textContent: "Chart library unavailable - data is shown in the tables." })); return; }
    const cfg = JSON.parse($("#" + cv.dataset.chart).textContent);
    const css = getComputedStyle(document.documentElement);
    const pal = ["#8B5CF6", "#FF6B6B", "#28C7E8", "#A4F13B", "#F4A62A", "#E879F9", "#4F83FF", "#FF8A5B"];
    const type = cv.dataset.type || "bar";
    const ctx = cv.getContext("2d");
    const rgba = (hex, alpha) => {
      const n = parseInt(hex.slice(1), 16);
      return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
    };
    const gradient = (hex) => {
      const g = ctx.createLinearGradient(0, 0, 0, cv.parentElement?.clientHeight || 280);
      g.addColorStop(0, rgba(hex, .92)); g.addColorStop(1, rgba(hex, .24));
      return g;
    };
    const source = cfg.datasets || [{ label: cv.dataset.label || "", data: cfg.data }];
    const datasets = source.map((d, i) => {
      const color = pal[i % pal.length];
      const categoryColors = (d.data || []).map((_, j) => pal[j % pal.length]);
      if (type === "doughnut") return {
        ...d, backgroundColor: pal, borderColor: css.getPropertyValue("--surface").trim(),
        borderWidth: 4, hoverOffset: 10, spacing: 3,
      };
      if (type === "line") return {
        ...d, backgroundColor: gradient(color), borderColor: color, borderWidth: 3,
        pointBackgroundColor: color, pointBorderColor: css.getPropertyValue("--surface").trim(),
        pointBorderWidth: 2, pointRadius: 3, pointHoverRadius: 6, tension: .38, fill: true,
      };
      return {
        ...d, backgroundColor: source.length === 1 ? categoryColors.map((c) => gradient(c)) : gradient(color),
        borderColor: source.length === 1 ? categoryColors : color, borderWidth: 0,
        borderRadius: 8, borderSkipped: false, maxBarThickness: 30,
      };
    });
    window.customsCharts = window.customsCharts || {};
    window.customsCharts[cv.dataset.chart] = new Chart(cv, { type, data: { labels: cfg.labels, datasets }, options: {
      responsive: true, maintainAspectRatio: false, cutout: type === "doughnut" ? "68%" : undefined,
      animation: { duration: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 850, easing: "easeOutQuart" },
      interaction: { intersect: false, mode: type === "doughnut" ? "nearest" : "index" },
      plugins: {
        legend: { display: type === "doughnut" || datasets.length > 1, position: "bottom",
          labels: { color: css.getPropertyValue("--text").trim(), usePointStyle: true, pointStyle: "circle", padding: 18, boxWidth: 8, boxHeight: 8 } },
        tooltip: { backgroundColor: "rgba(15, 23, 42, .94)", titleColor: "#fff", bodyColor: "#E7ECF5",
          borderColor: "rgba(255,255,255,.12)", borderWidth: 1, cornerRadius: 10, padding: 12, displayColors: true, boxPadding: 5 },
      },
      scales: type === "doughnut" ? {} : {
        x: { stacked: cv.dataset.stacked === "1", border: { display: false },
          grid: { display: false }, ticks: { color: css.getPropertyValue("--muted").trim(), maxRotation: 0, autoSkip: true } },
        y: { stacked: cv.dataset.stacked === "1", beginAtZero: true, border: { display: false },
          grid: { color: css.getPropertyValue("--chart-grid").trim(), borderDash: [4, 5], drawTicks: false },
          ticks: { color: css.getPropertyValue("--muted").trim(), precision: 0, padding: 10 } },
      },
    } });
  });

  // HS-code suggestions on the filing form
  const form = $("#filing-form");
  if (form) {
    const url = form.dataset.suggestUrl, searchUrl = form.dataset.searchUrl;
    const timers = new WeakMap();
    const hdr = { "Content-Type": "application/json", "X-CSRFToken": csrf() };
    const fill = (row, code) => { $("[data-f=hs]", row).value = code; updateDuty(row); };
    const updateDuty = async (row) => {
      const code = $("[data-f=hs]", row).value, val = $("[data-f=value]", row).value, out = $("[data-f=duty]", row);
      if (!code || !val || !out) return;
      try {
        const r = await fetch(`${form.dataset.dutyUrl}?hs_code=${encodeURIComponent(code)}&value=${encodeURIComponent(val)}`);
        if (r.ok) { const d = await r.json(); out.textContent = `Indicative duty INR ${Number(d.duty).toLocaleString("en-IN")} + IGST INR ${Number(d.igst).toLocaleString("en-IN")} (the officer's assessment is the official figure)`; }
      } catch (e) { /* optional */ }
    };
    const suggest = async (row) => {
      const box = $("[data-f=suggestions]", row), text = $("[data-f=desc]", row).value.trim();
      if (text.length < 3) { box.innerHTML = ""; return; }
      box.setAttribute("aria-busy", "true");
      try {
        const r = await fetch(url, { method: "POST", headers: hdr, body: JSON.stringify({ description: text }), credentials: "same-origin" });
        const d = await r.json();
        box.innerHTML = "";
        const note = document.createElement("p"); note.className = "small muted"; note.textContent = d.note || ""; box.appendChild(note);
        const wrap = document.createElement("div"); wrap.className = "suggest";
        (d.suggestions || []).filter((s, i) => i === 0 || s.confidence == null || s.confidence >= 0.02).forEach((s) => {
          const b = document.createElement("button"); b.type = "button";
          const conf = s.confidence == null ? "keyword match" : Math.round(s.confidence * 100) + "% confidence" + (s.low_confidence ? " (low)" : "");
          b.innerHTML = ""; const l = document.createElement("span"); l.textContent = `${s.hs_code} - ${s.description}`;
          const r2 = document.createElement("span"); r2.className = "muted small nowrap"; r2.textContent = conf + (s.is_restricted ? " - restricted" : "");
          b.append(l, r2); b.addEventListener("click", () => fill(row, s.hs_code)); wrap.appendChild(b);
        });
        if (wrap.children.length) box.appendChild(wrap);
      } catch (e) { box.textContent = "Suggestions are unavailable right now - enter the HS code manually."; }
      box.removeAttribute("aria-busy");
    };
    const wire = (row) => {
      $("[data-f=desc]", row).addEventListener("input", () => { clearTimeout(timers.get(row)); timers.set(row, setTimeout(() => suggest(row), 450)); });
      $("[data-f=hs]", row).addEventListener("change", () => updateDuty(row));
      $("[data-f=value]", row).addEventListener("change", () => updateDuty(row));
    };
    $$(".line-row", form).forEach(wire);
    const search = $("#tariff-search");
    if (search) search.addEventListener("input", async () => {
      const out = $("#tariff-results"); const q = search.value.trim(); if (q.length < 2) { out.innerHTML = ""; return; }
      const r = await fetch(`${searchUrl}?q=${encodeURIComponent(q)}`); const d = await r.json();
      out.innerHTML = ""; d.results.forEach((h) => { const li = document.createElement("li"); li.textContent = `${h.hs_code} - ${h.description} (duty ${h.duty_rate_percent}%, IGST ${h.igst_rate_percent}%${h.is_restricted ? ", restricted" : ""})`; out.appendChild(li); });
    });
    const add = $("#add-line");
    if (add) add.addEventListener("click", () => {
      const total = $("#id_lines-TOTAL_FORMS"), tpl = $("#line-template").innerHTML.replace(/__prefix__/g, total.value);
      const holder = document.createElement("div"); holder.innerHTML = tpl; const row = holder.firstElementChild;
      $("#line-rows").appendChild(row); total.value = parseInt(total.value, 10) + 1; wire(row);
    });
  }
})();
