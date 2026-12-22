// STAGE playground frontend. Plain DOM: all external text (PR titles, repo names) is inserted
// with textContent via h(), never as HTML. UI strings come from i18n.js; pipeline data (query
// ids, filter ids, regexes, reason codes) is shown as-is, in English.
"use strict";

let CONFIG = null;
let LANG = "en";
const LAST = { search: null, repos: null }; // last responses, re-rendered on language change

// ---------- i18n & theme ----------
function t(key, vars = {}) {
  const s = (I18N[LANG] && I18N[LANG][key]) ?? I18N.en[key] ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : `{${k}}`));
}
// Trusted static markup from i18n.js only (keys ending in _html).
function th(key) {
  const span = document.createElement("span");
  span.innerHTML = t(key);
  return span;
}

function applyStaticTexts() {
  document.documentElement.lang = LANG;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    if (key.endsWith("_html")) el.innerHTML = t(key);
    else el.textContent = t(key);
  });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  updateThemeButton();
}

function setLang(lang) {
  LANG = I18N[lang] ? lang : "en";
  localStorage.setItem("stage-lang", LANG);
  $("#lang").value = LANG;
  applyStaticTexts();
  if (LAST.search) renderSearch($("#search-out"), LAST.search);
  if (LAST.repos) renderRepos($("#repos-out"), LAST.repos);
  if ($("#tab-snapshot").classList.contains("active")) loadSnapshots();
}

function updateThemeButton() {
  const dark = document.documentElement.dataset.theme === "dark";
  const b = $("#theme");
  b.textContent = dark ? "☀" : "☾";
  b.title = t(dark ? "theme_to_light" : "theme_to_dark");
  b.setAttribute("aria-label", b.title);
}
function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("stage-theme", next);
  updateThemeButton();
}

// ---------- helpers ----------
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const $ = (sel) => document.querySelector(sel);
const locale = () => ({ en: "en-US", it: "it-IT", fr: "fr-FR" })[LANG];
const fmt = (n) => (n === null || n === undefined ? "—" : Number(n).toLocaleString(locale()));
const lines = (s) => s.split("\n").map((x) => x.trim()).filter(Boolean);
const isoDay = (d) => d.toISOString().slice(0, 10);

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data);
    throw new Error(`${res.status}: ${detail}`);
  }
  return data;
}

function table(headers, rows) {
  return h("table", {},
    h("thead", {}, h("tr", {}, headers.map(([key, cls]) => h("th", { class: cls }, key ? t(key) : "")))),
    h("tbody", {}, rows));
}
function stat(key, value) {
  return h("div", { class: "stat" }, h("div", { class: "label" }, t(key)), h("div", { class: "value" }, value));
}
function rawBlock(key, obj) {
  return h("details", {}, h("summary", {}, t(key)),
    h("pre", {}, typeof obj === "string" ? obj : JSON.stringify(obj, null, 2)));
}
function showError(target, err) {
  target.replaceChildren(h("div", { class: "error" }, String(err.message || err)));
}
async function busy(button, fn) {
  if (button) button.disabled = true;
  try { await fn(); } finally { if (button) button.disabled = false; }
}

// ---------- tabs & rate ----------
const TABS = ["how", "search", "repos", "snapshot"];
function showTab(name) {
  if (!TABS.includes(name)) name = "how";
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
  if (name === "snapshot") loadSnapshots();
}
document.querySelectorAll(".tab").forEach((x) => x.addEventListener("click", () => showTab(x.dataset.tab)));

async function refreshRate() {
  try {
    const r = await api("/api/rate");
    $("#rate").textContent = `search ${r.search.remaining} · graphql ${r.graphql.remaining} · core ${r.core.remaining}`;
    $("#rate").title = `${t("rate_title")}\nsearch ${r.search.remaining}/${r.search.limit} (reset ${r.search.reset})\n` +
      `graphql ${r.graphql.remaining}/${r.graphql.limit} (reset ${r.graphql.reset})\ncore ${r.core.remaining}/${r.core.limit} (reset ${r.core.reset})`;
  } catch (e) {
    $("#rate").textContent = `rate limit: ${e.message}`;
  }
}
$("#rate").addEventListener("click", refreshRate);

