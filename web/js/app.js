import { T } from "./i18n.js";
import { TOPICS, matchTopic } from "./data.js";
import * as API from "./api.js";
import { API_MODE } from "./config.js";

// ---------- State & helpers ----------
const MOODS = ["body", "happy", "thinking", "found", "sorry"];
const MASCOT = {};
const state = { rid: 0, lang: "fr", thread: null, proof: null, check: null, draft: null };
const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const wait = (ms) => new Promise((r) => setTimeout(r, reduce ? 0 : ms));
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const other = (lang) => (lang === "fr" ? "ar" : "fr");
const el = (html) => {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
};
const fillHTML = (text) => esc(text).replace(/\[[^\]]*\]/g, (m) => `<span class="fill">${m}</span>`);
const scrollTo = (node) => node && node.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "nearest" });

const ICONS = {
  ask: '<path d="M4 5h16v11H9l-5 4v-4H4z"/>',
  check: '<path d="M6 3h8l4 4v14H6z"/><path d="M9 13l2 2 4-4"/>',
  draft: '<path d="M4 20l4-1L19 8l-3-3L5 16z"/><path d="M14 6l3 3"/>',
  gazette: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  book: '<path d="M4 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v12a2 2 0 0 1 2-2h6z"/>',
  bookmark: '<path d="M7 4h10v16l-5-4-5 4z"/>',
  send: '<path d="M4 12l16-8-6 16-2-6z"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5M5 20h14"/>',
  download: '<path d="M12 4v12M7 11l5 5 5-5M5 20h14"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/>',
};
const icon = (name, cls = "ico") =>
  `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;

// Mascot: approved artwork, animated by state
const ANIM = { idle: "anim-idle", think: "anim-think", thinkBody: "anim-think-body", found: "anim-found", happy: "anim-happy", sorry: "anim-sorry" };
function mascotHTML(mood, { size = "head", anim = "" } = {}) {
  return `<div class="mascot mascot--${size} ${ANIM[anim] || ""}" data-mascot="${mood}" role="img" aria-label="Maître Sanad">${MASCOT[mood] || ""}</div>`;
}
function setMascot(id, mood, size, anim) {
  const node = document.getElementById(id);
  if (node) node.innerHTML = mascotHTML(mood, { size, anim });
}

// Text appears word by word, like a live answer
async function stream(node, text, rid) {
  node.textContent = "";
  if (reduce) {
    node.textContent = text;
    return true;
  }
  node.classList.add("caret");
  for (const piece of text.split(/(\s+)/)) {
    if (rid !== state.rid) {
      node.classList.remove("caret");
      return false;
    }
    node.append(piece);
    if (piece.trim()) await wait(42);
  }
  node.classList.remove("caret");
  return true;
}

// Print-to-PDF: opens a clean page and the system dialog, where the user chooses "Enregistrer au format PDF"
function printPDF(lang, title, bodyHTML) {
  const w = window.open("", "_blank");
  if (!w) return;
  w.document.write(`<!DOCTYPE html><html lang="${lang}" dir="${T[lang].dir}"><head><meta charset="utf-8"><title>${esc(title)}</title>
  <link href="https://fonts.googleapis.com/css2?family=Amiri:wght@400;700&family=Vazirmatn:wght@400;500;700&display=swap" rel="stylesheet">
  <style>
    body{font-family:Vazirmatn,Amiri,serif;color:#24160D;max-width:680px;margin:40px auto;padding:0 24px;line-height:1.9}
    h1{font-size:24px;margin:0 0 18px;border-bottom:2px solid #24160D;padding-bottom:10px}
    h2{font-size:13px;margin:20px 0 2px;color:#6B5444;font-weight:500}
    p{font-family:Amiri,serif;font-size:18px;margin:0 0 4px}
    .foot{margin-top:28px;font-size:12px;color:#6B5444;border-top:1px solid #D8C5B0;padding-top:10px}
    .fill{background:#FCEBC2}
    @page{margin:18mm}
  </style></head><body>${bodyHTML}<p class="foot">${esc(T[lang].footer)}</p></body></html>`);
  w.document.close();
  setTimeout(() => w.print(), 500);
}

// ---------- Chrome (header, footer) ----------
function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, qs = ""] = raw.split("?");
  const [lang = "fr", page = "home"] = path.split("/");
  return {
    lang: lang === "ar" ? "ar" : "fr",
    page: ["ask", "check", "draft", "about"].includes(page) ? page : "home",
    params: new URLSearchParams(qs),
  };
}

function renderChrome({ lang, page }) {
  const t = T[lang];
  const ot = other(lang);
  document.documentElement.lang = lang;
  document.documentElement.dir = t.dir;
  document.title = `${t.brand} · ${t.tagline}`;
  const otherHref = page === "home" ? `#/${ot}` : `#/${ot}/${page}`;
  $("#siteHeader").innerHTML = `
    <a class="brand" href="#/${lang}">
      <span class="brand-badge">${MASCOT.happy || ""}</span>
      <span><span class="brand-name">${esc(t.brand)}</span><span class="brand-tag">${esc(t.tagline)}</span></span>
    </a>
    <nav class="nav" aria-label="Navigation">
      ${["ask", "check", "draft", "about"]
        .map((p) => `<a href="#/${lang}/${p}" ${page === p ? 'aria-current="page"' : ""}>${esc(t.nav[p])}</a>`)
        .join("")}
      <a class="lang-pill" href="${otherHref}" lang="${ot}" aria-label="${esc(t.langLabel)}">${esc(t.langSwitch)}</a>
    </nav>`;
  $("#siteFooter").innerHTML = `<span>${esc(API_MODE === "live" ? t.footerLive : t.footer)}</span>`;
}

// ---------- Home ----------
function renderHome(lang) {
  const t = T[lang].home;
  const [l1, l2] = t.h1.split("\n");
  $("#app").innerHTML = `
  <section class="hero page-enter">
    <div>
      <h1 class="h1">${esc(l1)}<br>${esc(l2)}</h1>
      <p class="lead">${esc(t.sub)}</p>
      <form class="search" id="homeForm" role="search">
        <input name="q" type="text" placeholder="${esc(t.placeholder)}" aria-label="${esc(t.placeholder)}" autocomplete="off">
        <button class="send-btn" type="submit" aria-label="${esc(t.send)}">${icon("send")}</button>
      </form>
      <p class="caption examples-title">${esc(t.examplesTitle)}</p>
      <div class="examples">
        ${t.examples.map((e, i) => `<a class="chip chip--example" href="#/${lang}/ask?t=${TOPICS[i + 1].id}">${esc(e)}</a>`).join("")}
      </div>
    </div>
    <div class="hero-art">${mascotHTML("body", { size: "body", anim: "idle" })}</div>
  </section>

  <section class="section">
    <h2 class="section-title">${esc(t.whatTitle)}</h2>
    <div class="cards-3">
      ${t.cards
        .map(
          (c, i) => `
        <a class="card card-link" href="#/${lang}/${c.href}">
          <span class="card-icon">${icon(["ask", "check", "draft"][i])}</span>
          <h3 class="h3">${esc(c.title)}</h3>
          <p class="muted" style="margin:0">${esc(c.text)}</p>
          <span class="btn btn--small" style="align-self:flex-start;margin-top:8px">${esc(c.btn)}</span>
        </a>`
        )
        .join("")}
    </div>
  </section>

  <section class="section band">
    <div>
      <h2 class="h2">${esc(t.bandTitle)}</h2>
      <p>${esc(t.bandText)}</p>
    </div>
    <ol class="steps">
      ${t.bandSteps.map((s, i) => `<li><span class="num">${i + 1}</span>${esc(s)}</li>`).join("")}
    </ol>
  </section>`;

  $("#homeForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = new FormData(e.currentTarget).get("q").trim();
    location.hash = q ? `#/${lang}/ask?q=${encodeURIComponent(q)}` : `#/${lang}/ask`;
  });
}

// ---------- Ask ----------
function renderAsk(route, rid) {
  const { lang, params } = route;
  const t = T[lang].ask;
  $("#app").innerHTML = `
  <div class="ask-layout page-enter">
    <section class="ask-main">
      <div class="thread" id="thread" aria-live="polite"></div>
      <form class="search ask-bar" id="askForm" role="search">
        <input name="q" type="text" placeholder="${esc(t.placeholder)}" aria-label="${esc(t.placeholder)}" autocomplete="off">
        <button class="send-btn" type="submit" aria-label="${esc(t.send)}">${icon("send")}</button>
      </form>
    </section>
    <aside class="card card--flat proof" id="proof"></aside>
  </div>`;
  state.thread = $("#thread");
  state.proof = $("#proof");
  renderProofEmpty(lang);

  $("#askForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = new FormData(e.currentTarget).get("q").trim();
    if (!v) return;
    e.currentTarget.reset();
    runAsk(lang, v, state.rid);
  });

  const topic = params.get("t") ? TOPICS.find((x) => x.id === params.get("t")) : null;
  const q = params.get("q");
  if (topic) runAsk(lang, topic.q[lang], rid);
  else if (q) runAsk(lang, q, rid);
  else renderEmptyAsk(lang);
}

function renderEmptyAsk(lang) {
  state.thread.append(
    el(`<div class="msg page-enter" data-empty="1">
      <div class="msg-avatar">${mascotHTML("happy", { anim: "happy" })}</div>
      <div class="card card--flat answer-card">
        <p class="answer-summary" style="font-size:19px">${esc(T[lang].home.placeholder)}</p>
        <p class="muted" style="margin:0">${esc(T[lang].ask.placeholder)}</p>
      </div>
    </div>`)
  );
}

function renderProofEmpty(lang) {
  const t = T[lang].ask;
  state.proof.innerHTML = `
    <div class="proof-head">
      <div class="proof-title">${icon("gazette")}<div><h2 class="h3" style="margin:0">${esc(t.proofTitle)}</h2><span class="caption">${esc(t.journal)}</span></div></div>
    </div>
    <div class="proof-sheet"><p style="margin:0;font-family:var(--font-body);font-size:15px;color:var(--ink-600)">${esc(t.proofHint)}</p></div>`;
}

// res: an answer from API.ask (see docs/api-contract.md)
function renderProof(lang, res, hit) {
  const t = T[lang].ask;
  // live mode: each passage carries `url`, the gazette PDF at its page
  const pdf = res.passages[hit]?.url || "https://www.joradp.dz";
  const journal = res.passages[hit]?.journal || t.journal;
  state.proof.innerHTML = `
    <div class="proof-head">
      <div class="proof-title">${icon("gazette")}<div><h2 class="h3" style="margin:0">${esc(t.proofTitle)}</h2><span class="caption">${esc(journal)}</span></div></div>
      <a class="btn btn--small" href="${esc(pdf)}" target="_blank" rel="noopener noreferrer">${icon("external")} ${esc(t.proofOpen)}</a>
    </div>
    <div class="proof-sheet">
      ${Object.entries(res.passages)
        .map(([p, v]) => `<div class="passage ${p === hit ? "is-hit" : ""}"><span class="passage-ref">${esc(v.ref)}</span>${esc(v.text)}</div>`)
        .join("")}
    </div>
    <p class="proof-hint">${esc(t.proofHint)}</p>`;
}

function activate(lang, res, p, msg) {
  if (msg) {
    msg.querySelectorAll(".detail").forEach((d) => d.classList.remove("is-active"));
    msg.querySelectorAll("[data-p]").forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.p === p)));
    msg.querySelector(`[data-p="${p}"]`)?.closest(".detail")?.classList.add("is-active");
  }
  renderProof(lang, res, p);
}

