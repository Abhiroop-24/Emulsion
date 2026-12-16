/* RetroCam phone gallery. Plain JS, no build step, no network beyond the camera. */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const h = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const icon = (id) => `<svg><use href="#i-${id}"/></svg>`;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const S = {
    photos: [], byId: new Map(), state: null, version: null,
    filter: "all", selecting: false, selected: new Set(),
    tab: "photos", seen: null, tiles: new Map(),
    viewer: null, timer: 0, shooting: false, expectShotUntil: 0, ignorePop: 0,
  };

  // closing an overlay from a button pops its history entry; ignore that popstate
  function popOwnEntry(key) {
    if (history.state && history.state[key]) { S.ignorePop++; history.back(); }
  }

  // ------------------------------------------------------------------ api

  async function api(path, opts = {}) {
    const init = { credentials: "same-origin", cache: "no-store", ...opts };
    if (opts.json !== undefined) {
      init.method = init.method || "POST";
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.json);
    }
    const r = await fetch(path, init);
    if (r.status === 403) { location.reload(); throw new Error("locked"); }
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }

  // ------------------------------------------------------------------ formatting

  function parseAt(s) {
    const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)/.exec(s || "");
    return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : new Date(NaN);
  }
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  function dayLabel(d) {
    if (isNaN(d)) return "Unknown date";
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const dd = new Date(d); dd.setHours(0, 0, 0, 0);
    const diff = Math.round((today - dd) / 864e5);
    if (diff === 0) return "Today";
    if (diff === 1) return "Yesterday";
    const base = `${WD[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]}`;
    return d.getFullYear() === today.getFullYear() ? base : `${base} ${d.getFullYear()}`;
  }
  const hhmm = (d) => isNaN(d) ? "" : `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const whenLabel = (d) => isNaN(d) ? "" : `${dayLabel(d)} · ${hhmm(d)}`;
  function kb(bytes) {
    if (!bytes && bytes !== 0) return "—";
    return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.round(bytes / 1024)} KB`;
  }
  function shutter(us) {
    if (!us) return "—";
    if (us >= 400000) return `${(us / 1e6).toFixed(1)} s`;
    return `1/${Math.round(1e6 / us)}`;
  }
  const gb = (mb) => mb >= 10240 ? `${Math.round(mb / 1024)} GB` : `${(mb / 1024).toFixed(1)} GB`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

  // ------------------------------------------------------------------ toast

  let toastT = 0;
  function toast(msg, ms = 2200) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("is-on");
    clearTimeout(toastT);
    toastT = setTimeout(() => t.classList.remove("is-on"), ms);
  }

  // ------------------------------------------------------------------ data

  async function loadPhotos() {
    const data = await api("/api/photos");
    const fresh = [];
    S.photos = data.photos;
    S.byId = new Map(S.photos.map((p) => [p.id, p]));
    if (S.seen === null) {
      S.seen = new Set(S.photos.map((p) => p.id));
    } else {
      for (const p of S.photos) if (!S.seen.has(p.id)) { S.seen.add(p.id); fresh.push(p.id); }
    }
    for (const id of Array.from(S.tiles.keys())) if (!S.byId.has(id)) S.tiles.delete(id);
    applyState(data.state);
    renderPhotos(fresh);
    if (fresh.length) onNewPhotos(fresh);
  }

  function applyState(st) {
    S.state = st;
    S.version = st.version;
    $("#liveDot").classList.add("is-ok");
    renderHeader();
    if (S.tab === "camera") renderCards();
    renderRemoteMeta();
  }

  let polling = false;
  async function poll() {
    if (polling) return;
    polling = true;
    try {
      const st = await api("/api/state");
      if (st.version !== S.version) await loadPhotos();
      else applyState(st);
    } catch (e) {
      $("#liveDot").classList.remove("is-ok");
      $("#photosSub").textContent = "Camera not reachable. Same Wi-Fi?";
    } finally {
      polling = false;
    }
  }
  function schedulePoll() {
    const fast = Date.now() < S.expectShotUntil || S.photos.some((p) => p.developing);
    const ms = document.hidden ? 15000 : fast ? 1000 : 3000;
    setTimeout(async () => { await poll(); schedulePoll(); }, ms);
  }

  function onNewPhotos(ids) {
    const p = S.byId.get(ids[0]);
    updateLastShot(true);
    if (S.tab !== "remote") toast(ids.length === 1 ? `New photo · ${p ? p.lookLabel : ""}` : `${ids.length} new photos`);
  }

  // ------------------------------------------------------------------ header + filters

  function renderHeader() {
    const st = S.state; if (!st) return;
    const sync = st.sync || {};
    const total = st.photos;
    const pending = (sync.pending || 0) + (sync.uploading || 0) + (sync.failed || 0);
    const chip = $("#syncChip");
    chip.classList.toggle("is-busy", pending > 0 && !(st.camera && st.camera.offline));
    let ic = "cloud-ok", txt = "On Drive";
    if (st.camera && st.camera.syncEnabled === false) { ic = "cloud"; txt = "Sync off"; }
    else if (pending > 0) { ic = "cloud-up"; txt = st.camera && st.camera.offline ? `Offline · ${pending}` : `Uploading ${pending}`; }
    else if (!total) { ic = "cloud"; txt = "Drive"; }
    chip.innerHTML = `${icon(ic)}<span>${txt}</span>`;
    const shown = filtered().length;
    $("#photosTitle").textContent = S.filter === "fav" ? "Favourites" : S.filter.startsWith("look:") ? (S.photos.find((p) => `look:${p.look}` === S.filter) || {}).lookLabel || "Photos" : "Photos";
    $("#photosSub").innerHTML = S.filter === "all"
      ? `<span class="mono">${total}</span> on the camera · <span class="mono">${gb(st.freeMb)}</span> free`
      : `<span class="mono">${shown}</span> of ${total} photos`;
    renderFilters();
  }

  function renderFilters() {
    const counts = new Map();
    let favs = 0;
    for (const p of S.photos) {
      counts.set(p.look, (counts.get(p.look) || { n: 0, label: p.lookLabel }));
      counts.get(p.look).n++;
      if (p.fav) favs++;
    }
    const items = [["all", "All", S.photos.length, ""], ["fav", "Favourites", favs, icon("heart")]];
    Array.from(counts.entries()).sort((a, b) => b[1].n - a[1].n)
      .forEach(([id, v]) => items.push([`look:${id}`, v.label, v.n, ""]));
    const wrap = $("#filters");
    const key = items.map((i) => i.slice(0, 3).join(":")).join("|") + S.filter;
    if (wrap.dataset.key === key) return;
    wrap.dataset.key = key;
    wrap.innerHTML = "";
    for (const [id, label, n, ic] of items) {
      const b = h("button", "filter" + (S.filter === id ? " is-on" : ""), `${ic}${label}<i>${n}</i>`);
      b.onclick = () => { S.filter = id; renderHeader(); renderPhotos([]); window.scrollTo({ top: 0, behavior: "smooth" }); };
      wrap.appendChild(b);
    }
  }

  function filtered() {
    if (S.filter === "all") return S.photos;
    if (S.filter === "fav") return S.photos.filter((p) => p.fav);
    const look = S.filter.slice(5);
    return S.photos.filter((p) => p.look === look);
  }

  // ------------------------------------------------------------------ grid

  function tileFor(p) {
    let t = S.tiles.get(p.id);
    if (!t) {
      t = h("div", "tile");
      t.dataset.id = p.id;
      const img = h("img");
      img.alt = p.name;
      img.loading = "lazy";
      img.decoding = "async";
      img.onload = () => img.classList.add("is-loaded");
      t.append(img, h("div", "badges"), h("div", "check", icon("check")));
      S.tiles.set(p.id, t);
      bindTile(t);
    }
    const img = t.firstChild;
    const src = `/thumb/${p.id}?v=${p.v}`;
    if (img.getAttribute("src") !== src) { img.classList.remove("is-loaded"); img.src = src; }
    const badges = t.children[1];
    const bkey = `${p.fav}|${p.sync}`;
    if (badges.dataset.k !== bkey) {
      badges.dataset.k = bkey;
      badges.innerHTML = (p.fav ? `<span class="b-fav">${icon("heart")}</span>` : "")
        + (p.sync !== "synced" ? `<span class="b-sync">${icon("cloud-up")}</span>` : "");
    }
    let veil = t.querySelector(".veil");
    if (p.developing && !veil) { veil = h("div", "veil", "Developing"); t.insertBefore(veil, t.children[1]); }
    if (!p.developing && veil) { veil.remove(); t.classList.add("is-fresh"); setTimeout(() => t.classList.remove("is-fresh"), 3000); }
    t.classList.toggle("is-selected", S.selected.has(p.id));
    return t;
  }

  function renderPhotos(fresh) {
    const list = filtered();
    const grid = $("#grid");
    $("#empty").hidden = list.length > 0;
    if (!list.length) {
      $("#empty h2").textContent = S.filter === "fav" ? "No favourites yet" : "No photos yet";
      $("#empty p").textContent = S.filter === "fav" ? "Tap the heart on a photo to keep it here." : "Take one on the camera, or use the remote.";
    }
    const groups = [];
    let cur = null;
    for (const p of list) {
      const d = parseAt(p.at);
      const key = isNaN(d) ? p.day : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
      if (!cur || cur.key !== key) { cur = { key, date: d, items: [] }; groups.push(cur); }
      cur.items.push(p);
    }
    const frag = document.createDocumentFragment();
    for (const g of groups) {
      const sec = h("section", "day");
      const head = h("div", "day-head", `<h3>${dayLabel(g.date)}</h3><span>${g.items.length}</span>`);
      const gr = h("div", "grid");
      for (const p of g.items) gr.appendChild(tileFor(p));
      sec.append(head, gr);
      frag.appendChild(sec);
    }
    grid.replaceChildren(frag);
    for (const id of fresh) {
      const t = S.tiles.get(id);
      if (t && !S.byId.get(id).developing) { t.classList.add("is-fresh"); setTimeout(() => t.classList.remove("is-fresh"), 3000); }
    }
    grid.classList.toggle("is-selecting", S.selecting);
  }

  function bindTile(t) {
    let pressT = 0, moved = false, longFired = false, sx = 0, sy = 0;
    t.addEventListener("pointerdown", (e) => {
      moved = false; longFired = false; sx = e.clientX; sy = e.clientY;
      pressT = setTimeout(() => {
        longFired = true;
        if (!S.selecting) enterSelect();
        toggleSel(+t.dataset.id);
        if (navigator.vibrate) navigator.vibrate(12);
      }, 480);
    });
    t.addEventListener("pointermove", (e) => { if (Math.hypot(e.clientX - sx, e.clientY - sy) > 8) { moved = true; clearTimeout(pressT); } });
    ["pointerup", "pointercancel", "pointerleave"].forEach((ev) => t.addEventListener(ev, () => clearTimeout(pressT)));
    t.addEventListener("click", () => {
      if (moved || longFired) return;
      const id = +t.dataset.id;
      if (S.selecting) toggleSel(id);
      else { const list = filtered(); openViewer(list, list.findIndex((p) => p.id === id)); }
    });
    t.addEventListener("contextmenu", (e) => e.preventDefault());
  }

  // ------------------------------------------------------------------ select mode

  function enterSelect() {
    S.selecting = true; S.selected.clear();
    $("#topbar").hidden = true; $("#selectbar").hidden = false;
    $("#tabbar").hidden = true; $("#actionbar").hidden = false;
    $("#grid").classList.add("is-selecting");
    updateSel();
  }
  function exitSelect() {
    S.selecting = false; S.selected.clear();
    $("#topbar").hidden = false; $("#selectbar").hidden = true;
    $("#tabbar").hidden = false; $("#actionbar").hidden = true;
    $("#grid").classList.remove("is-selecting");
    $$(".tile.is-selected").forEach((t) => t.classList.remove("is-selected"));
  }
  function toggleSel(id) {
    if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id);
    const t = S.tiles.get(id); if (t) t.classList.toggle("is-selected", S.selected.has(id));
    updateSel();
  }
  function updateSel() {
    const n = S.selected.size;
    $("#selCount").textContent = n;
    $$("#actionbar button").forEach((b) => (b.disabled = n === 0));
    const allFav = n > 0 && Array.from(S.selected).every((id) => (S.byId.get(id) || {}).fav);
    $("#selFav span").textContent = allFav ? "Unfavourite" : "Favourite";
    $("#btnSelAll").textContent = n === filtered().length && n > 0 ? "None" : "All";
  }

  $("#btnSelect").onclick = enterSelect;
  $("#btnSelCancel").onclick = exitSelect;
  $("#btnSelAll").onclick = () => {
    const list = filtered();
    if (S.selected.size === list.length) S.selected.clear(); else list.forEach((p) => S.selected.add(p.id));
    list.forEach((p) => { const t = S.tiles.get(p.id); if (t) t.classList.toggle("is-selected", S.selected.has(p.id)); });
    updateSel();
  };
  $("#selDownload").onclick = () => {
    const ids = Array.from(S.selected);
    if (ids.length === 1) download(`/photo/${ids[0]}?dl=1`);
    else { download(`/zip?ids=${ids.join(",")}`); toast(`Packing ${ids.length} photos…`); }
    exitSelect();
  };
  $("#selFav").onclick = async () => {
    const ids = Array.from(S.selected);
    const fav = !ids.every((id) => (S.byId.get(id) || {}).fav);
    await api("/api/favorite", { json: { ids, fav } });
    ids.forEach((id) => { const p = S.byId.get(id); if (p) p.fav = fav; });
    toast(fav ? `Added ${plural(ids.length, "photo")} to Favourites` : "Removed from Favourites");
    exitSelect(); renderHeader(); renderPhotos([]);
    poll();
  };
  $("#selDelete").onclick = () => {
    const ids = Array.from(S.selected);
    confirmDelete(ids, async () => {
      const r = await api("/api/delete", { json: { ids } });
      toast(`Deleted ${plural(r.deleted, "photo")}`);
      exitSelect();
      await loadPhotos();
    });
  };

  function download(url) {
    const a = h("a"); a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
  }

  function confirmDelete(ids, onYes) {
    const unsynced = ids.filter((id) => (S.byId.get(id) || {}).sync !== "synced").length;
    const body = `<h2>Delete ${plural(ids.length, "photo")}?</h2>
      <p>${unsynced ? `<b>${unsynced} ${unsynced === 1 ? "isn't" : "aren't"} on Google Drive yet</b> and will be lost for good.` : "They stay in your Google Drive; this removes them from the camera."}</p>
      <div class="sheet-actions"><button class="btn" data-x>Cancel</button><button class="btn danger" data-yes>Delete</button></div>`;
    openSheet(body, (root) => {
      $("[data-x]", root).onclick = closeSheet;
      $("[data-yes]", root).onclick = async () => { closeSheet(); await onYes(); };
    });
  }

  // ------------------------------------------------------------------ sheets

  function openSheet(html, bind) {
    $("#sheetBody").innerHTML = html;
    $("#scrim").hidden = false; $("#sheet").hidden = false;
    history.pushState({ sheet: 1 }, "");
    if (bind) bind($("#sheetBody"));
  }
  function closeSheet(fromPop) {
    if ($("#sheet").hidden) return;
    $("#scrim").hidden = true; $("#sheet").hidden = true;
    if (fromPop !== true) popOwnEntry("sheet");
  }
  $("#scrim").onclick = closeSheet;

  // ------------------------------------------------------------------ viewer

  function openViewer(list, idx) {
    if (idx < 0) return;
    S.viewer = { list, idx, zoom: 1, tx: 0, ty: 0, compare: false };
    $("#viewer").hidden = false;
    document.body.style.overflow = "hidden";
    history.pushState({ viewer: 1 }, "");
    renderViewer();
  }
  function closeViewer(fromPop) {
    if (!S.viewer) return;
    S.viewer = null;
    $("#viewer").hidden = true;
    $("#viewer").classList.remove("is-chromeless");
    $("#vCompare").hidden = true;
    document.body.style.overflow = "";
    if (fromPop !== true) popOwnEntry("viewer");
  }
  window.addEventListener("popstate", () => {
    if (S.ignorePop > 0) { S.ignorePop--; return; }
    if (!$("#sheet").hidden) { closeSheet(true); return; }
    if (S.viewer) closeViewer(true);
  });

  function slideFor(p) {
    const s = h("div", "slide");
    if (!p) return s;
    const z = h("div", "zoom");
    const img = h("img");
    img.alt = p.name;
    img.src = `/thumb/${p.id}?v=${p.v}`;
    const full = new Image();
    full.onload = () => { img.src = full.src; };
    full.src = `/photo/${p.id}?v=${p.v}`;
    z.appendChild(img);
    s.appendChild(z);
    if (p.developing) s.appendChild(h("div", "veil-big", "Developing…"));
    return s;
  }

  function renderViewer() {
    const V = S.viewer; if (!V) return;
    const p = V.list[V.idx];
    if (!p) { closeViewer(); return; }
    V.zoom = 1; V.tx = 0; V.ty = 0;
    const track = $("#vTrack");
    track.style.transition = "none";
    track.style.transform = "translateX(-100%)";
    track.replaceChildren(slideFor(V.list[V.idx - 1]), slideFor(p), slideFor(V.list[V.idx + 1]));
    $("#vName").textContent = p.name.replace(".jpg", "");
    $("#vWhen").textContent = `${whenLabel(parseAt(p.at))} · ${p.lookLabel}`;
    $("#vFav").classList.toggle("is-on", !!p.fav);
    $("#vFav span").textContent = p.fav ? "Favourited" : "Favourite";
    $("#vCmp").hidden = !p.hasOrig;
    $("#vDel").hidden = !(S.state && S.state.canDelete);
    $("#vShare").hidden = !(window.isSecureContext && navigator.canShare);
    setCompare(false);
  }

  function step(dir) {
    const V = S.viewer; if (!V) return;
    const ni = V.idx + dir;
    const track = $("#vTrack");
    if (ni < 0 || ni >= V.list.length) {
      track.style.transition = "transform .25s var(--ease)";
      track.style.transform = "translateX(-100%)";
      return;
    }
    track.style.transition = "transform .28s var(--ease)";
    track.style.transform = `translateX(${-100 - dir * 100}%)`;
    setTimeout(() => { V.idx = ni; renderViewer(); }, 280);
  }

  // gestures: swipe between photos, tap for chrome, double-tap zoom, drag to pan when zoomed
  (() => {
    const stage = $("#vStage");
    let sx = 0, sy = 0, dx = 0, dy = 0, down = false, lastTap = 0, startT = 0, ptx = 0, pty = 0;
    stage.addEventListener("pointerdown", (e) => {
      if (!S.viewer || S.viewer.compare) return;
      down = true; sx = e.clientX; sy = e.clientY; dx = dy = 0; startT = Date.now();
      ptx = S.viewer.tx; pty = S.viewer.ty;
      stage.setPointerCapture(e.pointerId);
      $("#vTrack").style.transition = "none";
    });
    stage.addEventListener("pointermove", (e) => {
      if (!down || !S.viewer) return;
      dx = e.clientX - sx; dy = e.clientY - sy;
      const V = S.viewer;
      if (V.zoom > 1) {
        V.tx = ptx + dx; V.ty = pty + dy;
        applyZoom();
      } else if (Math.abs(dx) > Math.abs(dy)) {
        $("#vTrack").style.transform = `translateX(calc(-100% + ${dx}px))`;
      } else if (dy > 0) {
        stage.style.transform = `translateY(${dy * 0.6}px)`;
        stage.style.opacity = String(Math.max(.4, 1 - dy / 500));
      }
    });
    const end = (e) => {
      if (!down || !S.viewer) return;
      down = false;
      stage.style.transform = ""; stage.style.opacity = "";
      const V = S.viewer;
      const tap = Math.hypot(dx, dy) < 8 && Date.now() - startT < 300;
      if (tap) {
        const now = Date.now();
        if (now - lastTap < 280) { lastTap = 0; toggleZoom(e); return; }
        lastTap = now;
        setTimeout(() => { if (lastTap && Date.now() - lastTap >= 270) { $("#viewer").classList.toggle("is-chromeless"); lastTap = 0; } }, 290);
        return;
      }
      if (V.zoom > 1) return;
      if (Math.abs(dx) > Math.abs(dy) && Math.abs(dx) > 60) step(dx < 0 ? 1 : -1);
      else if (dy > 120 && Math.abs(dy) > Math.abs(dx)) closeViewer();
      else { $("#vTrack").style.transition = "transform .25s var(--ease)"; $("#vTrack").style.transform = "translateX(-100%)"; }
    };
    stage.addEventListener("pointerup", end);
    stage.addEventListener("pointercancel", end);
    stage.addEventListener("wheel", (e) => { if (!S.viewer || S.viewer.zoom > 1) return; if (Math.abs(e.deltaX) > 30) step(e.deltaX > 0 ? 1 : -1); }, { passive: true });
  })();

  function curImg() { return $("#vTrack").children[1] && $("#vTrack").children[1].querySelector("img"); }
  function applyZoom() {
    const V = S.viewer, img = curImg(); if (!img) return;
    img.style.transition = "none";
    img.style.transform = `translate(${V.tx}px, ${V.ty}px) scale(${V.zoom})`;
  }
  function toggleZoom(e) {
    const V = S.viewer, img = curImg(); if (!img) return;
    img.style.transition = "transform .3s var(--ease)";
    if (V.zoom > 1) { V.zoom = 1; V.tx = V.ty = 0; }
    else {
      V.zoom = 2.5;
      const r = img.getBoundingClientRect();
      V.tx = (r.left + r.width / 2 - e.clientX) * 1.5;
      V.ty = (r.top + r.height / 2 - e.clientY) * 1.5;
    }
    img.style.transform = `translate(${V.tx}px, ${V.ty}px) scale(${V.zoom})`;
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#sheet").hidden) { closeSheet(); return; }
    if (!S.viewer) return;
    if (e.key === "ArrowRight") step(1);
    else if (e.key === "ArrowLeft") step(-1);
    else if (e.key === "Escape") closeViewer();
  });

  $("#vBack").onclick = () => closeViewer();
  $("#vFav").onclick = async () => {
    const p = S.viewer && S.viewer.list[S.viewer.idx]; if (!p) return;
    p.fav = !p.fav;
    $("#vFav").classList.toggle("is-on", p.fav);
    $("#vFav span").textContent = p.fav ? "Favourited" : "Favourite";
    if (navigator.vibrate) navigator.vibrate(8);
    await api(`/api/photo/${p.id}/favorite`, { json: { fav: p.fav } });
    renderHeader(); renderPhotos([]);
  };
  $("#vDl").onclick = () => {
    const p = S.viewer && S.viewer.list[S.viewer.idx]; if (!p) return;
    const opts = [[`/photo/${p.id}?dl=1`, "develop", "With the look", `${p.lookLabel} · ${p.w}×${p.h}`, kb(p.bytes)]];
    if (p.hasOrig) opts.push([`/photo/${p.id}/orig?dl=1`, "compare", "Without the look", "Cleaned, natural colour", ""]);
    if (p.hasRaw) opts.push([`/photo/${p.id}/raw?dl=1`, "camera", "Straight from the sensor", "Unprocessed, before noise cleaning", ""]);
    const html = `<h2>Save to phone</h2><p>${p.name}</p><div class="sheet-list">${opts.map(([u, ic, t, s, sz], i) =>
      `<button class="sheet-item" data-i="${i}">${icon(ic === "develop" ? "film" : ic)}<span><b>${t}</b><small>${s}</small></span><span class="sz">${sz}</span></button>`).join("")}</div>`;
    openSheet(html, (root) => $$("[data-i]", root).forEach((b) => (b.onclick = () => { download(opts[+b.dataset.i][0]); closeSheet(); toast("Saving to Downloads"); })));
  };
  $("#vShare").onclick = async () => {
    const p = S.viewer && S.viewer.list[S.viewer.idx]; if (!p) return;
    try {
      const blob = await (await fetch(`/photo/${p.id}?v=${p.v}`)).blob();
      await navigator.share({ files: [new File([blob], p.name, { type: "image/jpeg" })] });
    } catch (e) { /* cancelled */ }
  };
  $("#vDel").onclick = () => {
    const p = S.viewer && S.viewer.list[S.viewer.idx]; if (!p) return;
    confirmDelete([p.id], async () => {
      await api(`/api/photo/${p.id}/delete`, { method: "POST", json: {} });
      toast("Photo deleted");
      const V = S.viewer;
      V.list = V.list.filter((x) => x.id !== p.id);
      if (!V.list.length) closeViewer(); else { V.idx = Math.min(V.idx, V.list.length - 1); renderViewer(); }
      await loadPhotos();
    });
  };
  $("#vInfo").onclick = async () => {
    const p = S.viewer && S.viewer.list[S.viewer.idx]; if (!p) return;
    let d;
    try { d = await api(`/api/photo/${p.id}`); } catch (e) { return; }
    const ev = d.ev != null ? `${d.ev > 0 ? "+" : ""}${(+d.ev).toFixed(1)}` : "—";
    const syncTxt = { synced: "On Google Drive", pending: "Waiting to upload", uploading: "Uploading…", failed: "Upload failed, will retry", local: "Camera only" }[d.sync] || d.sync;
    const rows = [
      ["Look", `${d.lookLabel}${d.strength != null && d.look !== "none" ? ` · ${Math.round(d.strength * 100)}%` : ""}`],
      ["Taken", whenLabel(parseAt(d.at)) + (d.clockUnsynced ? " (clock not set)" : "")],
      ["Size", `${d.w} × ${d.h} · ${kb(d.bytes)}`],
      ["Google Drive", syncTxt],
      ["Saved in", d.savedSec ? `${(+d.savedSec).toFixed(1)} s${d.finalSec && d.finalSec !== d.savedSec ? ` · look ready in ${(+d.finalSec).toFixed(1)} s` : ""}` : "—"],
      ["Sensor", d.sensor ? d.sensor.toUpperCase() : "—"],
    ];
    const html = `<div class="info-hero"><img src="/thumb/${p.id}?v=${p.v}" alt=""><div><b>${d.name}</b><span>${whenLabel(parseAt(d.at))}</span></div></div>
      <div class="stats">
        <div><span>Shutter</span><b>${shutter(d.exposureUs)}</b></div>
        <div><span>ISO</span><b>${d.iso || "—"}</b></div>
        <div><span>EV</span><b>${ev}</b></div>
        <div><span>White bal.</span><b>${d.colourTempK ? `${d.colourTempK} K` : (d.wb || "—").toUpperCase()}</b></div>
        <div><span>Light</span><b>${d.lux != null ? `${Math.round(d.lux)} lx` : "—"}</b></div>
        <div><span>Flash</span><b>${d.flash ? "Fired" : "Off"}</b></div>
      </div>
      <div class="info-rows">${rows.map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join("")}</div>`;
    openSheet(html);
  };

  // compare slider: original on the left, look on the right
  function setCompare(on) {
    const V = S.viewer; if (!V) return;
    V.compare = on;
    $("#vCmp").classList.toggle("is-on", on);
    const box = $("#vCompare");
    box.hidden = !on;
    if (!on) return;
    const p = V.list[V.idx];
    $("#vCmpLook").textContent = p.lookLabel;
    $("#vCmpImg").src = `/photo/${p.id}/orig?v=${p.v}`;
    moveCompare(0.5);
  }
  function moveCompare(f) {
    f = Math.max(0.02, Math.min(0.98, f));
    $("#vCmpImg").style.clipPath = `inset(0 ${(1 - f) * 100}% 0 0)`;
    $("#vCmpHandle").style.left = `${f * 100}%`;
  }
  $("#vCmp").onclick = () => setCompare(!S.viewer.compare);
  (() => {
    const box = $("#vCompare");
    let drag = false;
    const at = (e) => { const r = box.getBoundingClientRect(); moveCompare((e.clientX - r.left) / r.width); };
    box.addEventListener("pointerdown", (e) => { drag = true; box.setPointerCapture(e.pointerId); at(e); });
    box.addEventListener("pointermove", (e) => drag && at(e));
    box.addEventListener("pointerup", () => (drag = false));
    box.addEventListener("pointercancel", () => (drag = false));
  })();

  // ------------------------------------------------------------------ tabs

  function setTab(tab) {
    if (S.selecting) exitSelect();
    S.tab = tab;
    $$(".tab").forEach((t) => t.classList.toggle("is-active", t.id === `tab-${tab}`));
    $$("#tabbar button").forEach((b) => b.classList.toggle("is-active", b.dataset.tab === tab));
    window.scrollTo(0, 0);
    if (tab === "remote") startPreview(); else stopPreview();
    if (tab === "camera") renderCards();
  }
  $$("#tabbar button").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));

  // keep day headers below the sticky top bar
  const syncDayTop = () => document.documentElement.style.setProperty("--day-top",
    `${($("#topbar").hidden ? $("#selectbar") : $("#topbar")).offsetHeight}px`);
  const ro = new ResizeObserver(syncDayTop);
  ro.observe($("#topbar")); ro.observe($("#selectbar"));

  // ------------------------------------------------------------------ remote

  let previewOn = false, previewUrl = null;
  async function previewLoop() {
    const img = $("#preview");
    let fails = 0;
    while (previewOn) {
      if (document.hidden) { await sleep(600); continue; }
      try {
        const r = await fetch(`/api/preview.jpg?t=${Date.now()}`, { cache: "no-store", credentials: "same-origin" });
        if (!r.ok) throw new Error(String(r.status));
        const url = URL.createObjectURL(await r.blob());
        await new Promise((res) => { img.onload = res; img.onerror = res; img.src = url; });
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = url;
        $("#vfOff").hidden = true;
        fails = 0;
        await sleep(120);
      } catch (e) {
        fails++;
        if (fails > 2) $("#vfOff").hidden = false;
        await sleep(1500);
      }
    }
  }
  function startPreview() {
    renderRemoteMeta();
    updateLastShot(false);
    if (previewOn) return;
    if (S.state && !S.state.canPreview) { $("#vfOff").hidden = false; return; }
    previewOn = true; previewLoop();
  }
  function stopPreview() { previewOn = false; }

  function renderRemoteMeta() {
    const st = S.state; if (!st) return;
    const cam = st.camera || {};
    $("#remoteLook").textContent = cam.lookLabel || "No look";
    $("#vfMeta").textContent = [cam.flash && cam.flash !== "none" ? `⚡ ${cam.flash}` : "", cam.tempC ? `${Math.round(cam.tempC)}°C` : ""].filter(Boolean).join("  ") || "RETROCAM";
    const can = !!st.canShoot;
    $("#btnShutter").disabled = !can;
    $("#btnShutter").style.opacity = can ? "" : ".35";
    $("#remoteNote").textContent = can
      ? `Shots are saved on the camera with ${cam.lookLabel ? `the ${cam.lookLabel} look` : "its current look"}.`
      : "Remote shutter is turned off on the camera.";
  }

  function updateLastShot(pop) {
    const p = S.photos[0];
    const b = $("#lastShot");
    if (!p) { b.style.visibility = "hidden"; return; }
    b.style.visibility = "";
    const img = b.querySelector("img");
    const src = `/thumb/${p.id}?v=${p.v}`;
    if (img.getAttribute("src") !== src) img.src = src;
    if (pop) { b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop"); }
  }
  $("#lastShot").onclick = () => { if (S.photos.length) openViewer(S.photos, 0); };

  $$("#timerSeg button").forEach((b) => (b.onclick = () => {
    S.timer = +b.dataset.t;
    $$("#timerSeg button").forEach((x) => x.classList.toggle("is-on", x === b));
  }));

  $("#btnShutter").onclick = async () => {
    if (S.shooting) return;
    S.shooting = true;
    const btn = $("#btnShutter");
    btn.classList.add("is-busy");
    try {
      if (S.timer > 0) {
        const c = $("#vfCount");
        c.hidden = false;
        for (let n = S.timer; n > 0; n--) {
          c.textContent = n;
          c.style.animation = "none"; void c.offsetWidth; c.style.animation = "";
          if (navigator.vibrate) navigator.vibrate(6);
          await sleep(1000);
        }
        c.hidden = true;
      }
      await api("/api/shutter", { method: "POST", json: {} });
      const f = $("#vfFlash"); f.classList.remove("go"); void f.offsetWidth; f.classList.add("go");
      if (navigator.vibrate) navigator.vibrate([18, 40, 18]);
      S.expectShotUntil = Date.now() + 15000;
      toast("Photo taken · developing on the camera", 1800);
    } catch (e) {
      toast("Camera didn't take the photo");
    } finally {
      setTimeout(() => { btn.classList.remove("is-busy"); S.shooting = false; }, 900);
    }
  };

  // ------------------------------------------------------------------ camera cards

  function renderCards() {
    const st = S.state; if (!st) return;
    const cam = st.camera || {};
    const sync = st.sync || {};
    const total = st.photos || 0;
    const synced = sync.synced || 0;
    const waiting = (sync.pending || 0) + (sync.uploading || 0) + (sync.failed || 0);
    const pctS = total ? (synced / total) * 100 : 0;
    const pctW = total ? (waiting / total) * 100 : 0;
    const syncLine = cam.syncEnabled === false ? "Upload is turned off on the camera."
      : waiting === 0 ? (total ? "Every photo is safe on Google Drive." : "Photos upload here after you take them.")
      : cam.offline ? `${plural(waiting, "photo")} waiting. The camera has no internet right now.`
      : `${plural(waiting, "photo")} uploading now.`;
    const favs = S.photos.filter((p) => p.fav).length;
    const looks = new Set(S.photos.map((p) => p.look)).size;
    $("#cards").innerHTML = `
      <div class="card">
        <div class="card-head">${icon("drive")}Google Drive</div>
        <div class="card-big">${synced}<small> / ${total} uploaded</small></div>
        <div class="meter"><i style="width:${pctS}%"></i><i style="width:${pctW}%"></i></div>
        <div class="legend"><span><b></b>On Drive</span><span><b class="l2"></b>Waiting</span></div>
        <div class="card-sub" style="margin-top:10px">${syncLine}</div>
        ${waiting ? `<div class="card-row"><button class="card-btn" id="btnRetry">${icon("refresh")}Retry now</button></div>` : ""}
      </div>
      <div class="card">
        <div class="card-head">${icon("film")}On the camera</div>
        <div class="card-big">${total}<small> photos</small></div>
        <div class="card-sub">${gb(st.freeMb)} free on the card · ${favs} favourite${favs === 1 ? "" : "s"} · ${looks} look${looks === 1 ? "" : "s"} used</div>
      </div>
      <div class="card">
        <div class="card-head">${icon("camera")}Camera</div>
        <div class="kv">
          <div><span>Look</span><b>${cam.lookLabel || "None"}</b></div>
          <div><span>Temperature</span><b class="mono">${cam.tempC ? `${Math.round(cam.tempC)} °C` : "—"}</b></div>
          <div><span>Wi-Fi</span><b>${cam.wifi || "—"}</b></div>
          <div><span>Phones here</span><b class="mono">${st.phones || 1}</b></div>
          <div><span>Developing</span><b class="mono">${cam.developing || 0}</b></div>
          <div><span>Version</span><b class="mono">${cam.version || "—"}</b></div>
        </div>
      </div>
      <p class="card-foot">This page is private to whoever scans the camera's QR code. To sign every phone out, open Settings → Phone gallery on the camera and tap New link.</p>`;
    const r = $("#btnRetry");
    if (r) r.onclick = async () => { const x = await api("/api/retry-uploads", { method: "POST", json: {} }); toast(x.retried ? `Retrying ${plural(x.retried, "upload")}` : "Uploads are already running"); poll(); };
  }

  // ------------------------------------------------------------------ boot

  loadPhotos().catch(() => { $("#photosSub").textContent = "Camera not reachable. Same Wi-Fi?"; }).finally(schedulePoll);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
})();
