"""Build a stand-alone copy of the HQ app for a private claude.ai page.

`python -m hq export-page OUT_DIR` writes OUT_DIR/index.html and OUT_DIR/hq-data.json.
The page is the same app as `hq serve`, with the server calls answered in the
browser from the bundled data. Board moves, next steps, terms and contacts made
on the page are saved in the page's own database (the `db` capability), on top
of the bundled snapshot. The bundle is a copy of data/suppliers.sqlite: it holds
contacts, so publish it only as a private page, never to a public host.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from hq import store, views

STATIC = Path(__file__).parent / "static" / "app.html"

SEARCH_META = (
    "A private supplier research workspace for a high-ticket online store. Browse sauna and "
    "cold plunge brands and distributors with their dealer programs, contacts and terms, "
    "explore scored product ideas, and move brands across a drag-and-drop outreach board, "
    "like a small CRM or kanban board."
)


def bundle(db, thresholds: dict, now: str) -> dict:
    rows = []
    for kind in ("supplier", "distributor"):
        for r in views.suppliers(db, kind):
            rows.append(r | {"_kind": kind})
    sets = {}
    for d, q in db.execute("SELECT domain, query_set FROM supplier_sets"):
        sets.setdefault(d, []).append(q)
    for r in rows:
        r["_sets"] = sets.get(r["domain"], [])
    details = {r["domain"]: views.supplier(db, r["domain"]) for r in rows}
    for r in rows:  # search text: what the server's full-text search looks at
        d = details[r["domain"]]
        s = d["supplier"]
        r["_text"] = " ".join(str(x or "") for x in (
            s.get("name"), s.get("domain"), s.get("offering"), s.get("categories"), s.get("city"),
            s.get("region"), s.get("country_text"), s.get("dealer_program_text"),
            s.get("affiliate_program_text"), " ".join(f["value"] or "" for f in d["facts"]))).lower()
    cards = [c for st in views.board(db)["stages"] for c in st["cards"]]
    ov = views.overview(db)
    return {
        "built_at": now,
        "overview": ov,
        "suppliers": rows,
        "details": details,
        "products": views.products(db, thresholds, now),
        "cards": cards,
        "role_words": list(store.ROLE_WORDS),
        "contact_kinds": list(store.CONTACT_KINDS),
        "map_policies": list(store.MAP_POLICIES),
    }


def page_html() -> str:
    """app.html as page content: no doctype/head/body skeleton (claude.ai adds one),
    a dark-theme override, a sync line, and the server calls replaced by `api` below."""
    src = STATIC.read_text()
    style = src[src.index("<style>"):src.index("</style>") + len("</style>")]
    body = src[src.index("<body>") + len("<body>"):src.index("</body>")]
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{ :root:not\(\[data-theme=\"light\"\]\) \{(.*?)\} \}",
                     style, re.S)
    if not dark:
        raise RuntimeError("dark theme block not found in app.html")
    style = style.replace("</style>", ":root[data-theme=\"dark\"] {" + dark.group(1) + "}\n"
                          ".sync { max-width:1400px; margin:0 auto; padding:8px 16px 0; font-size:13px; color:var(--muted); }\n"
                          ".sync.warn { color:var(--check); }\n</style>")
    body = body.replace('<main id="main"></main>', '<div class="sync" id="sync" role="status">Loading…</div>\n<main id="main"></main>')
    start, end = body.index("async function api(path, body) {"), body.index("async function loadOverview()")
    body = body[:start] + LOCAL_API + "\n" + body[end:]
    body = body.replace('const today = new Date().toISOString().slice(0, 10);', 'const today = localDay();')
    body = body.replace(
        '$("#main").replaceChildren(h("div", { class: "empty" }, "Could not reach the HQ server: " + e.message)); return;',
        '$("#main").replaceChildren(h("div", { class: "empty" }, "Could not load the HQ data: " + e.message)); return;')
    body = body.replace("(async () => {\n  try { await loadOverview(); }",
                        "(async () => {\n  try { await loadBundle(); await loadOverview(); }")
    for needle in ("localDay()", "loadBundle(); await loadOverview()", "function localApi"):
        if needle not in body:
            raise RuntimeError(f"app.html changed: could not patch {needle!r}")
    return ("<title>High Ticket HQ</title>\n"
            f'<meta name="claude:search" content="{SEARCH_META}">\n'
            f"{style}\n{body}")


def export(db, thresholds: dict, now: str, out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    data = out / "hq-data.json"
    data.write_text(json.dumps(bundle(db, thresholds, now), default=str, separators=(",", ":")))
    page = out / "index.html"
    page.write_text(page_html())
    return page, data


# The browser side: the same routes as hq/web.py, answered from the bundle plus
# whatever this page has saved in its database.
LOCAL_API = r"""
/* ---------- data: bundled snapshot + changes saved on this page ---------- */
let B = null;                                   // the bundle
const saved = { board: {}, terms: {}, contacts: {}, hidden: {}, log: {} };   // db docs by id
const COLS = Object.keys(saved);
let store = null, live = false, readyResolve, failed = null;
const ready = new Promise(r => readyResolve = r);
const localDay = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const stamp = () => new Date().toISOString();
const sync = (msg, warn) => { const el = $("#sync"); el.textContent = msg; el.classList.toggle("warn", !!warn); };