async function runAsk(lang, text, rid) {
  const t = T[lang].ask;
  const thread = state.thread;
  if (!thread) return;
  thread.querySelector("[data-empty]")?.remove();
  thread.append(el(`<div class="bubble-user page-enter">${esc(text)}</div>`));

  const thinking = el(`
    <div class="msg page-enter">
      <div class="msg-avatar">${mascotHTML("thinking", { anim: "think" })}</div>
      <div class="card card--flat thinking-card">
        <span class="label">${esc(t.thinking)}<span class="loading-dots"><i></i><i></i><i></i></span></span>
        <ol class="steps-live">${t.steps.map((s) => `<li><span class="tick"></span>${esc(s)}</li>`).join("")}</ol>
      </div>
    </div>`);
  thread.append(thinking);
  scrollTo(thinking);

  // The request starts now; the steps play while it runs.
  const pending = API.ask(lang, text).then(
    (res) => ({ res }),
    (err) => ({ err })
  );
  for (const li of [...thinking.querySelectorAll("li")]) {
    if (rid !== state.rid) return;
    li.classList.add("is-now");
    await wait(700);
    if (rid !== state.rid) return;
    li.classList.remove("is-now");
    li.classList.add("is-done");
    li.querySelector(".tick").textContent = "✓";
  }
  const { res, err } = await pending;
  await wait(250);
  if (rid !== state.rid) return;
  thinking.remove();

  if (err) return renderError(lang, t.error, rid);
  if (res.refused) return renderRefusal(lang, rid);
  return renderAnswer(lang, res, rid);
}

