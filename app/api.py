"""REST API. 모든 프로젝트 조회는 'id AND user_id' 조건으로만 한다 (다른 사용자 데이터 접근 차단)."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .agent.errata import apply_patches, parse_rule_based, parse_with_llm
from . import web_agent
from .agent.case import LedgerEntry
from .agent.graph import run_agent, template_message
from .config import ROOT
from .engine.analyze import reconcile_log
from .engine.model import Pattern, WorkLog, clean_text
from .schemas import AdoptIn, AnalyzeIn, RejectIn, ErrataIn, Login, ProjectCreate, Register
from .security.auth import (SESSION_COOKIE, RateLimiter, csrf_ok, hash_password, new_csrf,
                            new_session_token, token_hash, verify_password)
from .security.crypto import CryptoError

router = APIRouter(prefix="/api")
login_limiter = RateLimiter(limit=5, window_s=15 * 60)
register_limiter = RateLimiter(limit=10, window_s=60 * 60)
analyze_limiter = RateLimiter(limit=60, window_s=60)


def _now() -> int:
    return int(time.time())


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class Ctx:
    """요청마다 인증된 사용자와 그 사용자의 DEK 를 담는다."""

    def __init__(self, request: Request, user_id: str, dek: bytes, csrf: str):
        self.request, self.user_id, self.dek, self.csrf = request, user_id, dek, csrf
        self.db = request.app.state.db
        self.crypto = request.app.state.crypto

    def enc(self, value: str, aad: str) -> str:
        return self.crypto.encrypt(self.dek, value, aad)

    def dec(self, token: str, aad: str) -> str:
        return self.crypto.decrypt(self.dek, token, aad)


def current_user(request: Request) -> Ctx:
    db, crypto = request.app.state.db, request.app.state.crypto
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401)
    row = db.one("SELECT s.user_id, s.csrf, s.expires_at, u.dek_wrapped, u.kek_id "
                 "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
                 (token_hash(token),))
    if row is None or row["expires_at"] < _now():
        raise HTTPException(401)
    # 상태를 바꾸는 요청은 CSRF 토큰 필수 (SameSite=Strict 에 더한 이중 방어)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not csrf_ok(row["csrf"], request.headers.get("x-csrf-token")):
            raise HTTPException(403)
    try:
        dek = crypto.unwrap_dek(row["dek_wrapped"], row["user_id"], row["kek_id"])
    except CryptoError:
        raise HTTPException(500)
    return Ctx(request, row["user_id"], dek, row["csrf"])


def _set_session(response: Response, request: Request, user_id: str) -> str:
    db = request.app.state.db
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (_now(),))  # 만료 세션 정리
    token, th = new_session_token()
    csrf = new_csrf()
    ttl = request.app.state.settings.session_ttl_seconds
    db.execute("INSERT INTO sessions (token_hash, user_id, csrf, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
               (th, user_id, csrf, _now() + ttl, _now()))
    response.set_cookie(SESSION_COOKIE, token, max_age=ttl, path="/", secure=True,
                        httponly=True, samesite="strict")
    return csrf


# ------------------------------------------------------------------ auth
@router.post("/auth/register", status_code=201)
def register(body: Register, request: Request, response: Response):
    db, crypto = request.app.state.db, request.app.state.crypto
    if not register_limiter.allow(crypto.ip_fingerprint(_client_ip(request))):
        raise HTTPException(429)
    bidx = crypto.blind_index(body.email)
    if db.one("SELECT 1 FROM users WHERE email_bidx = ?", (bidx,)):
        # 가입 여부를 노출하지 않도록 로그인 실패와 같은 모양의 일반 메시지
        raise HTTPException(400, "가입할 수 없습니다. 입력값을 확인해 주세요.")
    uid = str(uuid.uuid4())
    wrapped, kek_id = crypto.new_wrapped_dek(uid)
    dek = crypto.unwrap_dek(wrapped, uid, kek_id)
    db.execute("INSERT INTO users (id, email_bidx, email_ct, name_ct, pw_hash, dek_wrapped, kek_id, created_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (uid, bidx, crypto.encrypt(dek, body.email, f"users:email:{uid}"),
                crypto.encrypt(dek, body.display_name, f"users:name:{uid}"),
                hash_password(body.password), wrapped, kek_id, _now()))
    db.audit("register", uid, crypto.ip_fingerprint(_client_ip(request)))
    csrf = _set_session(response, request, uid)
    return {"display_name": body.display_name, "csrf": csrf}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    db, crypto = request.app.state.db, request.app.state.crypto
    bidx = crypto.blind_index(body.email)
    ipfp = crypto.ip_fingerprint(_client_ip(request))
    if not (login_limiter.allow("ip:" + ipfp) and login_limiter.allow("acct:" + bidx)):
        raise HTTPException(429)
    row = db.one("SELECT id, pw_hash, dek_wrapped, kek_id, name_ct FROM users WHERE email_bidx = ?", (bidx,))
    if not verify_password(body.password, row["pw_hash"] if row else None):
        db.audit("login_failed", row["id"] if row else None, ipfp)
        raise HTTPException(401, "이메일 또는 비밀번호가 올바르지 않습니다.")
    # 세션 고정 공격 방지: 기존 쿠키를 무시하고 항상 새 세션 발급
    csrf = _set_session(response, request, row["id"])
    dek = crypto.unwrap_dek(row["dek_wrapped"], row["id"], row["kek_id"])
    db.audit("login", row["id"], ipfp)
    return {"display_name": crypto.decrypt(dek, row["name_ct"], f"users:name:{row['id']}"), "csrf": csrf}


@router.post("/auth/logout")
def logout(request: Request, response: Response, ctx: Ctx = Depends(current_user)):
    ctx.db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(request.cookies[SESSION_COOKIE]),))
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


@router.get("/me")
def me(ctx: Ctx = Depends(current_user)):
    row = ctx.db.one("SELECT name_ct FROM users WHERE id = ?", (ctx.user_id,))
    return {"display_name": ctx.dec(row["name_ct"], f"users:name:{ctx.user_id}"), "csrf": ctx.csrf}


# ------------------------------------------------------------------ projects
def _load_project(ctx: Ctx, pid: str) -> dict:
    row = ctx.db.one("SELECT id, title_ct, pattern_ct, worklog_ct, updated_at FROM projects "
                     "WHERE id = ? AND user_id = ?", (pid, ctx.user_id))
    if row is None:
        raise HTTPException(404)
    return {"id": row["id"],
            "title": ctx.dec(row["title_ct"], f"projects:title:{pid}"),
            "pattern": json.loads(ctx.dec(row["pattern_ct"], f"projects:pattern:{pid}")),
            "worklog": json.loads(ctx.dec(row["worklog_ct"], f"projects:worklog:{pid}")),
            "updated_at": row["updated_at"]}


def _save_project(ctx: Ctx, pid: str, pattern: Pattern, log: WorkLog) -> None:
    ctx.db.execute("UPDATE projects SET pattern_ct = ?, worklog_ct = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                   (ctx.enc(pattern.model_dump_json(), f"projects:pattern:{pid}"),
                    ctx.enc(log.model_dump_json(), f"projects:worklog:{pid}"), _now(), pid, ctx.user_id))


def _create_project(ctx: Ctx, title: str, pattern: Pattern, log: WorkLog) -> str:
    if pattern.pattern_id != log.pattern_id:
        raise HTTPException(422, "작업일지와 도안의 작품 ID 가 다릅니다.")
    count = ctx.db.one("SELECT COUNT(*) AS n FROM projects WHERE user_id = ?", (ctx.user_id,))["n"]
    if count >= 50:
        raise HTTPException(400, "프로젝트는 50개까지 만들 수 있습니다.")
    pid = str(uuid.uuid4())
    ctx.db.execute("INSERT INTO projects (id, user_id, title_ct, pattern_ct, worklog_ct, created_at, updated_at) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (pid, ctx.user_id, ctx.enc(title, f"projects:title:{pid}"),
                    ctx.enc(pattern.model_dump_json(), f"projects:pattern:{pid}"),
                    ctx.enc(log.model_dump_json(), f"projects:worklog:{pid}"), _now(), _now()))
    return pid


@router.get("/projects")
def list_projects(ctx: Ctx = Depends(current_user)):
    rows = ctx.db.all("SELECT id, title_ct, updated_at FROM projects WHERE user_id = ? ORDER BY updated_at DESC",
                      (ctx.user_id,))
    return [{"id": r["id"], "title": ctx.dec(r["title_ct"], f"projects:title:{r['id']}"),
             "updated_at": r["updated_at"]} for r in rows]


@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate, ctx: Ctx = Depends(current_user)):
    return {"id": _create_project(ctx, body.title, body.pattern, body.worklog)}


@router.post("/demo/load", status_code=201)
def load_demo(ctx: Ctx = Depends(current_user)):
    s = Path(ROOT / "samples")
    pattern = Pattern(**json.loads((s / "pattern_v1.0.json").read_text(encoding="utf-8")))
    log = WorkLog(**json.loads((s / "worklog_M_126.json").read_text(encoding="utf-8")))
    return {"id": _create_project(ctx, "봄결 래글런 (M, 뒤판 126단)", pattern, log)}


@router.get("/demo/revisions")
def demo_revisions(ctx: Ctx = Depends(current_user)):
    s = Path(ROOT / "samples")
    names = {"pattern_v1.1.json": "v1.1 — M 84단 2코 → 4코",
             "pattern_v1.1_L_only.json": "v1.1-L — L 사이즈만 정정",
             "other_pattern.json": "다른 작품(하늘 가디건)의 정정본",
             "pattern_v1.0.json": "기존과 같은 v1.0 재배포"}
    return [{"label": label, "revision": json.loads((s / f).read_text(encoding="utf-8"))} for f, label in names.items()]


@router.get("/projects/{pid}")
def get_project(pid: uuid.UUID, ctx: Ctx = Depends(current_user)):
    return _load_project(ctx, str(pid))


@router.put("/projects/{pid}/worklog")
def update_worklog(pid: uuid.UUID, body: WorkLog, ctx: Ctx = Depends(current_user)):
    proj = _load_project(ctx, str(pid))
    pattern = Pattern(**proj["pattern"])
    if body.pattern_id != pattern.pattern_id:
        raise HTTPException(422, "작업일지와 도안의 작품 ID 가 다릅니다.")
    _save_project(ctx, str(pid), pattern, body)
    return {"ok": True}


def _ledger(ctx: Ctx, pid: str) -> list[LedgerEntry]:
    """이 프로젝트에서 이전에 처리한 수정본 이력 (Deep Agent 의 read_revision_ledger 가 읽는다)."""
    out = []
    for r in ctx.db.all("SELECT id, revision_hash, decision, acknowledged, report_ct, created_at FROM analyses "
                        "WHERE project_id = ? AND user_id = ? ORDER BY created_at", (pid, ctx.user_id)):
        data = json.loads(ctx.dec(r["report_ct"], f"analyses:report:{r['id']}"))
        action = ((data.get("record") or {}).get("final") or {}).get("action") if "report" in data else None
        if r["acknowledged"] or action == "adopted":
            outcome = "adopted"
        elif action == "approval_rejected":
            outcome = "rejected"
        elif r["decision"] in ("intervene", "notice"):
            outcome = "notified"
        else:
            outcome = "hold" if r["decision"] == "hold" else "silent"
        out.append(LedgerEntry(r["revision_hash"], outcome, str(r["created_at"])))
    return out


def _store_analysis(ctx: Ctx, aid: str, pid: str, rev_hash: str, decision: str, revision: Pattern | None,
                    payload: dict, insert: bool) -> None:
    rev_json = revision.model_dump_json() if revision else "null"
    body = ctx.enc(json.dumps(payload, ensure_ascii=False), f"analyses:report:{aid}")
    if insert:
        ctx.db.execute("INSERT INTO analyses (id, project_id, user_id, revision_hash, decision, revision_ct, report_ct, "
                       "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (aid, pid, ctx.user_id, rev_hash, decision,
                        ctx.enc(rev_json, f"analyses:revision:{aid}"), body, _now()))
    else:
        ctx.db.execute("UPDATE analyses SET report_ct = ?, decision = ? WHERE id = ? AND user_id = ?",
                       (body, decision, aid, ctx.user_id))


def _agent_view(record: dict | None) -> dict | None:
    if not record:
        return None
    chk = record["server_check"]
    return {"model": record["model"], "agent_decision": chk["agent_decision"], "agree": chk["agree"],
            "read_tools_used": chk["read_tools_used"], "evidence": chk["evidence"],
            "message_source": chk["message_source"], "action": record["final"]["action"],
            "tool_calls": [c["name"] for c in record["tool_calls"]]}


@router.post("/projects/{pid}/analyze")
async def analyze_revision(pid: uuid.UUID, body: AnalyzeIn, request: Request, ctx: Ctx = Depends(current_user)):
    if not analyze_limiter.allow(ctx.user_id):
        raise HTTPException(429)
    proj = _load_project(ctx, str(pid))
    old, log = Pattern(**proj["pattern"]), WorkLog(**proj["worklog"])
    aid = str(uuid.uuid4())
    name = web_agent.model_name()

    document = None
    if body.document_id is not None:
        document = web_agent.get_document(body.document_id, ctx.user_id)
        if document is None:
            raise HTTPException(404, "읽어 둔 도안 문서를 찾을 수 없습니다. 파일을 다시 올려 주세요.")
    if name is None:  # LLM 미설정: 결정론 엔진만으로 분석 (승인은 채택 버튼)
        if body.revision is None:
            raise HTTPException(422, "LLM 이 설정되지 않아 글 공지는 분석할 수 없습니다. 도안 파일이나 예시 정정본을 쓰세요.")
        state = await run_agent(old, body.revision, log, None)
        rep = state["report"].to_dict()
        _store_analysis(ctx, aid, str(pid), rep["revision_hash"], rep["decision"], body.revision,
                        {"report": rep, "record": None}, insert=True)
        return {"analysis_id": aid, "report": rep, "message": state["message"], "message_source": "engine_only",
                "decision": rep["decision"], "pending_approval": None, "agent": None, "parsed_edits": []}

    case = web_agent.build_case(old, log, body.revision, body.notice_text, body.source, _ledger(ctx, str(pid)),
                                document)
    sess, req = await run_in_threadpool(web_agent.start, aid, ctx.user_id, case, name)
    rev = case.resolve()
    rep = case.report().to_dict() if case.report() else None
    decision = case.server_decision()[0]
    rev_hash = rev.content_hash() if rev else hashlib.sha256(
        (body.notice_text or body.document_id or "").encode()).hexdigest()
    if req:  # 승인 대기
        _store_analysis(ctx, aid, str(pid), rev_hash, decision, rev,
                        {"report": rep, "record": None, "pending": req}, insert=True)
        return {"analysis_id": aid, "report": rep, "decision": decision,
                "message": template_message(case.report()) if case.report() else "",
                "message_source": "server_template", "parsed_edits": case.parsed_edits,
                "pending_approval": {"summary": req["args"].get("summary", ""), "choices": req["args"].get("choices", {})},
                "agent": {"model": sess.model_name or name, "tool_calls": [c["name"] for c in _calls(sess)]}}
    record = sess.finish()
    _store_analysis(ctx, aid, str(pid), rev_hash, decision, rev, {"report": rep, "record": record}, insert=True)
    return {"analysis_id": aid, "report": rep, "decision": decision, "message": record["final"]["message"],
            "message_source": record["server_check"]["message_source"], "parsed_edits": case.parsed_edits,
            "pending_approval": None, "agent": _agent_view(record)}


def _calls(sess) -> list[dict]:
    from .agent.deep import _tool_calls

    return _tool_calls(sess.result["messages"])


@router.post("/projects/{pid}/documents")
async def upload_document(pid: uuid.UUID, request: Request, ctx: Ctx = Depends(current_user)):
    """도안 이미지·PDF 를 읽어 구조화하고 검산한다. 원본은 저장하지 않고, 읽은 결과만 30분 보관한다."""
    from .agent.pattern_reader import DocumentError

    if not analyze_limiter.allow(ctx.user_id):
        raise HTTPException(429)
    proj = _load_project(ctx, str(pid))
    name = web_agent.model_name()
    if name is None:
        raise HTTPException(422, "도안 문서를 읽으려면 LLM(GOOGLE_API_KEY)이 필요합니다.")
    data = await request.body()
    from urllib.parse import unquote
    filename = clean_text(unquote(request.headers.get("x-filename", "document"))[:200], 120) or "document"
    try:
        rep = await run_in_threadpool(web_agent.extract, data, filename, Pattern(**proj["pattern"]), name)
    except DocumentError as e:
        raise HTTPException(422, str(e))
    doc = {"filename": filename, "bytes": len(data), "extraction": rep.to_dict()}
    did = web_agent.keep_document(ctx.user_id, doc)
    return {"document_id": did, "ok": rep.ok, "summary": rep.summary(), "extraction": rep.to_dict()}


@router.post("/projects/{pid}/parse-errata")
async def parse_errata(pid: uuid.UUID, body: ErrataIn, request: Request, ctx: Ctx = Depends(current_user)):
    proj = _load_project(ctx, str(pid))
    old = Pattern(**proj["pattern"])
    patches, source = parse_rule_based(body.text), "rules"
    model = request.app.state.settings.llm_model
    if not patches and model:
        try:
            patches, source = await parse_with_llm(body.text, old, model), "llm"
        except Exception:  # noqa: BLE001
            patches = []
    new, applied = apply_patches(old, patches, body.new_version)
    if not applied:
        raise HTTPException(422, "정정 내용을 찾지 못했습니다. 예: 'M 사이즈 84단 2코 → 4코'")
    # 사용자가 확인한 뒤 /analyze 로 보낸다 (자동 적용하지 않음)
    return {"revision": new.model_dump(), "applied": applied, "source": source}


def _finish_pending(ctx: Ctx, pid: str, aid: str, kind: str, message: str, choices: dict | None) -> dict | None:
    """승인 대기 중인 Deep Agent 세션을 이어서 실행한다. 세션이 없으면 None."""
    sess = web_agent.take(aid, ctx.user_id)
    if sess is None:
        return None
    req = sess.pending()
    if kind == "approve" and choices and req and choices != req["args"].get("choices"):
        kind, edited = "edit", {**req["args"], "choices": choices}   # 사용자가 복구안을 바꿔서 승인
    else:
        edited = None
    nxt = sess.resume(kind, message, edited)
    while nxt:  # 같은 실행에서 추가 승인 요청은 받지 않는다 (재요청 방지)
        nxt = sess.resume("reject", "이번 실행에서는 한 번만 승인합니다.")
    record = sess.finish()
    if sess.case.applied:
        _save_project(ctx, pid, sess.case.current, sess.case.worklog)
        ctx.db.execute("UPDATE analyses SET acknowledged = 1 WHERE id = ? AND user_id = ?", (aid, ctx.user_id))
    row = ctx.db.one("SELECT report_ct FROM analyses WHERE id = ? AND user_id = ?", (aid, ctx.user_id))
    data = json.loads(ctx.dec(row["report_ct"], f"analyses:report:{aid}"))
    data.update(record=record, pending=None)
    _store_analysis(ctx, aid, pid, "", record["final"]["decision"], None, data, insert=False)
    return record


@router.post("/projects/{pid}/analyses/{aid}/adopt")
async def adopt_revision(pid: uuid.UUID, aid: uuid.UUID, body: AdoptIn, ctx: Ctx = Depends(current_user)):
    """사용자 승인. Deep Agent 가 승인 대기 중이면 이어서 실행하고, 아니면 결정론 엔진으로 직접 적용한다."""
    proj = _load_project(ctx, str(pid))
    row = ctx.db.one("SELECT revision_ct, revision_hash FROM analyses WHERE id = ? AND project_id = ? AND user_id = ?",
                     (str(aid), str(pid), ctx.user_id))
    if row is None:
        raise HTTPException(404)
    record = await run_in_threadpool(_finish_pending, ctx, str(pid), str(aid), "approve", "승인", body.choices)
    if record is not None:
        if not record["final"]["worklog_changed"]:
            raise HTTPException(409, "서버 규칙상 이 수정본은 채택할 수 없습니다.")
        return {"ok": True, "version": record["worklog_after"]["based_on_version"],
                "message": record["final"]["message"], "agent": _agent_view(record)}
    rev_json = ctx.dec(row["revision_ct"], f"analyses:revision:{aid}")
    if rev_json == "null":
        raise HTTPException(422, "채택할 수정 도안이 없습니다.")
    new = Pattern(**json.loads(rev_json))
    old, log = Pattern(**proj["pattern"]), WorkLog(**proj["worklog"])
    if new.pattern_id != log.pattern_id:
        raise HTTPException(422, "다른 작품의 도안은 채택할 수 없습니다.")
    log = reconcile_log(old, new, log, body.choices)
    hashes = [h for h in log.processed_revisions if h != row["revision_hash"]] + [row["revision_hash"]]
    log = log.model_copy(update={"based_on_version": new.version, "processed_revisions": hashes[-200:]})
    _save_project(ctx, str(pid), new, log)
    ctx.db.execute("UPDATE analyses SET acknowledged = 1 WHERE id = ? AND user_id = ?", (str(aid), ctx.user_id))
    return {"ok": True, "version": new.version, "message": None, "agent": None}


@router.post("/projects/{pid}/analyses/{aid}/reject")
async def reject_revision(pid: uuid.UUID, aid: uuid.UUID, body: RejectIn, ctx: Ctx = Depends(current_user)):
    """사용자 거절. 작업일지는 바꾸지 않고, 같은 수정본이 다시 와도 알리지 않도록 기록한다."""
    _load_project(ctx, str(pid))
    row = ctx.db.one("SELECT report_ct FROM analyses WHERE id = ? AND project_id = ? AND user_id = ?",
                     (str(aid), str(pid), ctx.user_id))
    if row is None:
        raise HTTPException(404)
    record = await run_in_threadpool(_finish_pending, ctx, str(pid), str(aid), "reject", body.message, None)
    if record is None:  # 대기 세션이 없으면 거절 사실만 기록
        data = json.loads(ctx.dec(row["report_ct"], f"analyses:report:{aid}"))
        data["record"] = {"final": {"action": "approval_rejected", "decision": "intervene",
                                    "reason_code": "USER_REJECTED", "reason": body.message,
                                    "worklog_changed": False, "message": ""}}
        _store_analysis(ctx, str(aid), str(pid), "", "intervene", None, data, insert=False)
        return {"ok": True, "message": "거절을 기록했습니다. 작업일지는 그대로입니다.", "agent": None}
    return {"ok": True, "message": record["final"]["message"], "agent": _agent_view(record)}


@router.get("/projects/{pid}/analyses/{aid}/trace")
def get_trace(pid: uuid.UUID, aid: uuid.UUID, ctx: Ctx = Depends(current_user)):
    """이 분석의 실행 기록 (입력·근거·도구 호출·승인·최종 행동). 본인 것만 볼 수 있다."""
    row = ctx.db.one("SELECT report_ct FROM analyses WHERE id = ? AND project_id = ? AND user_id = ?",
                     (str(aid), str(pid), ctx.user_id))
    if row is None:
        raise HTTPException(404)
    data = json.loads(ctx.dec(row["report_ct"], f"analyses:report:{aid}"))
    return data.get("record") or {"status": "pending" if data.get("pending") else "engine_only"}
