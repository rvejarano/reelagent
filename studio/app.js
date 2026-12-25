// ReelAgent Studio page. Data comes from server.py (/api/...); every change is saved there right away.
// Clicks are handled in one place (data-act attributes), so names with odd characters are safe.

const ICON = {
  home:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 11 12 4l9 7v9H3z"/></svg>',
  list:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4" y="3" width="7" height="12" rx="2"/><rect x="13" y="3" width="7" height="12" rx="2"/><path d="M4 19h16"/></svg>',
  review:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 5h16v11H9l-5 4z"/></svg>',
  looks:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 0 0 16z" fill="currentColor" opacity=".4"/></svg>',
  cal:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4" y="5" width="16" height="15" rx="3"/><path d="M4 10h16M9 3v4M15 3v4"/></svg>',
  cost:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3v18M16 7.5c0-1.7-1.8-3-4-3s-4 1.3-4 3 1.8 2.6 4 3 4 1.3 4 3-1.8 3-4 3-4-1.3-4-3"/></svg>',
};
// The ReelAgent mark: a roofline over a play triangle.
const MARK = '<svg viewBox="178 224.5 511 511" width="26" height="26"><defs><linearGradient id="mk-h" x1="202" y1="0" x2="665" y2="0" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#1897F2"/><stop offset="1" stop-color="#985CF4"/></linearGradient><linearGradient id="mk-p" x1="381" y1="457" x2="516" y2="617" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#5AB8F8"/><stop offset="1" stop-color="#8A5CF4"/></linearGradient></defs><path d="M228 673 V502 Q228 470 254 451 L407 339 Q433.5 320 460 339 L613 451 Q639 470 639 502 V673" fill="none" stroke="url(#mk-h)" stroke-width="52" stroke-linejoin="round" stroke-linecap="butt"/><path d="M381 457 L381 617 L516 537 Z" fill="url(#mk-p)" stroke="url(#mk-p)" stroke-width="28" stroke-linejoin="round"/></svg>';

const STATUS = {
  editing:  {label:"Editing",   short:"Editing",  c:"var(--editing)"},
  review:   {label:"To review", short:"Review",   c:"var(--review)"},
  approved: {label:"Approved",  short:"Approved", c:"var(--approved)"},
  posted:   {label:"Posted",    short:"Posted",   c:"var(--posted)"},
  footage:  {label:"Footage",   short:"Footage",  c:"var(--footage)"},
};
const POST_TIME = "18:30";   // default time for a planned post

let DATA = {listings: []};
let ME = {name: "", first: "", initials: "", city: "", custom: [], claude: true};   // /api/settings
let view = {page: "home"};            // what's on screen, so a background refresh can redraw it
const sel = new Set();                // Listings page multi-select
let planPick = null;                  // Calendar: listing waiting for a day

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money = n => n == null ? "—" : "$" + n.toFixed(2);
const pretty = n => n.replace(/ Listing$/, "");
const media = (l, f) => "/media/" + encodeURIComponent(l) + "/" + encodeURIComponent(f);
const clock = t => Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");
const ymd = d => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
const find = name => DATA.listings.find(l => l.name === name);
const plannedDay = l => l.planned ? l.planned.slice(0, 10) : null;
const fmtPlan = s => new Date(s).toLocaleString("en-US", {weekday:"short", month:"short", day:"numeric", hour:"numeric", minute:"2-digit"});