function renderError(lang, message) {
  state.thread.append(
    el(`<div class="msg page-enter">
      <div class="msg-avatar">${mascotHTML("sorry", { anim: "sorry" })}</div>
      <div class="card card--flat answer-card"><p class="answer-summary" style="font-size:18px">${esc(message)}</p></div>
    </div>`)
  );
}

async function renderAnswer(lang, res, rid) {
  const t = T[lang].ask;
  const n = Object.keys(res.passages).length;
  const msg = el(`
    <div class="msg page-enter">
      <div class="msg-avatar">${mascotHTML("found", { anim: "found" })}</div>
      <div class="card card--flat answer-card">
        <div class="answer-head">
          <span class="stamp stamp--verified">${esc(t.stampVerified)}</span>
          <span class="found-meta">${esc(t.found(n))}</span>
        </div>
        <span class="label">${esc(t.summaryLabel)}</span>
        <p class="answer-summary"></p>
        <hr class="divider">
        <span class="label">${esc(t.detailsLabel)}</span>
        <div class="details"></div>
        <div class="answer-actions">
          <a class="btn btn--small" href="#/${other(lang)}/ask?q=${encodeURIComponent(res.question_translated)}">${icon("book")} ${esc(t.translate)}</a>
          <button class="btn btn--ghost btn--small" type="button" data-copy>${icon("copy")} ${esc(t.copy)}</button>
        </div>
      </div>
    </div>`);
  msg._answer = res;
  state.thread.append(msg);
  scrollTo(msg);
  activate(lang, res, res.details[0].passage_id, msg);

  if (!(await stream($(".answer-summary", msg), res.summary, rid))) return;
  for (const d of res.details) {
    const box = el(`<div class="detail is-in"><p></p></div>`);
    $(".details", msg).append(box);
    if (!(await stream(box.querySelector("p"), d.text, rid))) return;
    box.append(
      el(`<button class="chip chip--ref" type="button" data-p="${esc(d.passage_id)}" aria-pressed="false">${icon("bookmark")} ${esc(res.passages[d.passage_id].ref)}</button>`)
    );
    await wait(180);
    if (rid !== state.rid) return;
  }
  activate(lang, res, res.details[0].passage_id, msg);
}