// ---------- 1 · search ----------
function fillRule(queryId) {
  const q = CONFIG.queries.find((x) => x.id === queryId);
  const rule = CONFIG.title_rules[queryId] || { include_all: [], exclude_any: [] };
  $("#s-terms").value = q ? q.terms : "";
  $("#s-include").value = rule.include_all.join("\n");
  $("#s-exclude").value = rule.exclude_any.join("\n");
}

$("#s-query").addEventListener("change", (e) => fillRule(e.target.value));
$("#s-reset").addEventListener("click", () => fillRule($("#s-query").value));

$("#search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const out = $("#search-out");
  busy(e.submitter, async () => {
    try {
      LAST.search = await api("/api/search", {
        terms: $("#s-terms").value,
        since: $("#s-since").value,
        until: $("#s-until").value,
        page: Number($("#s-page").value),
        per_page: Number($("#s-per-page").value),
        include_all: lines($("#s-include").value),
        exclude_any: lines($("#s-exclude").value),
      });
      renderSearch(out, LAST.search);
      refreshRate();
    } catch (err) { showError(out, err); }
  });
});

function why(item) {
  if (item.passed) return t("why_pass");
  const key = item.reason.startsWith("excluded") ? "why_excluded" : "why_missing";
  return [t(key), " ", h("code", {}, item.pattern)];
}

function renderSearch(out, r) {
  const repos = [...new Set(r.items.filter((i) => i.passed).map((i) => i.repo))];
  out.replaceChildren(
    h("div", { class: "callout" }, t("req_sent"),
      h("code", {}, `${r.request.method} ${r.request.endpoint}?q=${r.request.params.q}`),
      t("req_page", { page: r.request.params.page, per_page: r.request.params.per_page })),
    h("div", { class: "stats" },
      stat("st_total", fmt(r.total_count)),
      stat("st_on_page", fmt(r.items.length)),
      stat("st_passing", `${fmt(r.passed)} / ${fmt(r.items.length)}`),
      stat("st_repos_passing", fmt(repos.length))),
    r.over_cap ? h("div", { class: "callout" }, t("over_cap")) : null,
    r.incomplete_results ? h("div", { class: "error" }, t("incomplete")) : null,
    repos.length ? h("div", { class: "actions" },
      h("button", { class: "ghost", type: "button", onclick: () => sendToRepos(repos) },
        t("btn_to_repos", { n: Math.min(repos.length, 25) }))) : null,
    table(
      [["th_outcome"], ["th_pr_title"], ["th_repo"], ["th_state"], ["th_created"], ["th_why"]],
      r.items.map((i) => h("tr", { class: i.passed ? "pass" : "fail" },
        h("td", {}, h("span", { class: `chip ${i.passed ? "ok" : "ko"}` }, t(i.passed ? "chip_pass" : "chip_reject"))),
        h("td", {}, h("a", { href: i.url, target: "_blank", rel: "noopener" }, i.title)),
        h("td", { class: "mono" }, i.repo),
        h("td", {}, i.merged ? "merged" : i.state),
        h("td", { class: "mono" }, i.created_at.slice(0, 10)),
        h("td", { class: "muted" }, h("span", { class: "mono" }, i.reason), " — ", why(i))))),
    rawBlock("raw_github", r.raw));
}

function sendToRepos(names) {
  $("#r-names").value = names.slice(0, 25).join("\n");
  showTab("repos");
  $("#repos-form").requestSubmit();
}

