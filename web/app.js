// LoopBack 웹앱. 보안 원칙: 서버 데이터는 textContent 로만 넣는다(innerHTML 금지), 인라인 스크립트 없음.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) n.append(kid);
  return n;
};
const SVG = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
};
const fmt = (n) => Number(n).toLocaleString("ko-KR");

let csrf = null;
let current = null;     // 열린 프로젝트
let samples = [];
let parsedRevision = null;
let lastAnalysis = null;

class ApiError extends Error {
  constructor(msg, status) { super(msg); this.status = status; }
}

async function api(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (csrf && method !== "GET") headers["X-CSRF-Token"] = csrf;
  const res = await fetch(path, {
    method, headers, credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.error || "요청을 처리할 수 없습니다.", res.status);
  return data;
}

// ------------------------------------------------------------------ 인증
let mode = "login";
function setMode(m) {
  mode = m;
  document.querySelectorAll("#auth-form .seg button").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.mode === m)));
  $("#name-field").hidden = m !== "register";
  $("#pw-hint").hidden = m !== "register";
  $("#auth-submit").textContent = m === "register" ? "가입하기" : "로그인";
  $("input[name=password]").autocomplete = m === "register" ? "new-password" : "current-password";
  $("#auth-error").textContent = "";
}

async function submitAuth(e) {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = { email: f.get("email").trim(), password: f.get("password") };
  if (mode === "register") body.display_name = f.get("display_name").trim();
  if (mode === "register" && body.password.length < 10) {
    $("#auth-error").textContent = "비밀번호는 10자 이상으로 정해 주세요.";
    return;
  }
  const btn = $("#auth-submit");
  btn.disabled = true;
  try {
    const r = await api("POST", mode === "register" ? "/api/auth/register" : "/api/auth/login", body);
    csrf = r.csrf;
    e.target.reset();
    enterApp(r.display_name);
  } catch (err) {
    $("#auth-error").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}

function showAuth() {
  csrf = null;
  $("#auth").hidden = false;
  $("#app").hidden = true;
  $("#who").hidden = true;
}

async function enterApp(name) {
  $("#auth").hidden = true;
  $("#app").hidden = false;
  $("#who").hidden = false;
  $("#who-name").textContent = `${name} 님`;
  await loadProjects();
}

// ------------------------------------------------------------------ 프로젝트
async function loadProjects(selectId) {
  const list = await api("GET", "/api/projects");
  const ul = $("#projects");
  ul.replaceChildren(...list.map((p) => el("li", {},
    el("button", { type: "button", "data-id": p.id, text: p.title }))));
  const id = selectId || (current && current.id) || (list[0] && list[0].id);
  if (id) await openProject(id);
}

async function openProject(id, keepResult = false) {
  current = await api("GET", `/api/projects/${id}`);
  document.querySelectorAll("#projects button").forEach((b) =>
    b.setAttribute("aria-current", String(b.dataset.id === id)));
  $("#empty").hidden = true;
  $("#project").hidden = false;
  const { pattern, worklog } = current;
  $("#proj-title").textContent = pattern.title;
  $("#proj-meta").textContent =
    `${pattern.designer} 도안 v${pattern.version}, ${worklog.size} 사이즈로 뜨는 중`;
  $("#proj-progress").replaceChildren(...pattern.pieces.map((pc) => {
    const done = worklog.progress[pc.piece_id] || 0;
    return el("li", {}, `${pc.name} `, el("b", { text: fmt(done) }), ` / ${fmt(pc.total_rows[worklog.size])}단`);
  }));
  if (!keepResult) $("#result").hidden = true;
  if (!samples.length) {
    samples = await api("GET", "/api/demo/revisions");
    $("#sample-select").replaceChildren(...samples.map((s, i) => el("option", { value: i, text: s.label })));
  }
}

// ------------------------------------------------------------------ 정정본 입력
function setTab(t) {
  document.querySelectorAll("#intake-tabs button").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.tab === t)));
  document.querySelectorAll(".intake .tab").forEach((p) => { p.hidden = p.dataset.panel !== t; });
  $("#intake-error").textContent = "";
}