async function renderRefusal(lang, rid) {
  const t = T[lang].ask;
  const others = TOPICS.filter((tp) => tp.id !== "trial");
  const msg = el(`
    <div class="msg page-enter">
      <div class="msg-avatar">${mascotHTML("sorry", { anim: "sorry" })}</div>
      <div class="card card--flat answer-card">
        <div class="answer-head"><span class="stamp stamp--missing">${esc(t.stampMissing)}</span></div>
        <p class="answer-summary" data-s></p>
        <p class="muted" data-r style="margin:0"></p>
        <div class="refusal-chips">
          ${others.map((tp, i) => `<button class="chip chip--example" type="button" data-ask="${tp.id}">${esc(t.refusedChips[i])}</button>`).join("")}
        </div>
      </div>
    </div>`);
  state.thread.append(msg);
  scrollTo(msg);
  renderProofEmpty(lang);
  if (!(await stream($("[data-s]", msg), t.refusedTitle, rid))) return;
  await stream($("[data-r]", msg), t.refusedText, rid);
}

// ---------- Article viewer (modal) ----------
async function openPassage(lang, id, fix) {
  const t = T[lang].ask;
  const c = T[lang].check;
  const dlg = $("#modal");
  let pas;
  try {
    pas = await API.passage(lang, id);
  } catch {
    pas = { ref: "", text: t.error };
  }
  dlg.innerHTML = `
    <div class="modal-head">
      <div class="proof-title">${icon("gazette")}<div><h2 class="h3" id="modalTitle" style="margin:0">${esc(t.proofTitle)}</h2><span class="caption">${esc(pas.journal || t.journal)}</span></div></div>
      ${pas.url ? `<a class="btn btn--small" href="${esc(pas.url)}" target="_blank" rel="noopener noreferrer">${icon("external")} ${esc(t.proofOpen)}</a>` : ""}
    </div>
    <div class="proof-sheet" style="margin-top:0">
      <div class="passage is-hit"><span class="passage-ref">${esc(pas.ref)}</span>${esc(pas.text)}</div>
    </div>
    ${fix ? `<div class="fix" style="margin-top:16px"><span class="label">${esc(c.proposed)}</span><p class="fix-text">${esc(fix)}</p></div>` : ""}
    <div style="display:flex;justify-content:flex-end;margin-top:18px"><button class="btn btn--small" type="button" data-close>${esc(c.closeBtn)}</button></div>`;
  dlg.showModal();
}

