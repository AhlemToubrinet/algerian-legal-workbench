import { T } from "./i18n.js?v=6";
import { TOPICS, matchTopic } from "./data.js?v=6";
import * as API from "./api.js?v=6";
import { API_MODE } from "./config.js?v=6";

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
      ${API_MODE === "live" ? `<button class="btn btn--ghost btn--small" id="newChat" type="button" style="margin-top:8px">${esc(HX[lang].newChat)}</button><div id="chatList" style="margin-top:10px"></div>` : ""}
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
  replayHistory(lang, rid).then((n) => {
    if (rid !== state.rid) return;
    if (topic) runAsk(lang, topic.q[lang], rid);
    else if (q) runAsk(lang, q, rid);
    else if (!n) renderEmptyAsk(lang);
  });
}

// Chat history (live mode): the earlier turns of this conversation, as the backend kept them.
const HX = {
  fr: { newChat: "Nouvelle conversation", earlier: "Plus tôt dans cette conversation", noSource: "Pas de source trouvée.",
        docx: "Télécharger le .docx", recent: "Conversations récentes", untitled: "Sans titre",
        revise: "Demander une modification", revisePh: "Ex. : ajoute une clause de confidentialité ; la durée est de 12 mois…",
        reviseBtn: "Modifier le document", revising: "Sanad modifie…", applied: "Modifications demandées",
        noArticles: "Aucun article n'a pu être rédigé pour cette demande." },
  ar: { newChat: "محادثة جديدة", earlier: "في وقت سابق من هذه المحادثة", noSource: "لم يُعثر على مصدر.",
        docx: "تنزيل ملف ‎.docx", recent: "المحادثات الأخيرة", untitled: "بدون عنوان",
        revise: "طلب تعديل", revisePh: "مثال: أضف بند السرية؛ مدة العقد 12 شهرا…",
        reviseBtn: "تعديل الوثيقة", revising: "سند يعدّل…", applied: "التعديلات المطلوبة",
        noArticles: "تعذّر تحرير أي مادة لهذا الطلب." },
};
async function renderChatList(lang) {
  const box = document.getElementById("chatList");
  if (!box) return;
  let list = [];
  try {
    list = (await API.historyList()).filter((c) => c.kind === "ask" && c.turns > 0);
  } catch {
    return;
  }
  if (!list.length) return (box.innerHTML = "");
  const cur = API.conversationId("ask");
  box.innerHTML = `<span class="caption">${esc(HX[lang].recent)}</span>` + list.slice(0, 12).map((c) =>
    `<button class="chip${c.conversation_id === cur ? " chip--ref" : ""}" type="button" data-conv="${esc(c.conversation_id)}"
      style="display:block;margin-top:6px;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.title || HX[lang].untitled)}</button>`).join("");
}