async function analyze(payload, button) {
  $("#intake-error").textContent = "";
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "에이전트가 확인하는 중…";
  try {
    lastAnalysis = await api("POST", `/api/projects/${current.id}/analyze`, payload);
    renderResult(lastAnalysis);
  } catch (err) {
    $("#intake-error").textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

async function parseText(button) {
  const text = $("#errata-text").value.trim();
  if (text.length < 3) { $("#intake-error").textContent = "정정 공지 내용을 붙여넣어 주세요."; return; }
  if (window.__llm !== false) { analyze({ notice_text: text, source: "사용자가 붙여넣은 정정 공지" }, button); return; }
  button.disabled = true;
  try {
    const r = await api("POST", `/api/projects/${current.id}/parse-errata`, { text, new_version: "errata" });
    parsedRevision = r.revision;
    $("#parsed-list").replaceChildren(...r.applied.map((a) => el("li", { text: a })));
    $("#parsed").hidden = false;
  } catch (err) {
    $("#intake-error").textContent = err.message;
    $("#parsed").hidden = true;
  } finally {
    button.disabled = false;
  }
}

async function runFile(button) {
  const file = $("#rev-file").files[0];
  $("#intake-error").textContent = "";
  if (!file) { $("#intake-error").textContent = "도안 파일을 골라 주세요."; return; }
  const isJson = file.type === "application/json" || file.name.toLowerCase().endsWith(".json");
  if (isJson) {
    if (file.size > 200 * 1024) { $("#intake-error").textContent = "JSON 은 200KB 이하만 올릴 수 있습니다."; return; }
    let revision;
    try { revision = JSON.parse(await file.text()); }
    catch { $("#intake-error").textContent = "JSON 형식이 아닙니다. 도안 파일을 확인해 주세요."; return; }
    analyze({ revision, source: `올린 파일 ${file.name}` }, button);
    return;
  }
  if (file.size > 10 * 1024 * 1024) { $("#intake-error").textContent = "10MB 이하 파일만 올릴 수 있습니다."; return; }
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "도안을 읽는 중…";
  try {
    const res = await fetch(`/api/projects/${current.id}/documents`, {
      method: "POST", credentials: "same-origin", body: file,
      headers: { "Content-Type": "application/octet-stream", "X-CSRF-Token": csrf,
                 "X-Filename": encodeURIComponent(file.name.slice(0, 120)) },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(data.error || "도안을 읽지 못했습니다.", res.status);
    renderDocument(data, file.name);
  } catch (err) {
    $("#intake-error").textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

// 읽은 도안을 사용자가 먼저 확인한다 (사람 확인 없이 분석으로 넘어가지 않음)
function renderDocument(data, name) {
  const box = $("#doc-preview");
  const ex = data.extraction;
  const kids = [el("p", {}, el("b", { text: data.ok ? "도안을 읽었어요" : "확인이 필요해요" }), ` — ${data.summary}`)];
  if (ex.pattern) {
    const p = ex.pattern;
    kids.push(el("p", { class: "meta", text: `${p.title} v${p.version}, 사이즈 ${p.sizes.join(" / ")}${p.changelog ? `, 정오표: ${p.changelog}` : ""}` }));
    kids.push(el("ul", {}, ...p.pieces.map((pc) =>
      el("li", { text: `${pc.name}: 시작코 ${p.sizes.map((s) => pc.cast_on[s]).join("/")}, 지시 ${pc.rules.length}개, 총 ${p.sizes.map((s) => pc.total_rows[s]).join("/")}단` }))));
  }
  for (const m of ex.mismatches || []) {
    kids.push(el("p", { class: "error", text: `${m.piece} ${m.row}단 ${m.size}: 문서에는 ${m.stated}코, 지시대로 계산하면 ${m.computed}코` }));
  }
  const btn = el("button", { class: "primary", type: "button", text: data.ok ? "이 도안으로 분석하기" : "에이전트에게 판단 맡기기" });
  btn.addEventListener("click", () => analyze({ document_id: data.document_id, source: `올린 도안 ${name}` }, btn));
  kids.push(btn);
  box.replaceChildren(...kids);
  box.hidden = false;
}

// ------------------------------------------------------------------ 결과 렌더링
function renderResult(data) {
  const { report, message, analysis_id, decision, pending_approval, agent, parsed_edits, message_source } = data;
  const box = $("#result");
  box.hidden = false;
  const kids = [];
  if (decision === "silent" || decision === "hold") {
    kids.push(el("p", { class: "verdict quiet",
      text: decision === "hold" ? "지금은 판단을 보류할게요" : "이번 정정본은 지금 작업에 손댈 필요가 없어요" }));
    kids.push(el("p", { class: "verdict-sub", text: message }));
  } else {
    const reason = report.reasons[report.reasons.length - 1] || { message: "" };
    kids.push(el("p", { class: "verdict", text: reason.message }));
    kids.push(el("p", { class: "verdict-sub",
      text: `v${report.old_version}에서 v${report.new_version}로 바뀐 내용을 ${report.size} 사이즈와 작업일지 기준으로 비교했습니다.` }));
  }
  if (parsed_edits && parsed_edits.length) {
    kids.push(el("p", { class: "verdict-sub", text: `공지에서 읽은 정정: ${parsed_edits.join(", ")}` }));
  }
  if (report && decision !== "silent") {
    for (const p of report.pieces) kids.push(p.first_impact_row !== null ? pieceFull(p) : pieceMinor(p));
  }
  if (pending_approval) {
    // 에이전트가 고른 복구안을 기본 선택으로
    for (const [pid, kind] of Object.entries(pending_approval.choices || {})) {
      const r = kids.map((k) => k.querySelector && k.querySelector(`input[name="choice-${pid}"][value="${kind}"]`)).find(Boolean);
      if (r) r.checked = true;
    }
  }
  const agentBox = el("section", { class: "agent", "aria-label": "에이전트 판단 기록" });
  renderAgent(agentBox, agent, message_source, pending_approval);
  if (pending_approval || (decision !== "silent" && decision !== "hold" && !agent)) {
    const btn = el("button", { class: "primary", type: "button", text: `승인하고 v${report.new_version} 채택` });
    const no = el("button", { class: "ghost-inline", type: "button", text: "거절" });
    const note = el("p", { text: pending_approval
      ? "에이전트가 작업일지 갱신을 요청했어요. 승인하기 전에는 아무것도 바뀌지 않습니다. 복구 방법을 바꿔서 승인할 수도 있어요."
      : "선택한 복구 방법에 맞춰 진행 단수와 변형 기록을 고칩니다. 같은 수정본이 다시 오면 알리지 않아요." });
    const toast = el("span", { class: "toast", role: "status" });
    btn.addEventListener("click", () => adopt(analysis_id, btn, no, toast, agentBox));
    no.addEventListener("click", () => reject(analysis_id, btn, no, toast, agentBox));
    kids.push(el("div", { class: "adopt" }, btn, no, toast, note));
  }
  kids.push(agentBox);
  box.replaceChildren(...kids);
  box.querySelector(".verdict").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  void message; // 서버가 만든 안내문(템플릿/LLM)은 같은 수치를 담고 있어 화면에선 구조화된 결과를 쓴다
}

function pieceMinor(p) {
  const rows = p.changes.map((c) => `${c.row}단`).join(", ");
  const status = p.changes.every((c) => c.status === "already_applied")
    ? `${rows} 정정은 이미 작업에 반영되어 있습니다.` : `아직 뜨지 않은 ${rows}의 지시가 바뀌었어요. 그 단에 도착하면 수정 도안대로 뜨면 됩니다.`;
  return el("article", { class: "piece minor" },
    el("div", { class: "piece-body" }, el("h3", { class: "piece-name", text: p.name }), el("p", { text: status })));
}

function pieceFull(p) {
  const node = $("#t-piece").content.firstElementChild.cloneNode(true);
  $(".piece-name", node).textContent = `${p.name} — ${fmt(p.current_row)}단까지 뜬 상태`;
  drawColumn($(".column", node), p);

  const diffWord = p.stitch_diff > 0 ? "많음" : "적음";
  const facts = [
    ["최초 영향 지점", fmt(p.first_impact_row), "단"],
    ["예상 코 수 차이", fmt(Math.abs(p.stitch_diff)), `코 ${diffWord}`],
    ["진행된 영향 구간", fmt(p.affected_span), "단"],
    p.convergence_row
      ? ["차이가 흡수되는 단", fmt(p.convergence_row), "단"]
      : ["마지막 단 코 수 차이", (p.final_diff > 0 ? "+" : "") + fmt(p.final_diff), "코"],
  ];
  $(".facts", node).replaceChildren(...facts.map(([k, v, u]) =>
    el("div", {}, el("dt", { text: k }), el("dd", {}, v, el("small", { text: u })))));

  $(".options", node).replaceChildren(...p.options.map((o) => optionItem(p, o)));
  $(".checklist", node).replaceChildren(...p.checklist.map((c, i) =>
    el("li", {}, el("label", {}, el("input", { type: "checkbox", id: `chk-${p.piece_id}-${i}` }), el("span", { text: c })))));
  return node;
}

function optionItem(p, o) {
  const tags = [];
  if (o.recommended) tags.push(el("span", { class: "tag rec", text: "추천" }));
  if (o.fidelity === "exact") tags.push(el("span", { class: "tag exact", text: "수정 도안과 똑같이" }));
  if (!o.viable) tags.push(el("span", { class: "tag warn", text: "허용 오차 초과" }));
  const cost = o.rework_rows
    ? `${fmt(o.rework_rows)}단을 다시 뜹니다. 약 ${fmt(o.rework_stitches)}코, ${fmt(o.est_minutes)}분 정도 걸려요.`
    : `다시 뜨지 않습니다. ${fmt(o.deviation_rows)}단 동안 폭이 약 ${o.deviation_cm}cm 다를 수 있어요.`;
  const radio = el("input", { type: "radio", name: `choice-${p.piece_id}`, value: o.kind, checked: o.recommended });
  return el("li", { class: [o.recommended ? "rec" : "", o.viable ? "" : "unviable"].join(" ").trim() },
    el("div", { class: "opt-head" }, el("span", { class: "opt-title", text: o.title }), ...tags),
    el("p", { class: "opt-cost", text: cost }),
    el("ol", { class: "opt-steps" }, ...o.steps.map((s) => el("li", { text: s }))),
    el("label", { class: "choose" }, radio, " 이 방법으로 진행"));
}

// 작업 기둥: 코잡기(아래)에서 마지막 단(위)까지. 뜨개는 아래에서 위로 자란다.
function drawColumn(root, p) {
  const W = 150, H = 440, top = 14, bottom = H - 14, x = 6, w = 54;
  const y = (r) => bottom - (r / p.total_rows) * (bottom - top);
  const uid = `st-${p.piece_id}-${Math.random().toString(36).slice(2, 7)}`;
  root.setAttribute("viewBox", `0 0 ${W} ${H}`);
  root.setAttribute("aria-label",
    `${p.name}: 전체 ${p.total_rows}단 중 ${p.current_row}단까지 뜸, ${p.first_impact_row}단부터 영향`);

  const defs = svg("defs");
  const pat = svg("pattern", { id: uid, width: 9, height: 8, patternUnits: "userSpaceOnUse" });
  pat.append(svg("path", { d: "M0.5 1 L4.5 7 L8.5 1", fill: "none", stroke: "#8E9BA8", "stroke-width": 1.1 }));
  const patB = svg("pattern", { id: `${uid}-b`, width: 9, height: 8, patternUnits: "userSpaceOnUse" });
  patB.append(svg("rect", { width: 9, height: 8, fill: "#F5E3B3" }),
              svg("path", { d: "M0.5 1 L4.5 7 L8.5 1", fill: "none", stroke: "#B5860F", "stroke-width": 1.2 }));
  defs.append(pat, patB);
  root.replaceChildren(defs);

  // 아직 뜨지 않은 부분
  root.append(svg("rect", { x, y: top, width: w, height: y(p.current_row) - top, fill: "none",
    stroke: "#9AA7A5", "stroke-dasharray": "3 3" }));
  // 뜬 부분
  root.append(svg("rect", { x, y: y(p.current_row), width: w, height: bottom - y(p.current_row),
    fill: `url(#${uid})`, stroke: "#18263A", "stroke-width": 1.5 }));
  // 영향 구간
  const fy = y(Math.max(p.first_impact_row - 1, 0));
  root.append(svg("rect", { class: "band", x, y: y(p.current_row), width: w, height: fy - y(p.current_row),
    fill: `url(#${uid}-b)`, stroke: "#D9A21B", "stroke-width": 2 }));

  const labels = [];
  const mark = (r, text, color, dashed, bold) => {
    root.append(svg("line", { x1: x - 4, x2: x + w + 4, y1: y(r), y2: y(r), stroke: color, "stroke-width": 2,
      "stroke-dasharray": dashed ? "4 3" : "none" }));
    labels.push({ y: y(r), text, bold });
  };
  for (const l of p.lifeline_rows || []) mark(l, `${l}단 라이프라인`, "#1E6E68", true, false);
  if (p.convergence_row) mark(p.convergence_row, `${p.convergence_row}단 흡수`, "#1E6E68", true, false);
  mark(p.current_row, `${p.current_row}단 현재`, "#18263A", false, true);
  mark(p.first_impact_row, `${p.first_impact_row}단 영향 시작`, "#D9A21B", false, true);
  labels.push({ y: top, text: `${p.total_rows}단`, bold: false }, { y: bottom, text: "코잡기", bold: false });

  // 라벨 겹침 풀기 (위에서부터 최소 간격 13px)
  labels.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) if (labels[i].y - labels[i - 1].y < 13) labels[i].y = labels[i - 1].y + 13;
  for (const lb of labels) {
    const t = svg("text", { x: x + w + 10, y: lb.y + 4, class: lb.bold ? "lbl" : "" });
    t.textContent = lb.text;
    root.append(t);
  }
}

async function adopt(aid, btn, no, toast, agentBox) {
  const choices = {};
  document.querySelectorAll("#result input[type=radio]:checked").forEach((r) => {
    choices[r.name.replace("choice-", "")] = r.value;
  });
  btn.disabled = true; no.disabled = true;
  toast.textContent = "승인을 전달하는 중…";
  try {
    const r = await api("POST", `/api/projects/${current.id}/analyses/${aid}/adopt`, { choices });
    toast.textContent = `승인했어요. v${r.version}을 채택하고 작업일지를 갱신했습니다.`;
    if (r.agent) renderAgent(agentBox, r.agent, r.agent.message_source, null, r.message);
    await openProject(current.id, true);
  } catch (err) {
    toast.textContent = err.message;
    btn.disabled = false; no.disabled = false;
  }
}

async function reject(aid, btn, no, toast, agentBox) {
  const message = prompt("거절 이유를 남길까요? (비워도 됩니다)", "") || "사용자가 거절했습니다.";
  btn.disabled = true; no.disabled = true;
  try {
    const r = await api("POST", `/api/projects/${current.id}/analyses/${aid}/reject`, { message });
    toast.textContent = "거절했어요. 작업일지는 그대로이고, 같은 수정본이 다시 와도 알리지 않습니다.";
    if (r.agent) renderAgent(agentBox, r.agent, r.agent.message_source, null, r.message);
  } catch (err) {
    toast.textContent = err.message;
    btn.disabled = false; no.disabled = false;
  }
}

// 에이전트가 무엇을 읽고 어떤 근거로 판단했는지 (통제·추적)
function renderAgent(box, agent, source, pending, finalMessage) {
  const kids = [el("h4", { text: "에이전트 판단 기록" })];
  if (!agent) {
    kids.push(el("p", { text: source === "engine_only"
      ? "LLM이 설정되지 않아 계산 엔진만으로 분석했습니다. (.env 에 GOOGLE_API_KEY 를 넣으면 Deep Agent 가 판단합니다)"
      : "기록이 없습니다." }));
    box.replaceChildren(...kids);
    return;
  }
  kids.push(el("p", { class: "meta", text: `모델 ${agent.model}. 사용한 도구: ${(agent.tool_calls || []).join(" → ")}` }));
  if (pending) kids.push(el("p", { text: `승인 대기 중: ${pending.summary || "작업일지 갱신"}` }));
  if (agent.evidence) {
    kids.push(el("p", { text: `서버 검증: 에이전트 판단 ${agent.agent_decision}, 서버 규칙과 ${agent.agree ? "일치" : "불일치 — 서버 판정을 따름"}` }));
    kids.push(el("ul", { class: "evidence" }, ...agent.evidence.map((e) =>
      el("li", { class: e.verified ? "ok" : "no" }, el("b", { text: e.verified ? "확인됨 " : "확인 안 됨 " }),
        `${e.tool}: ${e.quote}`))));
  }
  if (finalMessage) kids.push(el("p", { class: "final-msg", text: finalMessage }));
  box.replaceChildren(...kids);
}

// ------------------------------------------------------------------ 시작
document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll("#auth-form .seg button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  $("#auth-form").addEventListener("submit", submitAuth);
  $("#logout").addEventListener("click", async () => {
    try { await api("POST", "/api/auth/logout"); } catch { /* 이미 만료 */ }
    current = null; samples = [];
    $("#project").hidden = true; $("#empty").hidden = false;
    showAuth();
  });
  $("#projects").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-id]");
    if (b) openProject(b.dataset.id);
  });
  $("#load-demo").addEventListener("click", async (e) => {
    e.target.disabled = true;
    try { const r = await api("POST", "/api/demo/load"); await loadProjects(r.id); }
    catch (err) { alert(err.message); }
    finally { e.target.disabled = false; }
  });
  document.querySelectorAll("#intake-tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
  $("#run-sample").addEventListener("click", (e) => {
    const sm = samples[$("#sample-select").value];
    analyze({ revision: sm.revision, source: `예시 정정본: ${sm.label}` }, e.currentTarget);
  });
  $("#parse-text").addEventListener("click", (e) => parseText(e.currentTarget));
  $("#run-parsed").addEventListener("click", (e) => parsedRevision && analyze({ revision: parsedRevision }, e.currentTarget));
  $("#run-file").addEventListener("click", (e) => runFile(e.currentTarget));

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

  try {
    const me = await api("GET", "/api/me");
    csrf = me.csrf;
    enterApp(me.display_name);
  } catch {
    setMode("login");
    showAuth();
  }
});