// ---------- Check ----------
function renderCheck(lang, rid) {
  const C = T[lang].check;
  $("#app").innerHTML = `
  <section class="page-enter">
    <div class="banner">
      <div id="bannerMascot">${mascotHTML("thinking", { anim: "think" })}</div>
      <div>
        <h1 class="banner-title" id="bannerTitle">${esc(C.initialTitle)}</h1>
        <p class="muted" id="bannerSub" style="margin:6px 0 0">${esc(C.initialSub)}</p>
      </div>
      <div class="banner-actions">
        <button class="btn btn--primary" id="dlBtn" type="button" disabled>${icon("download")} ${esc(C.downloadPdf)}</button>
      </div>
    </div>

    <div class="upload">
      <div>
        <p style="margin:0 0 4px;color:var(--ink)">${esc(C.uploadText)}</p>
        <span class="caption">${esc(C.uploadHint)}</span>
      </div>
      <div class="upload-actions">
        <label class="btn btn--primary btn--small" for="fileIn">${icon("upload")} ${esc(C.uploadBtn)}</label>
        <button class="btn btn--small" id="sampleBtn" type="button">${esc(C.sampleBtn)}</button>
        <input id="fileIn" type="file" accept=".pdf,.doc,.docx,.txt" hidden>
      </div>
    </div>
    <div class="progress" id="prog" hidden><span></span></div>

    <div class="check-layout" style="margin-top:24px">
      <article class="card doc">
        <div class="doc-head">
          <h2 class="doc-title" id="docTitle">${esc(C.docTitle)}</h2>
          <div class="legend">
            <span><i class="dot" style="background:var(--olive-600)"></i>${esc(C.legendOk)}</span>
            <span><i class="dot" style="background:var(--amber-600)"></i>${esc(C.legendMissing)}</span>
            <span><i class="dot" style="background:var(--brick-600)"></i>${esc(C.legendBad)}</span>
          </div>
        </div>
        <div id="clauses"></div>
      </article>
      <aside class="findings">
        <h2 class="h2" id="findTitle"></h2>
        <div id="findings"></div>
      </aside>
    </div>
  </section>`;

  state.check = { lang, decisions: {}, clauses: [], findings: [], analysed: false, name: null };
  renderClauses();
  $("#fileIn").addEventListener("change", (e) => {
    const f = e.target.files[0];
    if (f) analyse(lang, f, f.name, rid);
  });
  $("#sampleBtn").addEventListener("click", () => analyse(lang, null, C.sampleName, rid));
}

function countOpen() {
  const s = state.check;
  return s.findings.length - Object.keys(s.decisions).length;
}

async function analyse(lang, file, name, rid) {
  const C = T[lang].check;
  const s = state.check;
  const bar = $("#prog");
  const span = bar.querySelector("span");
  s.name = name;
  s.analysed = false;
  bar.hidden = false;
  span.style.width = "0%";
  $("#dlBtn").disabled = true;
  $("#bannerTitle").textContent = `${C.uploading} ${name}…`;
  $("#bannerSub").textContent = "";
  setMascot("bannerMascot", "thinking", "head", "think");

  const pending = API.check(lang, file).then(
    (res) => ({ res }),
    (err) => ({ err })
  );
  for (let p = 25; p <= 100; p += 25) {
    if (rid !== state.rid) return;
    span.style.width = p + "%";
    await wait(300);
  }
  const { res, err } = await pending;
  if (rid !== state.rid) return;
  bar.hidden = true;
  if (err) {
    $("#bannerTitle").textContent = T[lang].ask.error;
    $("#bannerSub").textContent = "";
    setMascot("bannerMascot", "sorry", "head", "sorry");
    return;
  }
  s.analysed = true;
  s.clauses = res.clauses;
  s.findings = res.findings;
  s.decisions = {};
  $("#docTitle").textContent = C.docTitle;
  renderClauses();
  renderFindings();
  $("#dlBtn").disabled = false;
  await updateBanner(true, rid);
}

async function updateBanner(animate, rid) {
  const C = T[state.check.lang].check;
  const open = countOpen();
  setMascot("bannerMascot", open > 0 ? "found" : "happy", "head", open > 0 ? "found" : "happy");
  const title = open > 0 ? C.bannerIssues(open) : C.bannerOk;
  if (animate) {
    if (!(await stream($("#bannerTitle"), title, rid))) return;
  } else {
    $("#bannerTitle").textContent = title;
  }
  $("#bannerSub").textContent = C.bannerSub(open);
}

function renderClauses() {
  const s = state.check;
  const C = T[s.lang].check;
  if (!s.analysed) {
    $("#clauses").innerHTML = `<p class="muted" style="margin:0">${esc(C.emptyDoc)}</p>`;
    return;
  }
  $("#clauses").innerHTML = s.clauses
    .map((c, i) => {
      const cls = c.status === "missing" ? "clause--missing" : c.status === "bad" ? "clause--bad" : "clause--ok";
      const fi = s.findings.findIndex((f) => f.clause_index === i);
      let body = `<p>${esc(c.text || "")}</p>`;
      if (c.status === "missing") body = `<p>${esc(C.missingText)}</p><button class="link-fix" type="button" data-finding="${fi}">${esc(C.missingFix)}</button>`;
      else if (c.status === "bad") body = `<p>${esc(c.text)}</p><button class="link-fix" type="button" data-finding="${fi}">${esc(C.viewArticle)}</button>`;
      return `<div class="clause ${cls}"><div class="clause-label">${esc(c.n)}</div>${body}</div>`;
    })
    .join("");
}