async function loadBundle() {
  const res = await fetch("hq-data.json");
  if (!res.ok) throw new Error("data file missing (" + res.status + ")");
  B = await res.json();
  sync(`Snapshot from ${B.built_at.slice(0, 10)}. Connecting to saved changes…`);
  connect();
}

async function connect() {
  const use = window.claude && window.claude.use;
  store = use ? await window.claude.use("db").catch(() => null) : null;
  if (!store) { failed = "Changes can't be saved in this view: showing the snapshot only."; sync(failed, true); readyResolve(); return; }
  const first = new Set();
  const timer = setTimeout(() => { if (!live) sync("Saved changes can't be reached yet; what you see may be out of date.", true); }, 10000);
  for (const col of COLS) {
    store.collection(col).onSnapshot(snap => {
      saved[col] = Object.fromEntries(snap.docs.map(d => [d.id, d.data()]));
      if (!snap.metadata.fromCache) first.add(col);
      if (!live && first.size === COLS.length) {
        live = true; clearTimeout(timer); readyResolve();
        sync(`Snapshot from ${B.built_at.slice(0, 10)} · your changes save online.`);
      }
      refreshQuietly();
    }, err => { failed = "Saved changes stopped syncing (" + err.code + "). Reload to try again."; sync(failed, true); clearTimeout(timer); readyResolve(); });
  }
}

let quiet;
function refreshQuietly() {   // redraw after a change from the store, never over an open form or a drag
  clearTimeout(quiet);
  quiet = setTimeout(() => {
    if (drag || document.body.classList.contains("open")) return;
    loadOverview().catch(() => {});
    if (state.view === "board") renderBoard();
  }, 150);
}

const info = d => B.suppliers.find(r => r.domain === d) || { domain: d };
function termsFor(d) { return saved.terms[d] || (B.details[d] && B.details[d].terms) || null; }
function contactsFor(d) {
  const base = ((B.details[d] && B.details[d].contacts) || []).filter(c => !saved.hidden["c" + c.id]);
  const added = Object.entries(saved.contacts).filter(([, c]) => c.domain === d).map(([id, c]) => ({ ...c, id: "w:" + id }));
  return [...base, ...added].sort((a, b) => a.kind.localeCompare(b.kind));
}
function cards() {
  const out = {};
  for (const c of B.cards) out[c.domain] = { ...c };
  for (const [d, doc] of Object.entries(saved.board)) {
    if (!doc.stage) { delete out[d]; continue; }
    const s = info(d);
    out[d] = { ...(out[d] || { domain: d, name: s.name, partner_model: s.partner_model, business_type: s.business_type }), ...doc, domain: d };
  }
  for (const c of Object.values(out)) {
    const t = termsFor(c.domain); c.dealer_margin_pct = t ? t.dealer_margin_pct : null;
    c.contacts = contactsFor(c.domain).length;
  }
  return Object.values(out);
}
const cardOf = d => cards().find(c => c.domain === d) || null;
function logFor(d) {
  const mine = Object.values(saved.log).filter(l => l.domain === d).sort((a, b) => (b.at || "").localeCompare(a.at || ""));
  return [...mine, ...((B.details[d] && B.details[d].log) || [])].slice(0, 50);
}
const verified = t => t && t.verified_by && t.dealer_margin_pct != null;