// ---------- 2 · repos ----------
$("#repos-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const out = $("#repos-out");
  busy(e.submitter || $("#repos-form button[type=submit]"), async () => {
    try {
      const body = { names: lines($("#r-names").value) };
      if ($("#r-ref").value) body.reference_date = $("#r-ref").value;
      LAST.repos = await api("/api/repos", body);
      renderRepos(out, LAST.repos);
      refreshRate();
    } catch (err) { showError(out, err); }
  });
});

function langShare(langs) {
  const total = Object.values(langs || {}).reduce((a, b) => a + b, 0);
  if (!total) return "—";
  const js = Object.entries(langs).filter(([k]) => ["typescript", "javascript"].includes(k.toLowerCase()))
    .reduce((a, [, v]) => a + v, 0);
  return `${Math.round((100 * js) / total)}%`;
}

function renderRepos(out, r) {
  const eligible = r.repos.filter((x) => !x.excluded_by).length;
  out.replaceChildren(
    h("div", { class: "callout" }, t("req_sent"), h("code", {}, `${r.request.method} ${r.request.endpoint}`),
      t("req_cost", { cost: r.cost ? r.cost.cost : "?", date: r.reference_date })),
    h("div", { class: "stats" }, stat("st_requested", fmt(r.repos.length)), stat("st_eligible", fmt(eligible))),
    table(
      [["th_repo"], ["th_stars", "num"], ["th_tsjs", "num"], ["th_last_push"], ["th_license"], ["th_head"], ["th_filters"], ["th_excluded_by"]],
      r.repos.map(({ metadata: m, checks, excluded_by }) => h("tr", { class: excluded_by ? "fail" : "pass" },
        h("td", {}, m.found ? h("a", { href: m.url, target: "_blank", rel: "noopener" }, m.name_with_owner) : h("span", { class: "mono" }, m.queried_name),
          m.found && m.name_with_owner.toLowerCase() !== m.queried_name.toLowerCase()
            ? h("div", { class: "muted" }, t("renamed", { name: m.queried_name })) : null),
        h("td", { class: "num" }, fmt(m.stars)),
        h("td", { class: "num" }, langShare(m.languages)),
        h("td", { class: "mono" }, m.pushed_at ? m.pushed_at.slice(0, 10) : "—"),
        h("td", {}, m.license_spdx || "—"),
        h("td", { class: "mono" }, m.head_sha ? m.head_sha.slice(0, 8) : "—"),
        h("td", {}, checks.map((c) => h("span", { class: `chip ${c.passed ? "ok" : "ko"}`, title: c.type }, c.id))),
        h("td", {}, excluded_by ? h("span", { class: "chip ko" }, excluded_by) : h("span", { class: "chip ok" }, t("chip_eligible")))))),
    rawBlock("raw_graphql", r.request.query),
    rawBlock("raw_github", r.raw));
}

// ---------- 3 · snapshot ----------
async function loadSnapshots() {
  const sel = $("#snap-select");
  try {
    const list = await api("/api/snapshots");
    const current = sel.value;
    sel.replaceChildren(...list.map((s) => h("option", { value: s.snapshot_id },
      t("snap_option", { id: s.snapshot_id, n: fmt(s.eligible_repositories) }))));
    if (!list.length) {
      $("#snap-out").replaceChildren(h("div", { class: "callout" }, th("snap_none_html")));
      return;
    }
    sel.value = list.some((s) => s.snapshot_id === current) ? current : list[0].snapshot_id;
    renderSnapshot(sel.value);
  } catch (err) { showError($("#snap-out"), err); }
}
$("#snap-select").addEventListener("change", (e) => renderSnapshot(e.target.value));