function toast(msg){ const t = $("toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), 2200); }

async function api(path, body){
  const r = await fetch(path, body === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) { toast(j.error || "Something went wrong"); throw new Error(j.error); }
  return j;
}
async function load(){ DATA = await api("/api/data"); }
async function loadMe(){ try { ME = await api("/api/settings"); } catch (e) {} }
async function setState(name, change, msg){
  await api("/api/state?listing=" + encodeURIComponent(name), change);
  await load(); draw(); if (msg) toast(msg);
}

// ---------- shared bits ----------
function nav(){
  const n = DATA.listings, count = s => n.filter(l => l.status === s).length;
  const on = view.page === "listing" ? "listings" : view.page;
  const a = (id, icon, label, num, wide) =>
    `<a href="#${id}" class="${on === id ? "on" : ""} ${wide ? "wide" : ""}">${ICON[icon]}<span>${label}</span>${num ? `<span class="n">${num}</span>` : ""}</a>`;
  $("nav").innerHTML = `
    <div class="brand">${MARK}ReelAgent Studio</div>
    ${a("home","home","Home")}
    <div class="group">Make</div>
    ${a("listings","list","Listings", n.length)}
    ${a("review","review","To review", count("review"))}
    ${a("jobs","review","Jobs", active().length, true)}
    <div class="group">Grow</div>
    ${a("calendar","cal","Calendar", count("approved"))}
    ${a("costs","cost","Costs", null, true)}
    ${a("look","looks","Studio look", null, true)}
    ${ME.name ? `<div class="me"><div class="avatar">${esc(ME.initials)}</div><div>${esc(ME.name)}${ME.city ? `<br><span class="small">${esc(ME.city)}</span>` : ""}</div></div>`
      : `<div class="me"><div class="avatar">★</div><div>Your studio<br><span class="small">Tell Claude your name to see it here</span></div></div>`}`;
}

function poster(l, opts = {}){
  const s = STATUS[l.status] || STATUS.footage;
  return `<div class="pic" style="background-image:url('${esc(l.poster || "")}')">
    ${opts.chip === false ? "" : `<span class="status" style="--c:${s.c}">${esc(s.short)}</span>`}
    ${opts.cost === false || !l.cost ? "" : `<span class="cost">${money(l.cost.usd)}</span>`}</div>`;
}
const card = l => `<div class="card" data-act="open" data-name="${esc(l.name)}">${poster(l)}<div class="t">${esc(pretty(l.name))}</div></div>`;

// ---------- Home ----------
function home(){
  const L = DATA.listings, now = new Date();
  const hour = now.getHours(), hi = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const review = L.filter(l => l.status === "review").slice(0, 10);
  const editing = L.filter(l => l.status === "editing");
  const ready = L.filter(l => l.status === "approved").sort((a, b) => (a.planned || "9").localeCompare(b.planned || "9"));
  const costs = L.filter(l => l.cost && l.cost.usd != null);
  const total = costs.reduce((s, l) => s + l.cost.usd, 0);
  const typical = costs.map(l => l.cost.usd).sort((a, b) => a - b)[Math.floor(costs.length / 2)] || 0;
  const posted = L.filter(l => l.status === "posted");
  const days = [...Array(7)].map((_, i) => { const d = new Date(now); d.setDate(d.getDate() + i); return d; });

  $("main").innerHTML = `
    <div class="top">
      <div><div class="date">${now.toLocaleDateString("en-US",{weekday:"long",month:"long",day:"numeric"})}</div>
      <h1>${hi}${ME.first ? ", " + esc(ME.first) : ""}</h1></div>
      <span class="chip">${L.filter(l => l.status === "review").length} to review · ${ready.length} approved · ${posted.length} posted</span>
    </div>

    <form class="ask glass" id="askform">
      <input id="ask" placeholder="Ask the studio… “Make the Reel for Oak St”, “Caption the Lakeview listing”" autocomplete="off">
      <button class="go" aria-label="Run">↑</button>
    </form>

    ${!ME.claude ? `<div class="hint">The ask box and “Send notes to Claude” need the claude command, which isn't on this Mac yet. Install Claude Code from <b>claude.com/claude-code</b>, then reload this page. Everything else here works without it.</div>` : ""}
    ${ME.claude && ME.signed_in === false ? `<div class="hint">One step before the ask box works: sign in to the claude command once. Open Terminal, type <code>claude</code>, press Return, log in with your Claude account, then type <code>/exit</code>.</div>` : ""}
    ${!DATA.listings.length ? `<div class="hint">No listings yet. Put a listing's clips in a folder inside <code>${esc(ME.listings || "Movies › Listings")}</code> and ask Claude to edit it; it shows up here.</div>` : ""}
    <section class="panel glass">
      <div class="head"><h2>Working now <span class="count">${active().length}</span></h2><a class="small" href="#jobs">All jobs</a></div>
      <div id="jobs">${jobCards(JOBS.slice(0, Math.max(3, active().length)), true)}</div>
    </section>

    <div class="row3">
      <section class="panel glass"><div class="head"><h2>To review <span class="count">${L.filter(l => l.status === "review").length}</span></h2><a class="small" href="#review">See all</a></div>
        ${review.length ? `<div class="strip">${review.map(card).join("")}</div>` : '<div class="small">All caught up.</div>'}</section>
      <section class="panel glass"><div class="head"><h2>Approved <span class="count">${ready.length}</span></h2><a class="small" href="#calendar">Plan them</a></div>
        ${ready.length ? `<div class="strip">${ready.map(card).join("")}</div>` : '<div class="small">Approve a video in its listing and it shows up here, ready to plan.</div>'}</section>
      <section class="panel glass"><div class="head"><h2>Recently posted <span class="count">${posted.length}</span></h2><a class="small" href="#listings">All listings</a></div>
        ${posted.length ? `<div class="strip">${posted.slice(0, 10).map(card).join("")}</div>` : '<div class="small">Mark a video posted in its listing and it shows up here.</div>'}</section>
    </div>

    <section class="panel glass">
      <div class="head"><h2>Going out this week</h2><a class="small" href="#calendar">Calendar</a></div>
      <div class="week">${days.map((d, i) => dayCell(d, i === 0)).join("")}</div>
    </section>

    <section class="panel glass">
      <div class="head"><h2>What your videos cost</h2><span class="small">Claude usage at pay-per-use prices · your plan covers it</span></div>
      <div class="money">
        <div><div class="big">${money(typical)}</div><div class="small">typical video</div></div>
        <div><div class="big">${money(total)}</div><div class="small">all ${costs.length} listing${costs.length === 1 ? "" : "s"} so far</div></div>
        <div><div class="big">$0</div><div class="small">billed · rendering runs free on your Mac</div></div>
      </div>
    </section>`;
  $("askform").onsubmit = askJob;
}

function dayCell(d, today, cls = ""){
  const key = ymd(d);
  const items = DATA.listings.filter(l => plannedDay(l) === key && l.status !== "posted")
    .concat(DATA.listings.filter(l => l.status === "posted" && l.posted === key));
  return `<div class="day ${today ? "today" : ""} ${cls}" data-act="day" data-day="${key}">
    <div class="d"><span>${d.toLocaleDateString("en-US",{weekday:"short"})}</span><span>${d.getDate()}</span></div>
    ${items.map(l => `<div class="slot ${l.status === "posted" ? "posted" : ""}" data-act="open" data-name="${esc(l.name)}">
      <i style="background-image:url('${esc(l.poster || "")}')"></i><span>${esc(pretty(l.name))}<br>${l.status === "posted" ? "posted" : esc(l.planned.slice(11, 16))}</span>
      ${l.status === "posted" ? "" : `<span class="x" data-act="unplan" data-name="${esc(l.name)}" title="Take off the calendar">×</span>`}</div>`).join("")}
    <div class="plus">+ plan</div></div>`;
}

// ---------- Listings ----------
function listings(filter){
  const L = DATA.listings, kinds = [["all","All"],["review","To review"],["editing","Editing"],["approved","Approved"],["posted","Posted"]];
  const shown = filter === "all" ? L : L.filter(l => l.status === filter);
  $("main").innerHTML = `
    <div class="top"><div><div class="date">Make</div><h1>${filter === "review" ? "To review" : "Listings"}</h1></div>
      <div class="filters">${kinds.map(([k, t]) => `<button class="${k === filter ? "on" : ""}" data-act="filter" data-k="${k}">${t} <span class="n">${k === "all" ? L.length : L.filter(l => l.status === k).length}</span></button>`).join("")}</div></div>
    <section class="panel glass">
      <div class="head"><span class="small">${sel.size ? `${sel.size} selected` : "Tip: Select several to mark them posted at once, like the ones already on your Instagram."}</span>
        <div class="bulk">${sel.size ? `
          <button class="btn ghost" data-act="bulk" data-s="review">To review</button>
          <button class="btn ghost" data-act="bulk" data-s="approved">Approved</button>
          <button class="btn" data-act="bulk" data-s="posted">Mark posted</button>
          <button class="btn ghost" data-act="clearsel">Cancel</button>` : `<button class="btn ghost" data-act="selmode">Select</button>`}</div></div>
      <div class="grid">${shown.map(l => `
        <div class="tile ${sel.has(l.name) ? "sel" : ""}" data-act="${view.selecting ? "pick" : "open"}" data-name="${esc(l.name)}">${poster(l)}
          <div class="t">${esc(pretty(l.name))}</div>
          <div class="m">${l.status === "approved" && l.planned ? "Planned " + fmtPlan(l.planned) : l.status === "posted" && l.posted ? "Posted " + new Date(l.posted + "T12:00").toLocaleDateString("en-US",{month:"short",day:"numeric"}) : `${l.versions} version${l.versions === 1 ? "" : "s"} · ${new Date(l.changed).toLocaleDateString("en-US",{month:"short",day:"numeric"})}`}</div></div>`).join("") || '<div class="small">Nothing here.</div>'}
      </div></section>`;
}

// ---------- One listing ----------
let NOTES = [];
async function room(name, video){
  const l = find(name);
  if (!l) return go("home");
  video = video && l.videos.includes(video) ? video : (view.video && view.name === name && l.videos.includes(view.video) ? view.video : l.main);
  Object.assign(view, {name, video});
  NOTES = video ? await api("/api/notes?video=" + encodeURIComponent(name + "/" + video)) : [];
  const v = $("v"), keep = v && v.dataset.src === media(name, video) ? {t: v.currentTime, paused: v.paused} : null;
  const s = STATUS[l.status] || STATUS.footage;
  const open = NOTES.filter(n => n.status === "open").length;
  $("main").innerHTML = `
    <div class="top"><div><a class="back" href="#listings">‹ Listings</a><h1>${esc(pretty(l.name))}</h1></div>
      <div class="seg">${["editing","review","approved","posted"].map(k => `<button class="${l.status === k ? "on" : ""}" data-act="status" data-s="${k}">${STATUS[k].label}</button>`).join("")}</div></div>
    ${l.guessed ? `<div class="hint">The status was guessed from the files. Pick the right one above and the studio keeps it.</div>` : ""}
    <div class="room">
      <section class="stage glass">
        ${video ? `<video id="v" controls playsinline preload="metadata" ${video === l.main && l.poster ? `poster="${esc(l.poster)}"` : ""} data-src="${media(l.name, video)}" src="${media(l.name, video)}"></video>` : '<div class="small">No video in this folder yet.</div>'}
        <div><h2 style="margin-bottom:10px">Versions <span class="count">${l.videos.length}</span></h2>
          <div class="versions">${l.videos.map(f => `<button class="${f === video ? "on" : ""}" data-act="version" data-f="${esc(f)}">${f === l.approved ? '<span class="tag">★ approved</span>' : ""}${esc(f)}</button>`).join("")}</div></div>
      </section>
      <aside class="side glass">
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn" data-act="approve">${l.approved === video && l.status === "approved" ? "★ Approved" : "Approve this version"}</button>
          ${l.status !== "posted" ? `<button class="btn ghost" data-act="posted">Mark posted</button>` : `<span class="small" style="align-self:center">Posted ${esc(l.posted || "")}</span>`}
        </div>
        <label class="small">Post on <input type="datetime-local" id="plan" value="${esc(l.planned || "")}">
          ${l.planned ? `<button class="btn ghost" data-act="unplan" data-name="${esc(l.name)}" style="padding:6px 10px">Clear</button>` : ""}</label>

        ${video ? `<button class="btn ghost" data-act="reviewroom">Swap shots in the Review Room ↗</button>` : ""}
        <h2>Notes <span class="count">${open} open${NOTES.length - open ? ` · ${NOTES.length - open} done` : ""}</span></h2>
        <div id="notes">${NOTES.map(n => `<div class="note ${n.status === "resolved" ? "resolved" : ""}">
            <span class="acts"><button data-act="resolve" data-id="${n.id}" title="${n.status === "open" ? "Mark done" : "Reopen"}">${n.status === "open" ? "✓" : "↺"}</button><button data-act="delnote" data-id="${n.id}" title="Delete">×</button></span>
            ${n.thumb ? `<img src="${n.thumb}" alt="">` : ""}<span class="ts" data-act="seek" data-t="${n.t}">${clock(n.t)}</span>${esc(n.text)}
            ${n.reply ? `<div class="reply">Claude: ${esc(n.reply)}</div>` : ""}<div style="clear:both"></div></div>`).join("")
          || '<div class="small">Pause where something is off and write a note. It is pinned to that second.</div>'}</div>
        ${video ? `<form class="compose" id="noteform"><textarea id="nt" placeholder="“Cut the hallway, open on the pool”"></textarea><button class="btn">Add</button></form>` : ""}
        ${open && !active().some(j => j.kind === "notes" && j.listing === l.name && j.video === video) ? `<button class="btn" data-act="sendnotes">Send ${open} note${open === 1 ? "" : "s"} to Claude</button>` : ""}
        ${jobCards(JOBS.filter(j => j.listing === l.name).slice(0, 2), true)}

        <h2 style="margin-top:6px">This video</h2>
        <dl class="kv">
          <dt>Status</dt><dd><span style="color:${s.c}">●</span> ${s.label}</dd>
          <dt>Claude cost</dt><dd>${l.cost ? money(l.cost.usd) : "—"}</dd>
          <dt>Claude working time</dt><dd>${l.cost ? l.cost.minutes + " min" : "—"}</dd>
          <dt>Your requests</dt><dd>${l.cost ? l.cost.asks : "—"}</dd>
          <dt>Last change</dt><dd>${new Date(l.changed).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})}</dd>
        </dl>
      </aside>
    </div>`;
  const nv = $("v");
  if (nv && keep) { nv.currentTime = keep.t; if (!keep.paused) nv.play(); }
  const nf = $("noteform"); if (nf) nf.onsubmit = addNote;
  const pl = $("plan"); if (pl) pl.onchange = () => setState(name, {planned: pl.value || null}, pl.value ? "Planned for " + fmtPlan(pl.value) : "Taken off the calendar");
}

function frameThumb(v){
  try {
    const c = document.createElement("canvas"), w = 120;
    c.width = w; c.height = Math.round(w * v.videoHeight / v.videoWidth) || 213;
    c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", .7);
  } catch (e) { return undefined; }
}
async function addNote(e){
  e.preventDefault();
  const text = $("nt").value.trim(); if (!text) return;
  const v = $("v");
  await api("/api/notes/add?video=" + encodeURIComponent(view.name + "/" + view.video), {t: v.currentTime || 0, text, thumb: frameThumb(v)});
  await room(view.name, view.video); toast("Note saved");
}

function modal(html){
  const m = document.createElement("div"); m.className = "modal";
  m.innerHTML = `<div class="box glass">${html}<div style="text-align:right;margin-top:12px"><button class="btn ghost" data-act="close">Close</button></div></div>`;
  m.onclick = e => { if (e.target === m || e.target.dataset.act === "close") m.remove(); };
  document.body.append(m);
  return m;
}

// ---------- Calendar ----------
function calendar(){
  const now = new Date(), start = new Date(now);
  start.setDate(now.getDate() - ((now.getDay() + 6) % 7));               // Monday of this week
  const days = [...Array(28)].map((_, i) => { const d = new Date(start); d.setDate(start.getDate() + i); return d; });
  const unplanned = DATA.listings.filter(l => l.status === "approved" && !l.planned);
  $("main").innerHTML = `
    <div class="top"><div><div class="date">Grow</div><h1>Calendar</h1></div>
      <span class="chip">${DATA.listings.filter(l => l.status === "approved" && l.planned).length} planned</span></div>
    <section class="panel glass">
      <div class="head"><h2>Approved, not planned <span class="count">${unplanned.length}</span></h2>
        <span class="small">${planPick ? `Now click a day for ${esc(pretty(planPick))}` : "Click one, then click a day"}</span></div>
      ${unplanned.length ? `<div class="unplanned">${unplanned.map(l => `<div class="card ${planPick === l.name ? "sel" : ""}" data-act="planpick" data-name="${esc(l.name)}">${poster(l)}<div class="t">${esc(pretty(l.name))}</div></div>`).join("")}</div>`
        : '<div class="small">Nothing waiting. Approve a video in its listing to plan it.</div>'}
    </section>
    <section class="panel glass">
      <div class="month">${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(d => `<div class="small" style="padding:0 4px">${d}</div>`).join("")}
        ${days.map(d => dayCell(d, ymd(d) === ymd(now), (d < new Date(ymd(now) + "T00:00") ? "past " : "") + (planPick ? "target" : ""))).join("")}</div>
    </section>`;
}

// ---------- Costs ----------
function costs(){
  const rows = DATA.listings.filter(l => l.cost).sort((a, b) => b.cost.usd - a.cost.usd);
  const total = rows.reduce((s, l) => s + l.cost.usd, 0);
  $("main").innerHTML = `
    <div class="top"><div><div class="date">Grow</div><h1>Costs</h1></div><span class="chip">${money(total)} in all · at pay-per-use prices, covered by your plan</span></div>
    <section class="panel glass"><table class="costs">
      <tr><th>Listing</th><th>Status</th><th class="n">Claude cost</th><th class="n">Working time</th><th class="n">Your requests</th></tr>
      ${rows.map(l => `<tr data-act="open" data-name="${esc(l.name)}" style="cursor:pointer"><td>${esc(pretty(l.name))}</td><td>${STATUS[l.status].label}</td>
        <td class="n">${money(l.cost.usd)}</td><td class="n">${l.cost.minutes} min</td><td class="n">${l.cost.asks}</td></tr>`).join("")}
    </table></section>`;
}
// ---------- Claude jobs ----------
let JOBS = [];
const active = () => JOBS.filter(j => j.status === "queued" || j.status === "running");
const ago = s => { const m = Math.round((Date.now() - new Date(s)) / 60000); return m < 1 ? "just now" : m < 60 ? m + " min ago" : Math.round(m / 60) + " h ago"; };
const mins = (a, b) => { const sec = Math.round(((b ? new Date(b) : Date.now()) - new Date(a)) / 1000); return sec < 60 ? sec + " s" : Math.floor(sec / 60) + " min " + (sec % 60) + " s"; };
const ICONS = {queued: "◷", done: "✓", failed: "!", cancelled: "×", interrupted: "!"};

function jobCards(list, compact){
  if (!list.length) return compact ? '<div class="small">Nothing running. Ask the studio above, or send notes from a listing.</div>' : '<div class="small">No jobs yet. Type a request in the ask box on Home, or send notes from a listing.</div>';
  return list.map(j => {
    const last = j.steps.length ? j.steps[j.steps.length - 1].text : "Starting Claude";
    const line = j.status === "running" ? `${esc(last)} · ${mins(j.started)}`
      : j.status === "queued" ? "Waiting for the job before it"
      : `${j.status === "done" ? "Done" : j.status === "cancelled" ? "Stopped" : "Didn't finish"} ${ago(j.ended)}${j.cost != null ? " · " + money(j.cost) : ""}${j.started ? " · took " + mins(j.started, j.ended) : ""}`;
    const pct = j.status === "running" ? Math.min(92, 8 + j.steps.length * 6) : j.status === "done" ? 100 : 0;
    return `<div class="job jobcard ${j.status}">
      ${j.status === "running" ? '<div class="spin"></div>' : `<div class="jicon">${ICONS[j.status] || ""}</div>`}
      <div class="what">
        <b>${esc(j.title)}</b>
        <span>${j.listing ? `<a data-act="open" data-name="${esc(j.listing)}">${esc(pretty(j.listing))}</a> · ` : ""}${line}</span>
        ${j.status === "running" ? `<div class="bar"><i style="width:${pct}%"></i></div>` : ""}
        ${j.summary && j.status !== "running" ? `<div class="summary">${esc(j.summary)}</div>` : ""}
        ${j.new_videos && j.new_videos.length ? `<div class="small">New: ${j.new_videos.map(esc).join(", ")}</div>` : ""}
        ${j.denied && j.denied.length ? `<div class="small warn">Skipped (not allowed in studio jobs): ${j.denied.map(esc).join("; ")}</div>` : ""}
        ${compact ? "" : `<details><summary class="small">${j.steps.length} step${j.steps.length === 1 ? "" : "s"}</summary>
          <ol class="steps">${j.steps.map(s => `<li>${esc(s.text)}</li>`).join("")}</ol>
          <div class="small">Continue this job in Terminal: <code>cd '${esc(ME.skill || "~/.claude/skills/reelagent")}' && claude --resume ${esc(j.session)}</code></div></details>`}
      </div>
      ${j.status === "running" || j.status === "queued" ? `<button class="btn ghost" data-act="canceljob" data-id="${j.id}">Stop</button>` : ""}
    </div>`;
  }).join("");
}

function jobsPage(){
  $("main").innerHTML = `
    <div class="top"><div><div class="date">Make</div><h1>Jobs</h1></div>
      <span class="chip">One at a time on your Mac · uses your Claude plan · never posts</span></div>
    <section class="panel glass" id="jobs">${jobCards(JOBS, false)}</section>`;
}

async function askJob(e){
  e.preventDefault();
  const q = $("ask").value.trim(); if (!q) return;
  const j = await api("/api/jobs", {kind: "ask", prompt: q});
  $("ask").value = "";
  await pollJobs(); draw();
  toast(j.listing ? `Claude is on it (${pretty(j.listing)})` : "Claude is on it");
}

// Jobs refresh every 2 s while one is running, every 15 s otherwise; a finished job reloads the listings.
let jobTimer, jobsSeen = false;
async function pollJobs(){
  clearTimeout(jobTimer);
  try {
    const before = JSON.stringify(JOBS.map(j => [j.id, j.status]));
    JOBS = await api("/api/jobs");
    const finished = JSON.stringify(JOBS.map(j => [j.id, j.status])) !== before;
    const box = $("jobs");
    if (box) {
      if (view.page === "jobs") {
        const openIds = [...box.querySelectorAll("details[open]")].map(d => d.closest(".jobcard") && [...box.children].indexOf(d.closest(".jobcard")));
        box.innerHTML = jobCards(JOBS, false);
        openIds.forEach(i => { const d = box.children[i] && box.children[i].querySelector("details"); if (d) d.open = true; });
      } else if (view.page === "home") box.innerHTML = jobCards(JOBS.slice(0, Math.max(3, active().length)), true);
    }
    if (finished && jobsSeen && DATA) await refresh(true);
    jobsSeen = true;
  } finally {
    jobTimer = setTimeout(pollJobs, active().length ? 2000 : 15000);
  }
}

// ---------- Studio look ----------
const LOOKS = [
  {id:"night",     name:"Night glass", note:"Frosted glass over a dusk sky: navy into plum and ember.", sw:["#151a3d","#6b3552","#ff7850"]},
  {id:"sky",       name:"Sky glass",   note:"Frosted glass over a bright day sky.", sw:["#3b86d6","#ffd6aa","#ffffff"]},
  {id:"editorial", name:"Editorial",   note:"Alabaster paper, ink, hairlines and a serif, like a print magazine.", sw:["#f7f5f0","#181715","#8c8275"]},
  {id:"plain",     name:"Plain",       note:"Apple-style light: white cards on soft grey, one blue accent.", sw:["#f2f2f7","#ffffff","#0a84ff"]},
  {id:"darkroom",  name:"Darkroom",    note:"An editing suite: graphite panels, an amber accent, monospace numbers.", sw:["#0c0c0d","#1e1e21","#ffb224"]},
  {id:"poster",    name:"Poster",      note:"Instagram-native: black and white, one loud orange, heavy type.", sw:["#f4f1ea","#111111","#ff4f1f"]},
];
async function lookPage(){
  await loadMe();                                   // a look Claude just made shows up right away
  const cur = document.documentElement.dataset.look;
  const all = LOOKS.concat((ME.custom || []).map(c => ({id: c.id, name: c.name, note: c.note || "Your own look.", sw: c.swatches || []})));
  $("main").innerHTML = `
    <div class="top"><div><div class="date">Settings</div><h1>Studio look</h1></div>
      <span class="chip">Click one to switch · saved for next time</span></div>
    <div class="hint">Want your own? Tell Claude <b>“make my studio dark with gold”</b> or <b>“match my brand colors”</b> (or type it in the ask box on Home) and it adds a look here.</div>
    <section class="panel glass"><div class="lookgrid">${all.map(l => `
      <div class="look ${l.id === cur ? "cur" : ""}" data-act="theme" data-t="${l.id}">
        <div class="shot"><iframe loading="lazy" tabindex="-1" src="/?theme=${encodeURIComponent(l.id)}&preview=1#home"></iframe></div>
        <div class="t">${esc(l.name)}${l.id === cur ? " ✓ in use" : ""}</div><div class="m">${esc(l.note)}</div>
        <div class="sw">${l.sw.map(c => `<i style="background:${esc(c)}"></i>`).join("")}</div>
      </div>`).join("")}</div></section>`;
  const fit = () => document.querySelectorAll(".lookgrid .shot").forEach(b => { b.firstElementChild.style.transform = `scale(${b.clientWidth / 1280})`; });
  fit(); window.onresize = fit;
}

// ---------- clicks ----------
document.addEventListener("click", async e => {
  const el = e.target.closest("[data-act]"); if (!el) return;
  const act = el.dataset.act, name = el.dataset.name;
  if (act === "open") { e.stopPropagation(); return go("listing/" + encodeURIComponent(name)); }
  if (act === "filter") { view.filter = el.dataset.k; return draw(); }
  if (act === "selmode") { view.selecting = true; return draw(); }
  if (act === "clearsel") { sel.clear(); view.selecting = false; return draw(); }
  if (act === "pick") { sel.has(name) ? sel.delete(name) : sel.add(name); return draw(); }
  if (act === "bulk") {
    const s = el.dataset.s, names = [...sel];
    for (const n of names) await api("/api/state?listing=" + encodeURIComponent(n), {status: s});
    sel.clear(); view.selecting = false; await load(); draw();
    return toast(`${names.length} marked ${STATUS[s].label.toLowerCase()}`);
  }
  if (act === "status") return setState(view.name, {status: el.dataset.s}, "Status: " + STATUS[el.dataset.s].label);
  if (act === "approve") return setState(view.name, {status: "approved", approved: view.video}, "Approved. Plan it on the calendar.");
  if (act === "posted") return setState(view.name, {status: "posted"}, "Marked posted");
  if (act === "version") return room(view.name, el.dataset.f);
  if (act === "seek") { const v = $("v"); v.currentTime = +el.dataset.t; return v.play(); }
  if (act === "resolve" || act === "delnote") {
    const n = NOTES.find(x => x.id === el.dataset.id);
    await api("/api/notes/update?video=" + encodeURIComponent(view.name + "/" + view.video),
      act === "delnote" ? {id: n.id, delete: true} : {id: n.id, status: n.status === "open" ? "resolved" : "open"});
    return room(view.name, view.video);
  }
  if (act === "unplan") { e.stopPropagation(); return setState(name, {planned: null}, "Taken off the calendar"); }
  if (act === "planpick") { planPick = planPick === name ? null : name; return draw(); }
  if (act === "day") {
    if (!planPick) return view.page === "calendar" ? toast("Pick an approved video above first") : go("calendar");
    const n = planPick; planPick = null;
    return setState(n, {planned: el.dataset.day + "T" + POST_TIME}, `${pretty(n)} planned for ${fmtPlan(el.dataset.day + "T" + POST_TIME)}`);
  }
  if (act === "reviewroom") {
    toast("Opening the Review Room…");
    const r = await api("/api/reviewroom", {});
    return window.open(r.url + "#" + encodeURIComponent(view.name + "/" + view.video), "_blank");
  }
  if (act === "sendnotes") {
    const j = await api("/api/jobs", {kind: "notes", listing: view.name, video: view.video});
    await pollJobs(); draw(); return toast(j.status === "queued" && active().length > 1 ? "Queued after the job that's running" : "Claude is on it");
  }
  if (act === "theme") {
    const t = el.dataset.t, d = document.documentElement;
    const b = await api("/api/look", {look: t});
    d.dataset.look = t; d.dataset.theme = b.bases[t] || t;
    try { localStorage.setItem("studio-theme", t); } catch (e) {}
    return draw();
  }
  if (act === "canceljob") { await api("/api/jobs/cancel", {id: el.dataset.id}); await pollJobs(); return toast("Stopping the job"); }
});

// ---------- routing ----------
const go = h => { location.hash = h; };
function draw(){
  nav();
  const p = view.page;
  if (p === "listing") return room(view.name);
  if (p === "listings") return listings(view.filter || "all");
  if (p === "review") return listings("review");
  if (p === "calendar") return calendar();
  if (p === "costs") return costs();
  if (p === "jobs") return jobsPage();
  if (p === "look") return lookPage();
  return home();
}
function route(){
  const h = decodeURIComponent(location.hash.slice(1)) || "home";
  window.onresize = null;
  if (h.startsWith("listing/")) {
    const name = h.slice(8);
    view = {page: "listing", name, video: view.name === name ? view.video : null};
  } else {
    view = {page: h, filter: h === "listings" ? view.filter : undefined};
    sel.clear();
  }
  draw();
}

// Refresh in the background when you come back to the page, without disturbing a playing video.
async function refresh(force){
  const before = JSON.stringify(DATA.listings);
  await load();
  if (!force && JSON.stringify(DATA.listings) === before) return;
  const v = $("v"), typing = document.activeElement && /^(TEXTAREA|INPUT|SELECT)$/.test(document.activeElement.tagName);
  if (typing || document.querySelector(".modal")) return nav();   // never wipe a half-written note
  if (view.page === "listing" && v && !v.paused) return;          // don't interrupt playback
  if (view.page === "look") return nav();                          // don't reload the previews
  draw();
}
window.addEventListener("focus", () => refresh());
setInterval(() => { if (document.visibilityState === "visible" && !PREVIEW) refresh(); }, 30000);
window.addEventListener("hashchange", route);
const PREVIEW = new URLSearchParams(location.search).has("preview");
window.addEventListener("focus", async () => { if (PREVIEW) return; const was = JSON.stringify(ME); await loadMe(); if (JSON.stringify(ME) !== was) refresh(true); });
Promise.all([load(), loadMe(), PREVIEW ? null : pollJobs()]).then(route);