function renderFindings() {
  const s = state.check;
  const C = T[s.lang].check;
  if (!s.analysed) {
    $("#findTitle").textContent = "";
    $("#findings").innerHTML = "";
    return;
  }
  const open = countOpen();
  $("#findTitle").textContent = open > 0 ? C.findingsTitle(open) : C.findingsDone;
  $("#findings").innerHTML = s.findings
    .map((f, i) => {
      const d = s.decisions[i];
      const stamp = f.type === "illegal" ? ["stamp--illegal", C.stampIllegal] : ["stamp--missing", C.stampMissing];
      const foot = d
        ? `<span class="finding-note">${esc(d === "accepted" ? C.accepted : C.ignored)}</span>`
        : `<div style="display:flex;gap:10px;align-items:center">
             <button class="btn btn--primary btn--small" type="button" data-act="accept" data-i="${i}">${esc(C.accept)}</button>
             <button class="btn btn--ghost btn--small" type="button" data-act="ignore" data-i="${i}">${esc(C.ignore)}</button>
           </div>`;
      return `
      <article class="card finding finding--${f.type} ${d ? "is-done" : ""}">
        <div class="finding-top"><span class="stamp ${stamp[0]}">${esc(stamp[1])}</span></div>
        <h3 class="h3">${esc(f.title)}</h3>
        <p>${esc(f.desc)}</p>
        <div class="fix"><span class="label">${esc(C.proposed)}</span><p class="fix-text">${esc(f.fix)}</p></div>
        <div class="finding-foot">
          <button class="chip chip--ref" type="button" data-finding="${i}">${icon("bookmark")} ${esc(f.ref)}</button>
          ${foot}
        </div>
      </article>`;
    })
    .join("");
}

function decide(i, action) {
  const s = state.check;
  const f = s.findings[i];
  if (action === "accept") {
    s.decisions[i] = "accepted";
    s.clauses[f.clause_index] = { n: s.clauses[f.clause_index].n, text: f.fix_text, status: "ok" };
  } else {
    s.decisions[i] = "ignored";
  }
  renderClauses();
  renderFindings();
  updateBanner(false);
}

function downloadContract() {
  const s = state.check;
  const C = T[s.lang].check;
  const body = `<h1>${esc(C.docTitle)}</h1>` + s.clauses.map((c) => `<h2>${esc(c.n)}</h2><p>${esc(c.text || C.missingText)}</p>`).join("");
  printPDF(s.lang, C.docTitle, body);
}

// ---------- Draft ----------
const STEP_STATES = {
  request: ["current", "todo", "todo"],
  questions: ["done", "current", "todo"],
  writing: ["done", "done", "current"],
  done: ["done", "done", "done"],
};

function renderDraft(lang) {
  const D = T[lang].draft;
  state.draft = { a1: null, a2: null, stage: "request", request: "", articles: [] };
  $("#app").innerHTML = `
  <section class="page-enter">
    <nav class="stepper" id="stepper" aria-label="Étapes"></nav>
    <div class="draft-layout">
      <div id="draftLeft"></div>
      <aside class="card preview" id="preview">
        <span class="label">${esc(D.previewLabel)}</span>
        <h2 class="preview-title">${esc(D.previewTitle)}</h2>
        <div id="articles"></div>
        <div id="draftTip"></div>
        <div class="preview-foot">
          <span class="caption" id="draftDone"></span>
          <button class="btn btn--small" id="dlDraft" type="button" disabled>${icon("download")} ${esc(D.downloadPdf)}</button>
        </div>
      </aside>
    </div>
  </section>`;
  renderDraftStage(lang);
}

function renderStepper(lang) {
  const steps = T[lang].draft.steps;
  const st = STEP_STATES[state.draft.stage];
  $("#stepper").innerHTML = steps
    .map((s, i) => {
      const cls = st[i] === "current" ? "is-current" : st[i] === "done" ? "is-done" : "";
      const num = st[i] === "done" ? "✓" : String(i + 1);
      return `<span class="step ${cls}"><span class="num">${num}</span>${esc(s)}</span>${i < steps.length - 1 ? '<span class="step-sep"></span>' : ""}`;
    })
    .join("");
}