async function replayHistory(lang, rid) {
  if (API_MODE !== "live" || !state.thread) return 0;
  renderChatList(lang);
  let h;
  try {
    h = await API.history(API.conversationId("ask"));
  } catch {
    return 0;
  }
  const turns = (h && h.turns) || [];
  if (rid !== state.rid || !turns.length) return 0;
  state.thread.append(el(`<p class="caption" style="text-align:center">${esc(HX[lang].earlier)}</p>`));
  for (const turn of turns) {
    if (turn.role === "user") {
      state.thread.append(el(`<div class="bubble-user">${esc(turn.text)}</div>`));
    } else {
      const details = (turn.details || []).map((d) => `<p class="muted" style="margin:4px 0 0">• ${esc(d)}</p>`).join("");
      state.thread.append(
        el(`<div class="msg"><div class="msg-avatar">${mascotHTML(turn.refused ? "sorry" : "found")}</div>
          <div class="card card--flat answer-card"><p class="answer-summary">${esc(turn.refused ? HX[lang].noSource : turn.text)}</p>${details}</div></div>`)
      );
    }
  }
  return turns.length;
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
async function openPassage(lang, id, fix, data) {
  const t = T[lang].ask;
  const c = T[lang].check;
  const dlg = $("#modal");
  let pas = data;                     // Check sends the passage with its answer: no second request
  if (!pas) {
    try {
      pas = await API.passage(lang, id);
    } catch {
      pas = { ref: "", text: t.error };
    }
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
// The result comes from API.check (agentic/check/view.py in live mode):
// { refused, summary, stats, clauses: [{n, text, status, findings}], findings: [...], passages: {...},
//   recommendations: [...], revision: {title, markdown, refined, changes, notes, file} | null, document_name }
const CHECK_TYPES = ["illegal", "missing", "verify", "ok"];
const STAMP = { illegal: "stamp--illegal", missing: "stamp--missing", verify: "stamp--unchecked", ok: "stamp--verified" };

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
      <div class="banner-actions" id="bannerActions"></div>
    </div>

    <form class="upload upload--check" id="uploadBox">
      <div class="upload-main">
        <div class="upload-file">
          <span class="upload-ico">${icon("upload")}</span>
          <div>
            <p style="margin:0 0 2px;color:var(--ink)" id="fileLabel">${esc(C.uploadText)}</p>
            <span class="caption">${esc(C.uploadHint)}</span>
          </div>
        </div>
        <div class="upload-actions">
          <label class="btn btn--small" for="fileIn">${icon("upload")} ${esc(C.uploadBtn)}</label>
          <button class="btn btn--ghost btn--small" id="sampleBtn" type="button">${esc(C.sampleBtn)}</button>
          <input id="fileIn" type="file" accept=".pdf,.docx,.txt" hidden>
        </div>
      </div>
      <label class="instr">
        <span class="label">${esc(C.instructionLabel)}</span>
        <input class="input" id="instrIn" type="text" placeholder="${esc(C.instructionHint)}">
      </label>
      <div class="upload-go">
        <button class="btn btn--primary" id="goBtn" type="submit" disabled>${icon("check")} ${esc(C.analyseBtn)}</button>
      </div>
    </form>

    <div id="checkProgress" hidden></div>
    <div id="checkResult"></div>
  </section>`;

  state.check = { lang, rid, file: null, res: null, filter: "issues", tab: "analysis", focus: null };
  const box = $("#uploadBox");
  const pick = (f) => {
    if (!f) return;
    state.check.file = f;
    $("#fileLabel").textContent = f.name;
    $("#goBtn").disabled = false;
  };
  $("#fileIn").addEventListener("change", (e) => pick(e.target.files[0]));
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("is-drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("is-drag"));
  box.addEventListener("drop", (e) => {
    e.preventDefault();
    box.classList.remove("is-drag");
    pick(e.dataTransfer.files[0]);
  });
  box.addEventListener("submit", (e) => {
    e.preventDefault();
    const f = state.check.file;
    if (f) analyse(lang, f, f.name, rid);
  });
  $("#sampleBtn").addEventListener("click", () => analyse(lang, null, C.sampleName, rid));
}

async function analyse(lang, file, name, rid) {
  const C = T[lang].check;
  const s = state.check;
  s.res = null;
  $("#checkResult").innerHTML = "";
  $("#bannerActions").innerHTML = "";
  $("#goBtn").disabled = true;
  $("#sampleBtn").disabled = true;
  $("#bannerTitle").textContent = `${C.uploading} ${name}…`;
  $("#bannerSub").textContent = C.waitSub;
  setMascot("bannerMascot", "thinking", "head", "think");

  // Live steps: the real check takes 1-3 minutes, so the steps advance on a timer while we wait.
  const prog = $("#checkProgress");
  prog.hidden = false;
  prog.innerHTML = `
    <div class="card card--soft check-wait">
      <div class="progress progress--busy"><span></span></div>
      <ul class="steps-live">${C.analysisSteps.map((t, i) => `<li data-step="${i}"><span class="tick"></span>${esc(t)}</li>`).join("")}</ul>
      <span class="caption" id="elapsed"></span>
    </div>`;
  const t0 = Date.now();
  const marks = [0, 8, 25, 70];                 // seconds after which each step is shown as current
  const tick = () => {
    const sec = Math.round((Date.now() - t0) / 1000);
    const now = marks.filter((m) => sec >= m).length - 1;
    prog.querySelectorAll("[data-step]").forEach((li, i) => {
      li.classList.toggle("is-done", i < now);
      li.classList.toggle("is-now", i === now);
      li.querySelector(".tick").textContent = i < now ? "✓" : "";
    });
    const el = $("#elapsed");
    if (el) el.textContent = C.elapsed(sec);
  };
  tick();
  const timer = setInterval(tick, 1000);

  let res, err;
  try {
    res = await API.check(lang, file, $("#instrIn").value.trim());
  } catch (e) {
    err = e;
  }
  clearInterval(timer);
  if (rid !== state.rid) return;
  prog.hidden = true;
  $("#goBtn").disabled = !s.file;
  $("#sampleBtn").disabled = false;

  if (err || !res || res.refused) {
    $("#bannerTitle").textContent = err ? T[lang].ask.error : C.refusedTitle;
    $("#bannerSub").textContent = (res && res.message) || (err ? C.errorSub : "");
    setMascot("bannerMascot", "sorry", "head", "sorry");
    return;
  }
  s.res = res;
  s.name = res.document_name || name;
  const issues = res.findings.filter((f) => f.type === "illegal" || f.type === "missing").length;
  s.filter = issues ? "issues" : "all";
  s.tab = "analysis";
  renderResult();
  setMascot("bannerMascot", issues ? "found" : "happy", "head", issues ? "found" : "happy");
  const title = issues ? C.bannerIssues(issues) : C.bannerOk;
  if (await stream($("#bannerTitle"), title, rid)) {
    $("#bannerSub").textContent = res.fallback ? C.fallbackSub : C.bannerSub(issues);
  }
}

function renderResult() {
  const s = state.check;
  const C = T[s.lang].check;
  const r = s.res;
  const n = r.stats?.findings || {};
  const tile = (key, count, label) => `
    <button class="stat stat--${key} ${s.filter === key ? "is-on" : ""}" type="button" data-filter="${key}" aria-pressed="${s.filter === key}">
      <span class="stat-num">${count}</span><span class="stat-label">${esc(label)}</span>
    </button>`;
  $("#bannerActions").innerHTML = r.revision
    ? `<button class="btn btn--primary btn--small" type="button" data-tab="revision">${icon("draft")} ${esc(C.seeRevision)}</button>`
    : "";
  $("#checkResult").innerHTML = `
    <div class="card check-summary">
      <div class="check-summary-text">
        <span class="label">${esc(C.summaryLabel)} · ${esc(s.name || "")}</span>
        <p>${esc(r.summary || C.noSummary)}</p>
      </div>
      <div class="stats">
        ${tile("illegal", n.illegal || 0, C.statIllegal)}
        ${tile("missing", n.missing || 0, C.statMissing)}
        ${tile("verify", n.verify || 0, C.statVerify)}
        ${tile("ok", n.ok || 0, C.statOk)}
      </div>
    </div>

    <div class="tabs" role="tablist">
      <button class="tab ${s.tab === "analysis" ? "is-on" : ""}" role="tab" type="button" data-tab="analysis">${icon("check")} ${esc(C.tabAnalysis)}</button>
      <button class="tab ${s.tab === "revision" ? "is-on" : ""}" role="tab" type="button" data-tab="revision" ${r.revision ? "" : "disabled"}>${icon("draft")} ${esc(C.tabRevision)}</button>
      <button class="tab ${s.tab === "report" ? "is-on" : ""}" role="tab" type="button" data-tab="report" ${r.report_markdown ? "" : "disabled"}>${icon("gazette")} ${esc(C.tabReport)}</button>
    </div>
    <div id="tabBody"></div>`;
  renderTab();
}

function renderTab() {
  const s = state.check;
  if (s.tab === "revision") return renderRevision();
  if (s.tab === "report") return renderReport();
  renderAnalysis();
}

function visible(f) {
  const want = state.check.filter;
  if (want === "all") return true;
  if (want === "issues") return f.type === "illegal" || f.type === "missing";
  return f.type === want;
}

function renderAnalysis() {
  const s = state.check;
  const C = T[s.lang].check;
  const r = s.res;
  const shown = r.findings.map((f, i) => [f, i]).filter(([f]) => visible(f));
  const filters = ["issues", "all", ...CHECK_TYPES]
    .map((k) => `<button class="chip chip--option" type="button" data-filter="${k}" aria-pressed="${s.filter === k}">${esc(C.filters[k])}</button>`)
    .join("");
  $("#tabBody").innerHTML = `
    <div class="check-layout">
      <article class="card doc">
        <div class="doc-head">
          <h2 class="doc-title">${esc(C.docTitleLive)}</h2>
          <div class="legend">
            <span><i class="dot" style="background:var(--brick-600)"></i>${esc(C.legendBad)}</span>
            <span><i class="dot" style="background:var(--amber-600)"></i>${esc(C.legendMissing)}</span>
            <span><i class="dot" style="background:var(--ink-400)"></i>${esc(C.legendVerify)}</span>
            <span><i class="dot" style="background:var(--olive-600)"></i>${esc(C.legendOk)}</span>
          </div>
        </div>
        <div id="clauses">${r.clauses.map(clauseHTML).join("")}</div>
      </article>
      <aside class="findings">
        <div class="findings-head">
          <h2 class="h2" style="margin:0">${esc(C.findingsLive(shown.length))}</h2>
          <div class="filters">${filters}</div>
        </div>
        <div id="findings">${shown.length ? shown.map(([f, i]) => findingHTML(f, i)).join("") : `<p class="muted">${esc(C.noFindings)}</p>`}</div>
        ${r.recommendations?.length ? `
        <div class="card card--soft reco">
          <span class="label">${esc(C.recoTitle)}</span>
          <ul>${r.recommendations.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        </div>` : ""}
      </aside>
    </div>`;
}

function clauseHTML(c, ci) {
  const C = T[state.check.lang].check;
  const cls = { bad: "clause--bad", missing: "clause--missing", verify: "clause--verify", ok: "clause--ok" }[c.status] || "clause--neutral";
  const focus = state.check.focus === ci ? "is-focus" : "";
  const link = c.findings.length
    ? `<button class="link-fix" type="button" data-goto="${c.findings[0]}">${esc(c.status === "ok" ? C.seeWhy : C.seeFinding)} (${c.findings.length})</button>`
    : "";
  const body = c.text === null ? `<p>${esc(C.missingClause)}</p>` : `<p>${esc(c.text)}</p>`;
  return `<div class="clause ${cls} ${focus}" id="clause-${ci}" ${c.findings.length ? `data-goto="${c.findings[0]}"` : ""}>
    <div class="clause-label">${esc(c.n)}</div>${body}${link}</div>`;
}

function findingHTML(f, i) {
  const C = T[state.check.lang].check;
  const refs = (f.refs || []).length
    ? f.refs.map((x) => `<button class="chip chip--ref" type="button" data-passage="${esc(x.passage_id)}" data-fi="${i}">${icon("bookmark")} ${esc(x.ref)}</button>`).join("")
    : `<span class="caption">${esc(C.noSource)}</span>`;
  return `
    <article class="card finding finding--${f.type} ${state.check.focus === f.clause_index ? "is-focus" : ""}" id="finding-${i}">
      <div class="finding-top">
        <span class="stamp ${STAMP[f.type]}">${esc(C.stamp[f.type])}</span>
        ${f.clause_index !== null && f.clause_index !== undefined ? `<button class="link-fix link-fix--plain" type="button" data-clause="${f.clause_index}">${esc(C.seeInDoc)}</button>` : ""}
      </div>
      <h3 class="h3">${esc(f.title)}</h3>
      ${f.quote ? `<blockquote class="quote">${esc(f.quote)}</blockquote>` : ""}
      ${f.requirement ? `<div class="law"><span class="label">${esc(C.lawSays)}</span><p>${esc(f.requirement)}</p></div>` : ""}
      ${f.desc ? `<p>${esc(f.desc)}</p>` : ""}
      ${f.fix ? `<div class="fix"><span class="label">${esc(f.type === "verify" ? C.toDo : C.proposed)}</span><p class="fix-text">${esc(f.fix)}</p></div>` : ""}
      <div class="finding-foot"><div class="refs">${refs}</div></div>
    </article>`;
}

function renderRevision() {
  const s = state.check;
  const C = T[s.lang].check;
  const v = s.res.revision;
  if (!v) return ($("#tabBody").innerHTML = `<p class="muted">${esc(C.noRevision)}</p>`);
  const dl = v.file && API.fileURL ? API.fileURL(v.file) : null;
  $("#tabBody").innerHTML = `
    <div class="revision-layout">
      <article class="card revision">
        <div class="doc-head">
          <div>
            <span class="label">${esc(C.revisionLabel)}</span>
            ${/^\s*#/.test(v.markdown) ? "" : `<h2 class="doc-title">${esc(v.title || C.docTitleLive)}</h2>`}
          </div>
          <span class="stamp ${v.refined ? "stamp--verified" : "stamp--unchecked"}">${esc(v.refined ? C.refined : C.combined)}</span>
        </div>
        <div class="md" id="revisionText">${markdownHTML(v.markdown)}</div>
      </article>
      <aside class="revision-side">
        <div class="card">
          <span class="label">${esc(C.downloadTitle)}</span>
          <div class="dl-actions">
            ${dl ? `<a class="btn btn--primary btn--small" href="${esc(dl)}" download>${icon("download")} ${esc(C.downloadDocx)}</a>` : ""}
            <button class="btn btn--small" type="button" data-rev="print">${icon("download")} ${esc(C.downloadPdf)}</button>
            <button class="btn btn--small" type="button" data-rev="copy">${icon("copy")} ${esc(C.copyText)}</button>
          </div>
          <p class="caption" style="margin:10px 0 0">${esc(C.revisionHint(v.applied || 0))}</p>
        </div>
        ${v.changes?.length ? `<div class="card card--soft"><span class="label">${esc(C.changesTitle)}</span><ul class="changes">${v.changes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
        ${v.notes?.length ? `<div class="card card--soft notes"><span class="label">${esc(C.notesTitle)}</span><ul>${v.notes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
      </aside>
    </div>`;
}

function renderReport() {
  const r = state.check.res;
  $("#tabBody").innerHTML = `<article class="card md report">${markdownHTML(r.report_markdown || "")}</article>`;
}

// A small markdown reader for the corrected version and the report: headings, lists, bold, links, paragraphs.
function inlineMD(text) {
  return esc(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/\[[^\]]*\]/g, (m) => (/^\[S\d/.test(m) ? "" : `<span class="fill">${m}</span>`));
}
function markdownHTML(md) {
  const out = [];
  let list = null;
  const close = () => {
    if (list) out.push(`</${list}>`);
    list = null;
  };
  let prev = "";
  for (const raw of String(md).split(/\r?\n/)) {
    const line = raw.trimEnd();
    let m;
    if (!line.trim()) { close(); prev = ""; continue; }
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
      close();
      const lvl = Math.min(m[1].length + 1, 5);
      out.push(`<h${lvl}>${inlineMD(m[2])}</h${lvl}>`);
    } else if (/^\s*(?:article|art\.|clause|المادّ?ة|البند)\s*[\wء-ي]+\s*[:.\-–]?\s*$/i.test(line)) {
      close();
      out.push(`<h4>${inlineMD(line.trim())}</h4>`);    // a lone «Article 3» line is the clause's heading
    } else if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) {
      if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${inlineMD(m[1])}</li>`);
    } else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${inlineMD(m[1])}</li>`);
    } else if (line.startsWith("|")) {
      close();
      if (!/^\|[\s|:-]+\|$/.test(line)) out.push(`<p class="md-row">${inlineMD(line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim()).join(" · "))}</p>`);
    } else if (list && /^\s{2,}/.test(raw)) {
      out.push(`<p class="md-sub">${inlineMD(line.trim())}</p>`);
    } else if (!list && out.length && out[out.length - 1].startsWith("<p>") && !/^\s*$/.test(prev)) {
      // a soft line break (text copied from a PDF): the line continues the paragraph above
      out[out.length - 1] = out[out.length - 1].replace(/<\/p>$/, ` ${inlineMD(line.trim())}</p>`);
    } else {
      close();
      out.push(`<p>${inlineMD(line)}</p>`);
    }
    prev = raw;
  }
  close();
  return out.join("");
}

function focusFinding(i) {
  const s = state.check;
  const f = s.res.findings[i];
  if (!f) return;
  if (s.tab !== "analysis" || !visible(f)) {
    s.tab = "analysis";
    if (!visible(f)) s.filter = "all";
    renderResult();
  }
  s.focus = f.clause_index;
  renderAnalysis();
  scrollTo(document.getElementById(`finding-${i}`));
}

function focusClause(ci) {
  state.check.focus = ci;
  renderAnalysis();
  scrollTo(document.getElementById(`clause-${ci}`));
}

function revisionAction(kind) {
  const s = state.check;
  const C = T[s.lang].check;
  const v = s.res.revision;
  if (kind === "copy") {
    navigator.clipboard?.writeText(v.markdown.replace(/\*\*/g, "")).then(() => {
      const b = document.querySelector('[data-rev="copy"]');
      if (b) b.textContent = C.copied;
    });
  } else {
    printPDF(s.lang, v.title || C.docTitleLive, `<h1>${esc(v.title || C.docTitleLive)}</h1>${markdownHTML(v.markdown)}`);
  }
}

function checkClick(e) {
  const s = state.check;
  if (!s || !s.res || !$("#checkResult")) return false;
  const filter = e.target.closest("[data-filter]");
  if (filter) {
    s.filter = filter.dataset.filter;
    s.tab = "analysis";
    renderResult();
    return true;
  }
  const tab = e.target.closest("[data-tab]");
  if (tab && !tab.disabled) {
    const fromBanner = !!tab.closest("#bannerActions");      // read before renderResult redraws the button
    s.tab = tab.dataset.tab;
    renderResult();
    if (fromBanner) $(".tabs").scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    return true;
  }
  const pas = e.target.closest("[data-passage]");
  if (pas) {
    const f = s.res.findings[Number(pas.dataset.fi)];
    openPassage(s.lang, pas.dataset.passage, f?.fix, s.res.passages?.[pas.dataset.passage]);
    return true;
  }
  const go = e.target.closest("[data-goto]");
  if (go) {
    focusFinding(Number(go.dataset.goto));
    return true;
  }
  const cl = e.target.closest("[data-clause]");
  if (cl) {
    focusClause(Number(cl.dataset.clause));
    return true;
  }
  const rev = e.target.closest("[data-rev]");
  if (rev) {
    revisionAction(rev.dataset.rev);
    return true;
  }
  return false;
}

// ---------- Draft ----------
const LIVE_DRAFT = API_MODE === "live"; // live drafts: no CDD questions, title and refs from the API
const STEP_STATES = {
  request: ["current", "todo", "todo"],
  questions: ["done", "current", "todo"],
  writing: ["done", "done", "current"],
  done: ["done", "done", "done"],
};

function renderDraft(lang) {
  const D = T[lang].draft;
  state.draft = { a1: null, a2: null, stage: "request", request: "", articles: [], passages: {}, draftId: null, revisions: [], title: "" };
  if (API_MODE === "live") API.newConversation("draft");
  $("#app").innerHTML = `
  <section class="page-enter">
    <nav class="stepper" id="stepper" aria-label="Étapes"></nav>
    <div class="draft-layout">
      <div id="draftLeft"></div>
      <aside class="card preview" id="preview">
        <span class="label">${esc(LIVE_DRAFT ? (lang === "ar" ? "معاينة" : "Aperçu") : D.previewLabel)}</span>
        <h2 class="preview-title">${esc(LIVE_DRAFT ? D.steps[2] : D.previewTitle)}</h2>
        <div id="articles"></div>
        <div id="draftTip"></div>
        <div class="preview-foot">
          <span class="caption" id="draftDone"></span>
          <a class="btn btn--primary btn--small" id="dlDocx" href="#" download style="display:none">${icon("download")} ${esc(HX[lang].docx)}</a>
          <button class="btn btn--small" id="dlDraft" type="button" disabled>${icon("download")} ${esc(D.downloadPdf)}</button>
        </div>
      </aside>
    </div>
  </section>`;
  renderDraftStage(lang);
}

function renderStepper(lang) {
  const T0 = T[lang].draft.steps;
  const steps = LIVE_DRAFT ? [T0[0], lang === "ar" ? "البحث في النصوص" : "Recherche des textes", T0[2]] : T0;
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
      if (!s.request) return;
      if (LIVE_DRAFT) return writeDraft(state.rid);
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
        <p class="h3" style="margin-bottom:4px">${esc(done ? D.done : LIVE_DRAFT ? D.writing : D.askIntro)}</p>
        ${LIVE_DRAFT ? (busy ? `<p class="muted" style="margin:6px 0 0">${esc(lang === "ar" ? "يبحث سند في الجريدة الرسمية ثم يكتب. قد يستغرق ذلك بضع دقائق." : "Sanad cherche dans le Journal officiel puis rédige. Cela peut prendre quelques minutes.")}</p>` : "") : [["a1", D.q1], ["a2", D.q2]]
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
        <div style="margin-top:22px" ${LIVE_DRAFT ? "hidden" : ""}>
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
      ${a.passage_id ? `<button class="chip chip--ref" type="button" data-open="${esc(a.passage_id)}">${icon("bookmark")} ${LIVE_DRAFT ? "" : esc(T[lang].ask.ref) + " · "}${esc(a.ref)}</button>` : ""}
    </div>`;
}

// Preview: the draft is requested again every time an answer changes.
async function renderPreview(lang) {
  const s = state.draft;
  const res = await API.draft(lang, s.request, { a1: s.a1, a2: s.a2 });
  if (state.draft !== s) return;
  applyDraft(s, res);
  const articles = s.articles;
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

  let res;
  try {
    res = await API.draft(lang, s.request, LIVE_DRAFT ? {} : { a1: s.a1, a2: s.a2 });
  } catch {
    res = { refused: true, message: T[lang].ask.error, articles: [] };
  }
  if (rid !== state.rid) return;
  applyDraft(s, res);
  const articles = s.articles;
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
  if (!s.articles.length) $("#articles").innerHTML = `<p class="muted">${esc(s.message || HX[lang].noArticles)}</p>`;
  renderFollowUp(lang);
}

function applyDraft(s, res) {
  s.articles = (res && res.articles) || [];
  s.passages = { ...(s.passages || {}), ...((res && res.passages) || {}) };
  if (res && res.draft_id) s.draftId = res.draft_id;
  if (res && res.file) s.file = res.file;
  const dl = document.getElementById("dlDocx");
  const url = s.file && API.fileURL ? API.fileURL(s.file) : null;
  if (dl) {
    dl.style.display = url ? "" : "none";
    if (url) dl.href = url;
  }
  if (res && res.title) {
    s.title = res.title;
    const h = document.querySelector("#preview .preview-title");
    if (h) h.textContent = res.title;
  }
  s.message = (res && res.message) || "";
}

// Follow-up on a finished draft (live mode, tool-route drafts): POST /draft/{id}/revise.
function renderFollowUp(lang) {
  const s = state.draft;
  const H = HX[lang];
  if (API_MODE !== "live" || !s || !s.draftId) return;
  const box = el(`<form class="card card--flat" id="reviseForm" style="margin-top:14px">
      <span class="label">${esc(H.revise)}</span>
      ${s.revisions.length ? `<p class="caption" style="margin:6px 0 2px">${esc(H.applied)}</p><ul class="muted" style="margin:0 0 8px">${s.revisions.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
      <textarea class="textarea" id="reviseText" rows="2" placeholder="${esc(H.revisePh)}"></textarea>
      <button class="btn btn--small btn--primary" type="submit" style="margin-top:8px">${esc(H.reviseBtn)}</button>
    </form>`);
  $("#draftTip").append(box);
  box.addEventListener("submit", async (e) => {
    e.preventDefault();
    const v = $("#reviseText").value.trim();
    if (!v) return;
    const btn = box.querySelector("button");
    btn.disabled = true;
    btn.textContent = H.revising;
    let res;
    try {
      res = await API.reviseDraft(lang, s.draftId, v);
    } catch {
      btn.disabled = false;
      btn.textContent = T[lang].ask.error;
      return;
    }
    if (state.draft !== s) return;
    applyDraft(s, res);
    s.revisions.push(v);
    $("#articles").innerHTML = s.articles.map((a) => articleShell(lang, a, fillHTML(a.text))).join("");
    $("#draftTip").innerHTML = `<div class="tip">${esc(T[lang].draft.tip)}</div>`;
    renderFollowUp(lang);
  });
}

function downloadDraft() {
  const lang = state.lang;
  const s = state.draft;
  const D = T[lang].draft;
  const title = s.title || D.previewTitle;
  const body = `<h1>${esc(title)}</h1>` + s.articles.map((a) => `<h2>${esc(a.label)}</h2><p>${fillHTML(a.text)}</p>`).join("");
  printPDF(lang, title, body);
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
  if (checkClick(e)) return;
  const conv = e.target.closest("[data-conv]");
  if (conv) {
    API.useConversation("ask", conv.dataset.conv);
    return render();
  }
  if (e.target.closest("#newChat")) {
    API.newConversation("ask");
    return render();
  }
  const open = e.target.closest("[data-open]");
  if (open) return openPassage(lang, open.dataset.open, null, state.draft?.passages?.[open.dataset.open]);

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