function decorate(r) {
  const t = termsFor(r.domain), c = cardOf(r.domain);
  return { ...r, margin_pct: t ? t.dealer_margin_pct : null, map_policy: (t && t.map_policy) || "unknown",
           contacts: contactsFor(r.domain).length, stage: c ? c.stage : null };
}

function get(path, q) {
  if (path === "/api/overview") {
    const all = cards(), domains = new Set(B.suppliers.map(r => r.domain));
    return { ...B.overview, on_board: all.length, terms_verified: [...domains].filter(d => verified(termsFor(d))).length };
  }
  if (path === "/api/suppliers") {
    const words = (q.get("q") || "").toLowerCase().split(/\s+/).filter(Boolean);
    const set = q.get("set"), model = q.get("model"), kind = q.get("kind") || "supplier";
    return B.suppliers.filter(r => r._kind === kind && (!set || r._sets.includes(set)) &&
      (!model || (r.partner_model || "unknown") === model) && words.every(w => r._text.includes(w))).map(decorate);
  }
  if (path === "/api/supplier") {
    const d = q.get("domain"), base = B.details[d];
    if (!base) throw new Error("no such supplier");
    return { ...base, terms: termsFor(d), contacts: contactsFor(d), card: cardOf(d), log: logFor(d) };
  }
  if (path === "/api/products") {
    const niche = q.get("niche");
    return { niches: B.products.niches, products: B.products.products.filter(p => !niche || p.niche === niche) };
  }
  if (path === "/api/board") {
    const all = cards();
    return { stages: B.overview.stages.map(st => ({ ...st, cards: all.filter(c => c.stage === st.key).sort((a, b) => (a.position ?? 0) - (b.position ?? 0)) })) };
  }
  throw new Error("not found");
}

/* writes: one at a time per document, saved state updated first so the page answers at once */
const chains = {};
function write(col, id, body) {
  if (body === null) delete saved[col][id]; else saved[col][id] = body;
  const key = col + "/" + id;
  const run = () => body === null ? store.collection(col).doc(id).delete() : store.collection(col).doc(id).set(body);
  const p = (chains[key] || Promise.resolve()).catch(() => {}).then(run);
  chains[key] = p;
  return p.catch(e => { throw new Error(e && e.code === "invalid_argument" ? "You can view this page but not change it." : "Not saved: " + (e && (e.message || e.code))); });
}
const cardDoc = c => ({ stage: c.stage, position: c.position ?? 0, next_step: c.next_step || null, next_date: c.next_date || null,
                        notes: c.notes || null, created_at: c.created_at || stamp(), updated_at: stamp() });
function addLog(domain, entry) { return write("log", "l" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), { domain, at: stamp(), ...entry }); }

function checkContact(kind, value, source) {
  if (!B.contact_kinds.includes(kind)) throw new Error("kind must be one of " + B.contact_kinds.join(", "));
  if (!(value || "").trim()) throw new Error("value is empty");
  if (kind === "role_email") {
    const local = value.trim().toLowerCase().split("@")[0].replace(/[^a-z]/g, "");
    if (!value.includes("@") || !B.role_words.includes(local))
      throw new Error(value + " does not look like a shared inbox (sales@, dealers@, info@...). If it is a person's address, add it as kind 'person' with a source.");
  }
  if (kind === "person" && !(source || "").trim()) throw new Error("a person's details need a source: where you got them");
}

