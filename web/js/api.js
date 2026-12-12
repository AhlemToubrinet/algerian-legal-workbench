// The only place where the interface gets answers.
// In "mock" mode the demo data is used. In "live" mode the calls go to the API
// described in docs/api-contract.md. The screens never know which one is active.
import { T } from "./i18n.js?v=6";
import { TOPICS, matchTopic, buildDraft, PASSAGES, FIXED_TEXT } from "./data.js?v=6";
import { API_MODE, API_BASE } from "./config.js?v=6";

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
  if (live) return request("/ask", postJSON({ lang, question, conversation_id: conversationId("ask") }));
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
// file: a File from the file picker, or null for the sample contract. instruction: optional, what to check.
// Returns (agentic/check/view.py) { refused, summary, stats, clauses: [{n, text|null, status, findings}],
//   findings: [{type, title, requirement, desc, fix, quote, clause_index, ref, passage_id, refs}],
//   passages: {id: {ref, text, url, journal}}, recommendations, revision, document_name, report_markdown }
export function check(lang, file, instruction = "") {
  if (live) {
    const body = new FormData();
    if (file) body.append("file", file);
    body.append("lang", lang);
    body.append("instruction", instruction);
    return request("/check", { method: "POST", body });
  }
  return new Promise((r) => setTimeout(() => r(mockCheck(lang, file)), 1200));
}

// The corrected .docx written by the check (GET /files/{name}); none in mock mode.
export function fileURL(name) {
  return live && name ? `${API_BASE}/files/${encodeURIComponent(name)}` : null;
}

function mockCheck(lang, file) {
  const C = T[lang].check;
  const findings = C.findings.map((f) => ({
    type: f.type,
    title: f.title,
    requirement: "",
    desc: f.desc,
    fix: f.fix,
    fix_text: FIXED_TEXT[lang][f.clause],
    quote: C.clauses[f.clause].text || "",
    clause_index: f.clause,
    ref: f.ref,
    passage_id: numOf(f.ref),
    refs: [{ ref: f.ref, passage_id: numOf(f.ref) }],
  }));
  const clauses = C.clauses.map((c, i) => ({
    n: c.n,
    text: c.missing ? null : c.text,
    status: c.missing ? "missing" : c.bad ? "bad" : "neutral",
    findings: findings.map((f, fi) => (f.clause_index === i ? fi : -1)).filter((x) => x >= 0),
  }));
  const count = (t) => findings.filter((f) => f.type === t).length;
  const passages = Object.fromEntries(findings.map((f) => [f.passage_id, mockPassage(lang, f.passage_id)]));
  const fixed = C.clauses.map((c, i) => `## ${c.n}\n${FIXED_TEXT[lang][i] || c.text || ""}`).join("\n\n");
  return {
    refused: false,
    summary: C.initialSub,
    document_name: file ? file.name : C.sampleName,
    stats: { findings: { illegal: count("illegal"), missing: count("missing"), verify: 0, ok: 0 } },
    clauses,
    findings,
    passages,
    recommendations: [],
    revision: { title: C.docTitle, markdown: fixed, refined: true, applied: findings.length,
                changes: findings.map((f) => f.fix), notes: [], file: null },
    report_markdown: "",
  };
}

// ---------- Draft ----------
// Returns { articles: [{label, text, ref, passage_id}] }. Missing answers stay as [brackets].
export function draft(lang, request_text, answers) {
  if (live) return request("/draft", postJSON({ lang, request: request_text, answers, conversation_id: conversationId("draft") }));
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

// ---------- Conversations (chat history kept by the backend: GET /history/{id}) ----------
const CONV_KEY = (kind) => `sanad.conversation.${kind}`;
function newId() {
  const b = new Uint8Array(6);
  crypto.getRandomValues(b);
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}
// The current conversation of a page ("ask" or "draft"), kept in the browser so a reload continues it.
export function conversationId(kind) {
  let id = localStorage.getItem(CONV_KEY(kind));
  if (!/^[0-9a-f]{12}$/.test(id || "")) {
    id = newId();
    localStorage.setItem(CONV_KEY(kind), id);
  }
  return id;
}
export function newConversation(kind) {
  const id = newId();
  localStorage.setItem(CONV_KEY(kind), id);
  return id;
}
// Returns { conversation_id, turns: [{ role: "user" | "assistant", kind, text, refused?, details?, draft_id? }] }
export function history(id) {
  if (live) return request(`/history/${encodeURIComponent(id)}`);
  return Promise.resolve({ conversation_id: id, turns: [] });
}
export function historyList() {
  if (live) return request("/history");
  return Promise.resolve([]);
}
// A follow-up instruction on a finished draft. Returns the same shape as draft(), with the revised articles.
export function reviseDraft(lang, draftId, instruction) {
  if (live)
    return request(`/draft/${encodeURIComponent(draftId)}/revise`, postJSON({ lang, instruction, conversation_id: conversationId("draft") }));
  return Promise.reject(new Error("revisions need the live API"));
}

// Switch the page to one of the backend's conversations (the chat history list).
export function useConversation(kind, id) {
  if (/^[0-9a-f]{12}$/.test(id || "")) localStorage.setItem(`sanad.conversation.${kind}`, id);
}
