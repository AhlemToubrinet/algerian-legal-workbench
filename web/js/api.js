// The only place where the interface gets answers.
// In "mock" mode the demo data is used. In "live" mode the calls go to the API
// described in docs/api-contract.md. The screens never know which one is active.
import { T } from "./i18n.js";
import { TOPICS, matchTopic, buildDraft, PASSAGES, FIXED_TEXT } from "./data.js";
import { API_MODE, API_BASE } from "./config.js";

const live = API_MODE === "live";

async function request(path, init) {
  const res = await fetch(API_BASE + path, init);
  if (!res.ok) throw new Error(`API ${res.status} on ${path}`);
  return res.json();
}
const postJSON = (body) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
const other = (lang) => (lang === "fr" ? "ar" : "fr");
const numOf = (ref) => ref.match(/(\d+)\s*$/)[1];

// ---------- Ask ----------
// Returns { refused: true } or
// { refused: false, id, question_translated, summary, details: [{text, passage_id}], passages: {id: {ref, text}} }
export function ask(lang, question) {
  if (live) return request("/ask", postJSON({ lang, question }));
  return Promise.resolve(mockAsk(lang, question));
}

function mockAsk(lang, question) {
  const topic = matchTopic(question);
  if (!topic) return { refused: true };
  const refPrefix = lang === "fr" ? `${T.fr.ask.ref} · art. ` : `${T.ar.ask.ref} · المادة `;
  return {
    refused: false,
    id: topic.id,
    question_translated: topic.q[other(lang)],
    summary: topic.summary[lang],
    details: topic.details.map((d) => ({ text: d[lang], passage_id: d.p })),
    passages: Object.fromEntries(
      Object.entries(topic.passages).map(([p, v]) => [p, { ref: refPrefix + p, text: v[lang] }])
    ),
  };
}

// ---------- Passage (the article shown in the viewer) ----------
// Returns { ref, text }
export function passage(lang, id) {
  if (live) return request(`/passages/${encodeURIComponent(id)}?lang=${lang}`);
  return Promise.resolve(mockPassage(lang, id));
}

function mockPassage(lang, id) {
  for (const t of TOPICS) {
    if (t.passages[id]) return { ref: `${lang === "fr" ? T.fr.ask.ref : T.ar.ask.ref} · ${lang === "fr" ? "art." : "المادة"} ${id}`, text: t.passages[id][lang] };
  }
  const p = PASSAGES[id];
  return { ref: `${lang === "fr" ? T.fr.ask.ref : T.ar.ask.ref} · ${lang === "fr" ? "art." : "المادة"} ${id}`, text: p ? p[lang] : "" };
}

// ---------- Check ----------
// file: a File from the file picker, or null for the sample contract.
// Returns { clauses: [{n, text|null, status: "ok"|"missing"|"bad"}],
//           findings: [{type, title, desc, fix, fix_text, ref, passage_id, clause_index}] }
export function check(lang, file) {
  if (live) {
    const body = new FormData();
    if (file) body.append("file", file);
    body.append("lang", lang);
    return request("/check", { method: "POST", body });
  }
  return Promise.resolve(mockCheck(lang));
}

function mockCheck(lang) {
  const C = T[lang].check;
  return {
    clauses: C.clauses.map((c) => ({
      n: c.n,
      text: c.missing ? null : c.text,
      status: c.missing ? "missing" : c.bad ? "bad" : "ok",
    })),
    findings: C.findings.map((f) => ({
      type: f.type,
      title: f.title,
      desc: f.desc,
      fix: f.fix,
      fix_text: FIXED_TEXT[lang][f.clause],
      ref: f.ref,
      passage_id: numOf(f.ref),
      clause_index: f.clause,
    })),
  };
}

// ---------- Draft ----------
// Returns { articles: [{label, text, ref, passage_id}] }. Missing answers stay as [brackets].
export function draft(lang, request_text, answers) {
  if (live) return request("/draft", postJSON({ lang, request: request_text, answers }));
  return Promise.resolve(mockDraft(lang, answers));
}

function mockDraft(lang, answers) {
  return {
    articles: buildDraft(lang, answers.a1, answers.a2).map((a) => ({
      label: a.label,
      text: a.text,
      ref: a.ref,
      passage_id: numOf(a.ref),
    })),
  };
}