async function post(path, b) {
  await Promise.race([ready, new Promise(r => setTimeout(r, 10000))]);
  if (failed) throw new Error(failed);
  if (!live) throw new Error("Saved changes can't be reached yet, so this wasn't saved. Try again in a moment.");
  const d = b.domain, jobs = [];
  if (path === "/api/board/move" || path === "/api/board/add") {
    const stage = b.stage || "to_contact", before = b.before || null;
    if (!B.overview.stages.some(s => s.key === stage)) throw new Error("unknown stage");
    const all = cards(), card = all.find(c => c.domain === d) || { domain: d };
    const from = card.stage || null;
    const col = all.filter(c => c.stage === stage && c.domain !== d).sort((x, y) => (x.position ?? 0) - (y.position ?? 0));
    const at = before ? col.findIndex(c => c.domain === before) : -1;
    col.splice(at < 0 ? col.length : at, 0, { ...card, stage });
    col.forEach((c, i) => { if (c.domain === d || c.position !== i) jobs.push(write("board", c.domain, cardDoc({ ...c, position: i }))); });
    if (from !== stage) jobs.push(addLog(d, { from_stage: from, to_stage: stage }));
  } else if (path === "/api/board/update") {
    let c = cardOf(d);
    if (!c) { const n = cards().filter(x => x.stage === "to_contact").length; c = { domain: d, stage: "to_contact", position: n }; jobs.push(addLog(d, { from_stage: null, to_stage: "to_contact" })); }
    for (const k of ["next_step", "next_date", "notes"]) if (k in b) c[k] = b[k] || null;
    jobs.push(write("board", d, cardDoc(c)));
    if ((b.log || "").trim()) jobs.push(addLog(d, { note: b.log.trim() }));
  } else if (path === "/api/board/remove") {
    const c = cardOf(d);
    jobs.push(write("board", d, { stage: null, updated_at: stamp() }));
    if (c) jobs.push(addLog(d, { from_stage: c.stage, to_stage: null, note: "removed from board" }));
  } else if (path === "/api/terms") {
    const map = (b.map_policy || "unknown").trim().toLowerCase();
    if (!B.map_policies.includes(map)) throw new Error("map_policy must be one of " + B.map_policies.join(", "));
    const raw = String(b.dealer_margin_pct || "").trim().replace(/%$/, "");
    const margin = raw ? Number(raw) : null;
    if (raw && !isFinite(margin)) throw new Error("Dealer margin must be a number, like 32");
    const by = (b.verified_by || "").trim() || null;
    jobs.push(write("terms", d, { domain: d, dealer_margin_pct: margin, dealer_pricing: b.dealer_pricing || null, map_policy: map,
      min_order: b.min_order || null, application_url: b.application_url || null, notes: b.notes || null, source: b.source || null,
      verified_by: by, verified_at: by ? stamp() : null }));
  } else if (path === "/api/contacts") {
    checkContact(b.kind, b.value, b.source);
    jobs.push(write("contacts", "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
      { domain: d, kind: b.kind, label: b.label || "", value: b.value.trim(), source: b.source || "", added_by: "online", added_at: stamp() }));
  } else if (path === "/api/contacts/delete") {
    const id = String(b.id);
    jobs.push(id.startsWith("w:") ? write("contacts", id.slice(2), null) : write("hidden", "c" + id, { at: stamp() }));
  } else throw new Error("not found");
  await Promise.all(jobs);
  return { ok: true };
}

async function api(path, body) {
  const url = new URL(path, "https://hq.local");
  return body ? post(url.pathname, body) : get(url.pathname, url.searchParams);
}
function localApi() {}
"""