function renderDraftStage(lang) {
  const D = T[lang].draft;
  const s = state.draft;
  renderStepper(lang);

  if (s.stage === "request") {
    $("#draftLeft").innerHTML = `
      <div class="msg">
        <div class="msg-avatar">${mascotHTML("happy", { anim: "happy" })}</div>
        <div class="card card--flat">
          <p class="h3" style="margin-bottom:12px">${esc(D.requestLabel)}</p>
          <form id="requestForm">
            <textarea id="reqText" class="textarea" rows="4" placeholder="${esc(D.requestPlaceholder)}">${esc(s.request)}</textarea>
            <p class="caption" style="margin:8px 0 16px">${esc(D.requestHint)}</p>
            <button class="btn btn--primary" type="submit">${esc(D.continueBtn)}</button>
          </form>
        </div>
      </div>`;
    $("#requestForm").addEventListener("submit", (e) => {
      e.preventDefault();
      s.request = $("#reqText").value.trim();
      s.stage = "questions";
      renderDraftStage(lang);
    });
    $("#articles").innerHTML = `<p class="muted" style="margin:0">${esc(D.emptyPreview)}</p>`;
    $("#draftTip").innerHTML = "";
    $("#draftDone").textContent = "";
    $("#dlDraft").disabled = true;
    return;
  }
  drawQuestions(lang);
  if (s.stage === "questions") renderPreview(lang);
}

function drawQuestions(lang) {
  const D = T[lang].draft;
  const s = state.draft;
  const busy = s.stage === "writing";
  const done = s.stage === "done";
  $("#draftLeft").innerHTML = `
    <article class="card card--soft">
      <span class="label">${esc(D.briefLabel)}</span>
      <p class="brief" style="margin:8px 0 0">${esc(s.request || D.brief)}</p>
      <button class="btn btn--ghost btn--small" id="editReq" type="button" style="margin-top:6px" ${busy ? "disabled" : ""}>${esc(D.editBtn)}</button>
    </article>
    <div class="msg" style="margin-top:22px">
      <div class="msg-avatar">${mascotHTML(done ? "happy" : "thinking", { anim: done ? "happy" : "think" })}</div>
      <div class="card card--flat">
        <p class="h3" style="margin-bottom:4px">${esc(done ? D.done : D.askIntro)}</p>
        ${[["a1", D.q1], ["a2", D.q2]]
          .map(
            ([k, q]) => `
          <div class="q-block">
            <p class="h3">${esc(q.label)}</p>
            <div class="q-options">
              ${q.options
                .map(([v, l]) => `<button type="button" class="chip chip--option" data-q="${k}" data-v="${v}" aria-pressed="${s[k] === v}" ${busy ? "disabled" : ""}>${esc(l)}</button>`)
                .join("")}
            </div>
          </div>`
          )
          .join("")}
        <div style="margin-top:22px">
          <button class="btn btn--primary" id="writeBtn" type="button" ${!s.a1 || !s.a2 || busy ? "disabled" : ""}>${esc(busy ? D.writing : D.write)}</button>
        </div>
      </div>
    </div>`;
}

function articleShell(lang, a, body) {
  return `
    <div class="article">
      <span class="clause-label">${esc(a.label)}</span>
      <p>${body}</p>
      <button class="chip chip--ref" type="button" data-open="${esc(a.passage_id)}">${icon("bookmark")} ${esc(T[lang].ask.ref)} · ${esc(a.ref)}</button>
    </div>`;
}

// Preview: the draft is requested again every time an answer changes.
async function renderPreview(lang) {
  const s = state.draft;
  const { articles } = await API.draft(lang, s.request, { a1: s.a1, a2: s.a2 });
  if (state.draft !== s) return;
  s.articles = articles;
  $("#articles").innerHTML = articles.map((a) => articleShell(lang, a, fillHTML(a.text))).join("");
}

async function writeDraft(rid) {
  const lang = state.lang;
  const D = T[lang].draft;
  const s = state.draft;
  s.stage = "writing";
  renderDraftStage(lang);
  $("#dlDraft").disabled = true;
  $("#draftTip").innerHTML = "";
  $("#draftDone").textContent = "";

  const { articles } = await API.draft(lang, s.request, { a1: s.a1, a2: s.a2 });
  if (rid !== state.rid) return;
  s.articles = articles;
  $("#articles").innerHTML = articles.map((a) => articleShell(lang, a, "")).join("");
  const ps = [...$("#articles").querySelectorAll(".article p")];
  for (let i = 0; i < articles.length; i++) {
    if (rid !== state.rid) return;
    if (!(await stream(ps[i], articles[i].text, rid))) return;
    ps[i].innerHTML = fillHTML(articles[i].text);
  }
  if (rid !== state.rid) return;
  s.stage = "done";
  renderStepper(lang);
  drawQuestions(lang);
  $("#draftTip").innerHTML = `<div class="tip">${esc(D.tip)}</div>`;
  $("#draftDone").textContent = D.done;
  $("#dlDraft").disabled = false;
}