async function renderSnapshot(id) {
  const out = $("#snap-out");
  try {
    const s = await api(`/api/snapshots/${encodeURIComponent(id)}`);
    const repoSteps = s.funnel.filter((f) => f.unit === "repo");
    const max = Math.max(...repoSteps.map((f) => Number(f.remaining)), 1);
    out.replaceChildren(
      h("div", { class: "stats" },
        stat("st_run", s.meta.discovery_run_id),
        stat("st_ref", s.meta.reference_date),
        stat("st_eligible_repos", fmt(s.meta.eligible_repositories)),
        stat("st_code", s.meta.code_version)),
      h("h2", {}, t("h_funnel")),
      table([["", "num"], ["th_step"], ["th_unit"], ["th_remaining", "num"], [""]],
        s.funnel.map((f) => h("tr", {},
          h("td", { class: "num" }, f.order), h("td", { class: "mono" }, f.step), h("td", { class: "mono" }, f.unit),
          h("td", { class: "num" }, fmt(f.remaining)),
          h("td", { class: "bar-cell" }, f.unit === "repo"
            ? h("div", { class: "bar", style: `width:${(100 * Number(f.remaining)) / max}%` }) : null)))),
      h("h2", {}, t("h_per_query")),
      table([["th_query"], ["th_prs_found", "num"], ["th_prs_pass", "num"], ["th_pct_pass", "num"], ["th_candidates", "num"], ["th_eligible", "num"]],
        s.queries.map((q) => h("tr", {},
          h("td", { class: "mono" }, q.query_id), h("td", { class: "num" }, fmt(q.pr_hits)), h("td", { class: "num" }, fmt(q.pr_pass)),
          h("td", { class: "num" }, q.pr_hits > 0 ? `${Math.round((100 * q.pr_pass) / q.pr_hits)}%` : "—"),
          h("td", { class: "num" }, fmt(q.repos_pass)), h("td", { class: "num" }, fmt(q.repos_eligible))))),
      h("h2", {}, t("h_eligible", { n: fmt(s.eligible.length) })),
      table([["th_repo"], ["th_stars", "num"], ["th_prs", "num"], ["th_queries"], ["th_owner"], ["th_license"], ["th_evidence"]],
        s.eligible.map((e) => h("tr", {},
          h("td", {}, h("a", { href: e.url, target: "_blank", rel: "noopener" }, e.full_name)),
          h("td", { class: "num" }, fmt(e.stars)), h("td", { class: "num" }, fmt(e.prs)),
          h("td", { class: "mono" }, e.queries.join(", ")), h("td", {}, e.owner_type || "—"), h("td", {}, e.license || "—"),
          h("td", {}, e.evidence ? h("a", { href: e.evidence, target: "_blank", rel: "noopener" }, "PR") : "—")))),
      h("h2", {}, t("h_exclusions")),
      table([["th_filter"], ["th_excluded", "num"]],
        Object.entries(s.excluded_by_filter).map(([k, v]) => h("tr", {}, h("td", { class: "mono" }, k), h("td", { class: "num" }, fmt(v))))),
      rawBlock("raw_title_reasons", s.title_reasons),
      rawBlock("raw_snapshot_meta", s.meta));
  } catch (err) { showError(out, err); }
}

// ---------- boot ----------
(async function boot() {
  $("#theme").addEventListener("click", toggleTheme);
  $("#lang").addEventListener("change", (e) => setLang(e.target.value));
  setLang(new URLSearchParams(location.search).get("lang") || localStorage.getItem("stage-lang") || "en");
  $("#rate").textContent = t("rate_loading");
  try {
    CONFIG = await api("/api/config");
    $("#s-query").replaceChildren(...CONFIG.queries.map((q) => h("option", { value: q.id }, q.id)));
    fillRule(CONFIG.queries[0].id);
    const today = new Date();
    $("#s-until").value = isoDay(today);
    $("#s-since").value = isoDay(new Date(today.getTime() - 180 * 864e5));
    $("#r-ref").value = isoDay(today);
  } catch (err) {
    document.querySelector("main").prepend(h("div", { class: "error" }, t("err_config", { msg: err.message })));
  }
  showTab(location.hash.slice(1));
  refreshRate();
})();
