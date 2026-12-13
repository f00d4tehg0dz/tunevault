"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

async function api(path, opts = {}) {
  const headers = { "X-Tunevault": "1", ...(opts.headers || {}) };
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, { ...opts, headers });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new Error((data && data.detail) || res.statusText);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function fmtTime(sec) {
  if (!sec) return "";
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function showMsg(node, text, kind = "") {
  node.hidden = !text;
  node.textContent = text || "";
  node.className = `msg ${node.classList.contains("inline") ? "inline " : ""}${kind}`;
}

/* ---------------------------------------------------------------- tabs */
function openTab(name) {
  $$(".tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach(t => t.classList.toggle("active", t.id === `tab-${name}`));
  if (name === "library") loadLibrary();
  if (name === "jobs") loadJobs();
  if (name === "settings") loadSettings();
  if (name === "organize") loadOrganize();
  history.replaceState(null, "", `#${name}`);
}
$$(".tabs button").forEach(b => b.addEventListener("click", () => openTab(b.dataset.tab)));
window.addEventListener("hashchange", () => openTab(location.hash.slice(1) || "download"));

/* -------------------------------------------------------------- status */
let status = null;

async function loadStatus() {
  try { status = await api("/api/status"); } catch { return; }
  const chips = $("#status-chips");
  chips.replaceChildren();
  const chip = (label, state, title) => chips.append(el("span", { class: `chip ${state}`, title }, label));
  chip("ffmpeg", status.ffmpeg ? "ok" : "warn", status.ffmpeg || "ffmpeg not found on PATH");
  const c = status.cookies || {};
  chip("YouTube", c.youtube ? "ok" : "no", c.youtube ? "Signed in" : "Not signed in, public links only");
  chip("Spotify", c.spotify || status.spotify_api ? "ok" : "no",
       c.spotify ? "Signed in with cookie" : status.spotify_api ? "Official API configured" : "Not signed in, public links only");
  chip(`${status.archived} songs`, "", status.output_dir);

  const signedIn = { youtube: !!c.youtube, spotify: !!(c.spotify || status.spotify_api) };
  $$(".sources input").forEach(input => {
    const ok = signedIn[input.dataset.needs];
    input.closest("label").classList.toggle("disabled", !ok);
    input.closest("label").title = ok ? "" : "Needs sign-in (Settings)";
  });
  $("#library-hint").hidden = signedIn.youtube && signedIn.spotify;
}

/* ------------------------------------------------------------ download */
function collectTargets() {
  const links = $("#links").value.split(/\s+/).map(s => s.trim()).filter(Boolean);
  const picked = $$(".sources input:checked").map(i => i.value);
  const takeout = $("#takeout").value.trim();
  return [...links, ...picked, ...(takeout ? [`takeout:${takeout}`] : [])];
}

function collectOverrides() {
  const o = {};
  if ($("#opt-format").value) o.format = $("#opt-format").value;
  if ($("#opt-bitrate").value) o.bitrate = $("#opt-bitrate").value;
  if ($("#opt-history").value !== "") o.history_limit = Number($("#opt-history").value);
  if ($("#opt-folders").checked) o.playlist_folders = true;
  if ($("#opt-allvideos").checked) o.all_videos = true;
  if ($("#opt-videoaudio").checked) o.keep_video_audio = true;
  if ($("#opt-naming").value) o.naming = $("#opt-naming").value;
  if ($("#opt-musicbrainz").checked) o.musicbrainz = true;
  if ($("#opt-savecover").checked) o.save_cover = true;
  if ($("#opt-delay").value !== "") o.delay = Number($("#opt-delay").value);
  return o;
}

async function startJob(body) {
  const msg = $("#download-msg");
  try {
    const job = await api("/api/jobs", { method: "POST", json: { overrides: collectOverrides(), ...body } });
    showMsg(msg, "");
    selectedJob = job.id;
    openTab("jobs");
  } catch (e) {
    showMsg(msg, e.message, "error");
  }
}

$("#btn-download").addEventListener("click", () => {
  const targets = collectTargets();
  if (!targets.length) return showMsg($("#download-msg"), "Add a link or pick something from your libraries.", "error");
  startJob({ targets });
});
$("#btn-dry").addEventListener("click", () => {
  const targets = collectTargets();
  if (!targets.length) return showMsg($("#download-msg"), "Add a link or pick something from your libraries.", "error");
  startJob({ targets, dry_run: true });
});
$("#btn-sync").addEventListener("click", () => startJob({ sync: true }));

$("#btn-preview").addEventListener("click", async () => {
  const targets = collectTargets();
  const out = $("#preview");
  const msg = $("#download-msg");
  if (!targets.length) return showMsg(msg, "Add a link or pick something from your libraries.", "error");
  out.replaceChildren();
  showMsg(msg, `Reading ${targets.length === 1 ? targets[0] : `${targets.length} targets`}...`);
  const btn = $("#btn-preview");
  btn.disabled = true;
  try {
    for (const target of targets) {
      try {
        const cols = await api("/api/preview", { method: "POST", json: { target, overrides: collectOverrides() } });
        cols.forEach(col => out.append(renderCollection(col)));
      } catch (e) {
        out.append(el("div", { class: "msg error" }, `${target}: ${e.message}`));
      }
    }
    showMsg(msg, "");
  } finally {
    btn.disabled = false;
  }
});

function renderCollection(col) {
  const have = col.tracks.filter(t => t.have).length;
  const body = el("tbody", {}, col.tracks.map((t, i) => el("tr", {},
    el("td", { class: "num" }, i + 1),
    el("td", {}, t.artist),
    el("td", {}, t.title),
    el("td", { class: "dim" }, t.album || ""),
    el("td", { class: "len" }, fmtTime(t.duration)),
    el("td", {}, t.have ? el("span", { class: "have" }, "have it") : ""),
  )));
  return el("div", { class: "card" },
    el("div", { class: "collection-head" },
      el("h2", {}, col.name),
      el("span", { class: "count" }, `${col.tracks.length} tracks, ${have} already downloaded`)),
    el("table", { class: "tracks" },
      el("thead", {}, el("tr", {}, ["#", "Artist", "Title", "Album", "Length", ""].map(h => el("th", {}, h)))),
      body));
}

/* ---------------------------------------------------------------- jobs */
let selectedJob = null;
let eventSource = null;
const ICONS = { downloaded: "+", exists: "=", planned: ">", "no-match": "?", failed: "!", cancelled: "-", deferred: "~",
                move: ">", ok: "=", conflict: "!", error: "!" };
const LABELS = { downloaded: "downloaded", exists: "already had", planned: "would download",
                 "no-match": "not found", failed: "failed", cancelled: "cancelled", deferred: "saved for retry",
                 move: "renamed", ok: "already named right", conflict: "name clash", error: "error",
                 matched: "matched on MusicBrainz" };

function label(job, key) {
  if (key === "move" && job.dry_run) return "to rename";
  return LABELS[key] || key;
}

function jobTitle(job) {
  if (job.kind === "organize") {
    const folder = job.targets[0].split(/[\\/]/).filter(Boolean).pop();
    return (job.dry_run ? "Organize preview: " : "Organize: ") + folder;
  }
  const first = job.targets[0] || "";
  const more = job.targets.length > 1 ? ` +${job.targets.length - 1}` : "";
  return (job.dry_run ? "Dry run: " : "") + first + more;
}

async function loadJobs() {
  let jobs;
  try { jobs = await api("/api/jobs"); } catch { return; }
  const list = $("#job-list");
  list.replaceChildren();
  if (!jobs.length) list.append(el("li", { class: "empty" }, "No jobs yet."));
  for (const job of jobs) {
    const done = Object.entries(job.counts).map(([k, v]) => `${v} ${label(job, k)}`).join(", ");
    list.append(el("li", {
      class: `job ${job.id === selectedJob ? "selected" : ""}`,
      onclick: () => { selectedJob = job.id; loadJobs(); showJob(job.id); },
    },
      el("span", { class: "job-title", title: job.targets.join("\n") }, jobTitle(job)),
      el("span", { class: `state ${job.status}` }, job.status),
      el("span", { class: "job-sub" }, done || new Date(job.created * 1000).toLocaleTimeString())));
  }
  const active = jobs.filter(j => j.status === "running" || j.status === "queued").length;
  const badge = $("#jobs-badge");
  badge.hidden = !active;
  badge.textContent = active;
  if (selectedJob && $("#job-detail").dataset.job !== String(selectedJob)) showJob(selectedJob);
}

async function showJob(id) {
  if (eventSource) { eventSource.close(); eventSource = null; }
  const box = $("#job-detail");
  box.dataset.job = id;
  const job = await api(`/api/jobs/${id}`);
  const counts = el("div", { class: "counts" });
  const progressBar = el("div");
  const progressLabel = el("div", { class: "hint" });
  const log = el("div", { class: "log" });
  const cancel = el("button", {
    class: "danger", onclick: async () => { await api(`/api/jobs/${id}/cancel`, { method: "POST" }); },
  }, "Cancel");
  const state = el("span", { class: `state ${job.status}` }, job.status);
  box.replaceChildren(
    el("div", { class: "row" }, el("h2", {}, jobTitle(job)), el("span", { class: "spacer" }), state, cancel),
    el("div", { class: "hint" }, job.targets.join("  ")),
    counts, el("div", { class: "progress" }, progressBar), progressLabel, log);

  const tally = {};
  let colTotal = 0, colDone = 0;

  function renderCounts() {
    counts.replaceChildren(...Object.entries(tally).map(([k, v]) =>
      el("div", {}, el("b", {}, v), label(job, k))));
  }

  function apply(ev) {
    if (ev.type === "collection") {
      colTotal = ev.total; colDone = 0;
      log.append(el("div", { class: "col" }, ev.total ? `${ev.name} (${ev.total})` : ev.name));
      progressLabel.textContent = ev.name;
    } else if (ev.type === "track") {
      tally[ev.status] = (tally[ev.status] || 0) + 1;
      colDone += 1;
      progressBar.style.width = colTotal ? `${(100 * colDone) / colTotal}%` : "0";
      if (ev.status !== "exists") {
        log.append(el("div", { class: `line st-${ev.status}` },
          el("span", { class: "icon" }, ICONS[ev.status] || "*"),
          el("span", {}, `${ev.artist} - ${ev.title}`),
          ev.detail && ev.status !== "planned" ? el("span", { class: "detail" }, ev.detail) : null));
      }
      renderCounts();
    } else if (ev.type === "file") {
      tally[ev.status] = (tally[ev.status] || 0) + 1;
      if (ev.matched) tally.matched = (tally.matched || 0) + 1;
      progressLabel.textContent = `${Object.values(tally).reduce((a, b) => a + b, 0) - (tally.matched || 0)} files checked`;
      if (ev.status !== "ok" || ev.matched) {
        log.append(el("div", { class: `line st-${ev.status}` },
          el("span", { class: "icon" }, ICONS[ev.status] || "*"),
          el("span", {}, ev.src),
          ev.status !== "ok" ? el("span", { class: "arrow" }, "to") : null,
          ev.status !== "ok" ? el("span", {}, ev.dest) : null,
          ev.matched ? el("span", { class: "mb" }, "MusicBrainz") : null,
          ev.note ? el("span", { class: "detail" }, ev.note) : null));
      }
      renderCounts();
    } else if (ev.type === "notice") {
      log.append(el("div", { class: "line notice" }, el("span", { class: "icon" }, "~"), ev.message));
    } else if (ev.type === "error") {
      log.append(el("div", { class: "line err" }, el("span", { class: "icon" }, "!"), ev.message));
    } else if (ev.type === "end") {
      state.textContent = ev.status;
      state.className = `state ${ev.status}`;
      cancel.hidden = true;
      progressLabel.textContent = ev.status === "done" ? "Finished" : ev.status;
      (ev.errors || []).forEach(e => log.append(el("div", { class: "line err" }, el("span", { class: "icon" }, "!"), e)));
      loadJobs(); loadStatus();
    }
    log.scrollTop = log.scrollHeight;
  }

  job.events.forEach(apply);
  cancel.hidden = !["running", "queued"].includes(job.status);
  if (cancel.hidden) return;
  const last = job.events.length ? job.events[job.events.length - 1].n : -1;
  eventSource = new EventSource(`/api/jobs/${id}/events?after=${last}`);
  eventSource.onmessage = e => apply(JSON.parse(e.data));
  eventSource.onerror = () => { if (eventSource) eventSource.close(); };
}

/* ------------------------------------------------------------- library */
let searchTimer = null;
$("#lib-search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadLibrary, 250);
});

async function loadLibrary() {
  const q = $("#lib-search").value.trim();
  const rows = await api(`/api/library?q=${encodeURIComponent(q)}`);
  const body = $("#lib-rows");
  body.replaceChildren();
  if (!rows.length) body.append(el("tr", {}, el("td", { colspan: 5, class: "dim" }, q ? "No matches." : "Nothing downloaded yet.")));
  for (const r of rows) {
    const play = r.exists ? el("button", {
      class: "small", title: "Play",
      onclick: () => {
        const p = $("#player");
        p.hidden = false;
        p.src = `/api/library/file?key=${encodeURIComponent(r.key)}`;
        p.play();
      },
    }, "Play") : el("span", { class: "dim", title: "File was moved or deleted" }, "missing");
    body.append(el("tr", {},
      el("td", {}, play), el("td", {}, r.artist || ""), el("td", {}, r.title || ""),
      el("td", { class: "dim" }, r.name), el("td", { class: "dim" }, new Date(r.added_at * 1000).toLocaleDateString())));
  }
  const retry = await api("/api/retry");
  const rbody = $("#retry-rows");
  rbody.replaceChildren();
  $("#btn-retry").disabled = $("#btn-retry-clear").disabled = !retry.length;
  if (!retry.length) rbody.append(el("tr", {}, el("td", { colspan: 4, class: "dim" }, "Nothing waiting.")));
  retry.forEach(r => rbody.append(el("tr", {},
    el("td", {}, r.track), el("td", { class: "dim" }, r.playlist || ""),
    el("td", { class: "dim" }, String(r.tries)), el("td", { class: "dim" }, r.detail || LABELS[r.status] || r.status))));
  const failed = await api("/api/failed");
  const fbody = $("#failed-rows");
  fbody.replaceChildren();
  if (!failed.length) fbody.append(el("tr", {}, el("td", { colspan: 3, class: "dim" }, "Nothing failed.")));
  failed.forEach(f => fbody.append(el("tr", {},
    el("td", {}, LABELS[f.status] || f.status), el("td", {}, f.track), el("td", { class: "dim" }, f.detail))));
}

$("#btn-retry").addEventListener("click", async () => {
  try {
    const job = await api("/api/jobs", { method: "POST", json: { targets: ["retry"], overrides: {} } });
    selectedJob = job.id;
    openTab("jobs");
  } catch (e) {
    showMsg($("#retry-msg"), e.message, "error");
  }
});
$("#btn-retry-clear").addEventListener("click", async () => {
  if (!confirm("Forget every song on the retry list?")) return;
  await api("/api/retry", { method: "DELETE" });
  loadLibrary();
});

/* -------------------------------------------------------------- naming */
let presets = null;

async function loadPresets() {
  if (presets) return presets;
  presets = (await api("/api/naming")).presets;
  for (const select of $$(".naming-select")) {
    select.replaceChildren(el("option", { value: "" }, select.dataset.default));
    for (const [name, tpl] of Object.entries(presets)) select.append(el("option", { value: name }, `${name}: ${tpl}`));
    if (select.id === "org-naming") select.append(el("option", { value: "custom" }, "Custom template..."));
  }
  $("#naming-presets").replaceChildren(...Object.entries(presets).map(([n, t]) => el("option", { value: n }, t)));
  return presets;
}

async function showExample(template, node) {
  if (!template) { node.textContent = ""; return; }
  const r = await api(`/api/naming?template=${encodeURIComponent(template)}`);
  node.classList.toggle("error", !!r.error);
  node.textContent = r.error || r.examples.join("\n");
}

/* ------------------------------------------------------------ organize */
function orgTemplate() {
  const v = $("#org-naming").value;
  return v === "custom" ? $("#org-custom").value.trim() : v;
}

async function loadOrganize() {
  await loadPresets();
  if (!status) await loadStatus();
  if (status && !$("#org-folder").value) $("#org-folder").placeholder = status.output_dir;
  const s = await api("/api/settings");
  $("#org-musicbrainz").checked ||= !!s.musicbrainz;
  showExample(orgTemplate() || s.filename, $("#org-example"));
}

$("#org-naming").addEventListener("change", () => {
  $("#org-custom-wrap").hidden = $("#org-naming").value !== "custom";
  loadOrganize();
});
$("#org-custom").addEventListener("input", () => showExample(orgTemplate(), $("#org-example")));

async function startOrganize(apply) {
  const msg = $("#org-msg");
  if (apply && !confirm("Rename and retag the files in this folder now? Run a preview first if you haven't.")) return;
  try {
    const job = await api("/api/organize", { method: "POST", json: {
      folder: $("#org-folder").value.trim() || null,
      naming: orgTemplate() || null,
      musicbrainz: $("#org-musicbrainz").checked,
      covers: $("#org-covers").checked,
      save_cover: $("#org-savecover").checked,
      apply,
    } });
    showMsg(msg, "");
    selectedJob = job.id;
    openTab("jobs");
  } catch (e) {
    showMsg(msg, e.message, "error");
  }
}
$("#btn-org-preview").addEventListener("click", () => startOrganize(false));
$("#btn-org-apply").addEventListener("click", () => startOrganize(true));

/* ------------------------------------------------------------ settings */
const form = $("#settings-form");

async function loadSettings() {
  await loadPresets();
  const s = await api("/api/settings");
  for (const input of form.elements) {
    if (!input.name || !(input.name in s)) continue;
    const v = s[input.name];
    if (input.type === "checkbox") input.checked = !!v;
    else if (input.name === "sync") input.value = (v || []).join("\n");
    else input.value = v ?? "";
  }
  await loadStatus();
  const c = status && status.cookies;
  const cs = $("#cookie-state");
  if (c && c.error) cs.textContent = `Cookie file problem: ${c.error}`;
  else if (c && c.path) cs.textContent = `Using ${c.path}. YouTube: ${c.youtube ? "signed in" : "no"}. Spotify: ${c.spotify ? "signed in" : "no"}.`;
  else if (c && c.browser) cs.textContent = `Reading YouTube cookies from ${c.browser}.`;
  else cs.textContent = "No cookies yet, so only public links work.";
  $("#config-path").textContent = status ? `Settings file: ${status.config_path}` : "";
  showExample($("#set-filename").value, $("#set-example"));
}
$("#set-filename").addEventListener("input", () => showExample($("#set-filename").value.trim(), $("#set-example")));

form.addEventListener("submit", async e => {
  e.preventDefault();
  const body = {};
  for (const input of form.elements) {
    if (!input.name) continue;
    if (input.type === "checkbox") body[input.name] = input.checked;
    else if (input.name === "sync") body.sync = input.value.split("\n").map(s => s.trim()).filter(Boolean);
    else if (input.type === "number") body[input.name] = input.value === "" ? null : Number(input.value);
    else body[input.name] = input.value.trim();
  }
  const msg = $("#settings-msg");
  try {
    await api("/api/settings", { method: "PUT", json: body });
    showMsg(msg, "Saved", "ok");
    loadSettings();
  } catch (err) {
    showMsg(msg, err.message, "error");
  }
});

$("#btn-cookie-upload").addEventListener("click", async () => {
  const file = $("#cookie-file").files[0];
  const msg = $("#settings-msg");
  if (!file) return showMsg(msg, "Choose a cookies.txt file first.", "error");
  const data = new FormData();
  data.append("file", file);
  try {
    await api("/api/cookies", { method: "POST", body: data });
    $("#cookie-file").value = "";
    showMsg(msg, "Cookies saved", "ok");
    loadSettings();
  } catch (err) {
    showMsg(msg, err.message, "error");
  }
});

$("#btn-cookie-remove").addEventListener("click", async () => {
  if (!confirm("Forget the saved cookies? Private playlists and history will stop working until you add them again.")) return;
  await api("/api/cookies", { method: "DELETE" });
  loadSettings();
});

/* ---------------------------------------------------------------- boot */
loadStatus();
loadPresets();
setInterval(() => { if ($("#tab-jobs").classList.contains("active")) loadJobs(); }, 4000);
openTab(location.hash.slice(1) || "download");