function downloadDraft() {
  const lang = state.lang;
  const s = state.draft;
  const D = T[lang].draft;
  const body = `<h1>${esc(D.previewTitle)}</h1>` + s.articles.map((a) => `<h2>${esc(a.label)}</h2><p>${fillHTML(a.text)}</p>`).join("");
  printPDF(lang, D.previewTitle, body);
}

// ---------- About ----------
function renderAbout(lang) {
  const A = T[lang].about;
  $("#app").innerHTML = `
  <section class="page-enter">
    <div class="banner" style="grid-template-columns:auto 1fr">
      <div>${mascotHTML("happy", { anim: "happy" })}</div>
      <div>
        <h1 class="banner-title">${esc(A.title)}</h1>
        <p class="muted" style="margin:8px 0 0">${esc(A.lead)}</p>
      </div>
    </div>
    <div class="about-grid">
      ${A.cards.map((c) => `<article class="card"><h2 class="h3">${esc(c.title)}</h2><p class="muted" style="margin:0">${esc(c.text)}</p></article>`).join("")}
    </div>
    <section class="section">
      <article class="card card--soft">
        <h2 class="h2">${esc(A.limitsTitle)}</h2>
        <ul style="margin:8px 0 0;padding-inline-start:20px;line-height:1.9">
          ${A.limits.map((l) => `<li>${esc(l)}</li>`).join("")}
        </ul>
      </article>
    </section>
  </section>`;
}

// ---------- Router ----------
function render() {
  const route = parseRoute();
  const rid = ++state.rid;
  state.lang = route.lang;
  const dlg = $("#modal");
  if (dlg.open) dlg.close();
  renderChrome(route);
  $("#app").innerHTML = "";
  switch (route.page) {
    case "ask":
      renderAsk(route, rid);
      break;
    case "check":
      renderCheck(route.lang, rid);
      break;
    case "draft":
      renderDraft(route.lang);
      break;
    case "about":
      renderAbout(route.lang);
      break;
    default:
      renderHome(route.lang);
  }
}

// One delegated handler for every interactive element
document.addEventListener("click", (e) => {
  const rid = state.rid;
  const lang = state.lang;
  const dlg = $("#modal");
  if (e.target === dlg || e.target.closest("[data-close]")) return dlg.close();

  const mascot = e.target.closest("[data-mascot]");
  if (mascot) {
    mascot.classList.add("anim-hop");
    mascot.addEventListener("animationend", () => mascot.classList.remove("anim-hop"), { once: true });
    return;
  }
  const ref = e.target.closest("[data-p]");
  if (ref) {
    const msg = ref.closest(".msg");
    if (msg?._answer) activate(lang, msg._answer, ref.dataset.p, msg);
    return;
  }
  const ask = e.target.closest("[data-ask]");
  if (ask) {
    const topic = TOPICS.find((t) => t.id === ask.dataset.ask);
    if (topic) runAsk(lang, topic.q[lang], rid);
    return;
  }
  const copy = e.target.closest("[data-copy]");
  if (copy) {
    const msg = copy.closest(".msg");
    const text = [msg.querySelector(".answer-summary").textContent, ...[...msg.querySelectorAll(".detail p")].map((p) => "- " + p.textContent)].join("\n");
    navigator.clipboard?.writeText(text).then(() => {
      copy.innerHTML = esc(T[lang].ask.copied);
    });
    return;
  }
  const fi = e.target.closest("[data-finding]");
  if (fi) {
    const f = state.check.findings[Number(fi.dataset.finding)];
    return openPassage(lang, f.passage_id, f.fix);
  }
  const open = e.target.closest("[data-open]");
  if (open) return openPassage(lang, open.dataset.open);
  const act = e.target.closest("[data-act]");
  if (act) return decide(Number(act.dataset.i), act.dataset.act);

  const opt = e.target.closest("[data-q]");
  if (opt) {
    const s = state.draft;
    s[opt.dataset.q] = opt.dataset.v;
    drawQuestions(lang);
    renderPreview(lang);
    return;
  }
  if (e.target.closest("#writeBtn")) return writeDraft(rid);
  if (e.target.closest("#editReq")) {
    state.draft.stage = "request";
    return renderDraftStage(lang);
  }
  if (e.target.closest("#dlDraft")) return downloadDraft();
  if (e.target.closest("#dlBtn")) return downloadContract();
});

async function boot() {
  try {
    await Promise.all(
      MOODS.map(async (m) => {
        const res = await fetch(`assets/mascot-${m}.svg`);
        MASCOT[m] = await res.text();
      })
    );
  } catch (err) {
    console.error("Mascot assets failed to load", err);
  }
  window.addEventListener("hashchange", render);
  if (!location.hash) location.hash = "#/fr";
  render();
}

boot();
