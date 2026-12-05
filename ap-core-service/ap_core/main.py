from __future__ import annotations
import hashlib, hmac, os, uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Literal, NamedTuple
import logging
import sqlite3

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse

from .config import (
    APP_ENV,
    DB_PATH,
    FIRST_APPROVER,
    LEASE_SECONDS,
    MAX_WORK_ATTEMPTS,
    SERVICE_API_KEY,
)
from .db import connect, dumps, init_db, loads, now, transaction
from .messages import say
from . import notifications as notes
from .review_checks import review_exceptions
from .schemas import (
    Actor,
    AgentResult,
    Decision,
    ExtractionResult,
    FieldCorrection,
    LeaseRequest,
    ProgressUpdate,
    RegisterUpload,
    TransitionRequest,
    WorkCompletion,
)

logger = logging.getLogger("ap_core.upload")

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 1024 * 1024  # boundaries and form fields around the file
ALLOWED_SOURCES = frozenset({"frontend", "dms"})  # confirm the full list of sources


app = FastAPI(
    title="AP Automation · AP Core",
    version="0.1.0",
    description="Business state authority for AP automation. Agents advise; AP Core commits state and decides next steps.",
)


@app.on_event("startup")
def startup() -> None:
    if APP_ENV != "development" and not SERVICE_API_KEY:
        raise RuntimeError(
            "AP_CORE_SERVICE_API_KEY must be configured outside development"
        )
    init_db()


def service_auth(x_ap_core_key: str | None = Header(default=None)) -> None:
    if SERVICE_API_KEY:
        if not x_ap_core_key or not hmac.compare_digest(x_ap_core_key, SERVICE_API_KEY):
            raise HTTPException(status_code=401, detail="Invalid AP Core service key")
    elif APP_ENV != "development":
        raise HTTPException(
            status_code=503, detail="Service authentication is not configured"
        )


PROCESSOR_ROLES = {"AP_PROCESSOR", "ADMIN"}
APPROVER_ROLES = {"AP_APPROVER", "FINANCE_MANAGER"}
FIRST_APPROVAL_KINDS = ("FIRST_APPROVAL_ASSIGNED",)


def require_roles(*roles: str):
    """The person behind a call, as sent by the gateway with its service key, holding one of the roles."""

    def dependency(
        x_user_id: str | None = Header(default=None),
        x_user_role: str | None = Header(default=None),
    ) -> Actor:
        if not x_user_id:
            raise HTTPException(status_code=401, detail="Signed-in user is missing")
        if x_user_role not in roles:
            raise HTTPException(
                status_code=403, detail="Your role does not allow this action"
            )
        return Actor(user_id=x_user_id, role=x_user_role)

    return Depends(dependency)


def require_signed_in(
    x_user_id: str | None = Header(default=None),
    x_user_role: str | None = Header(default=None),
) -> Actor:
    """Any signed-in user (notifications inbox). Role is recorded but not restricted."""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="Signed-in user is missing")
    return Actor(user_id=x_user_id, role=x_user_role or "")


def _require_first_assignee(validation: dict[str, Any], actor: Actor) -> None:
    """When a first approver is assigned, only that person (or ADMIN) may decide the gate."""
    assigned = ((validation.get("first_approval") or {}).get("assigned_to") or "").strip()
    if not assigned:
        return
    if actor.role == "ADMIN":
        return
    if actor.user_id.casefold() != assigned.casefold():
        raise HTTPException(
            status_code=403,
            detail=f"Only {assigned} can decide this first approval",
        )


def _notify_first_approval(conn, case_id: str, row, assigned_to: str) -> None:
    assignee = (assigned_to or "").strip()
    if not assignee:
        return
    invoice = (row["invoice_number"] or "").strip() or "an invoice"
    supplier = (row["supplier_name"] or "").strip()
    body = (
        f"{invoice} from {supplier} is waiting for your first approval."
        if supplier
        else f"{invoice} is waiting for your first approval."
    )
    notes.create_notification(
        conn,
        recipient=assignee,
        kind="FIRST_APPROVAL_ASSIGNED",
        title="First approval needed",
        body=body,
        case_id=case_id,
        payload={
            "invoice_number": row["invoice_number"],
            "supplier_name": row["supplier_name"],
            "status": "PENDING_APPROVAL",
        },
    )


def event(
    conn,
    case_id: str,
    event_type: str,
    decision_class: str,
    actor: str,
    reason: str = "",
    payload: Any = None,
    correlation_id: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_events(id,case_id,event_type,decision_class,actor,reason,payload_json,correlation_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()),
            case_id,
            event_type,
            decision_class,
            actor,
            reason,
            dumps(payload or {}),
            correlation_id,
            now(),
        ),
    )


# Every case response lists every agent of the flow, with the steps it runs, even before it runs.
AGENT_STEPS: dict[str, tuple[str, ...]] = {
    "CLASSIFIER": ("CLASSIFY:Classify",),
    "SCANNER": (
        "EXTRACTION:Extraction",
        "DOCUMENT_RECHECK:Document re-check",
        "HEADER_FIELDS:Header fields",
        "LINE_ITEMS:Line items",
        "NET_AMOUNT:Net amount",
        "GROSS_AMOUNT:Gross amount",
        "VENDOR_VALIDATION:Vendor validation",
        "DUPLICATE_CHECK:Duplicate check",
        "BANK_VALIDATION:Bank validation",
        "ZATCA:ZATCA compliance",
    ),
    "VERIFIER": (
        "PO_LOOKUP:PO lookup",
        "PO_REQUEST:PO request",
        "PO_SUPPLIER:PO supplier",
        "PO_HEADER:PO details",
        "PO_RELEASE:PO release",
        "LINE_MATCHING:G/L & matching",
        "GRN_LOOKUP:Goods receipt",
        "SES_LOOKUP:SES lookup",
        "SES_REQUEST:SES request",
    ),
    "SOURCE_CHECK": (
        "PURCHASE_ORDER:Purchase Order",
        "SUPPLIER:Supplier",
        "SUPPLIER_STATUS:Supplier Status",
        "BANK:Bank account",
        "COMPANY_CODE:Company Code",
        "CURRENCY:Currency",
        "AMOUNT:Net Amount",
        "INVOICE_DATE:Invoice Date",
    ),
    "RECONCILER": ("INVESTIGATION:Investigation",),
}


def all_agents(trace: list[dict[str, Any]], waiting: bool) -> list[dict[str, Any]]:
    """The agent trace with every agent present, in flow order. Display only: nothing is stored.

    An agent without a result is "pending" while it can still run, otherwise "skipped".
    """
    status = "pending" if waiting else "skipped"
    summary = (
        say("CORE_AGENT_PENDING", "Pending: not run yet.")
        if waiting
        else say("CORE_AGENT_NOT_RUN", "Not run.")
    )
    ran = {entry.get("agent"): entry for entry in trace}
    result = []
    for agent, steps in AGENT_STEPS.items():
        entry = ran.pop(agent, None)
        if entry and (waiting or entry.get("status") != "pending"):
            result.append(entry)
            continue
        listed = [
            (item["code"], item["label"])
            for item in ((entry or {}).get("details") or {}).get("steps", [])
        ] or [tuple(step.split(":", 1)) for step in steps]
        result.append(
            {
                "agent": agent,
                "status": status,
                "duration_ms": 0,
                "summary": summary,
                "skip_reason": None,
                "details": {
                    "placeholder": True,
                    "steps": [
                        {
                            "code": code,
                            "label": label,
                            "status": status.upper(),
                            "outcome": None,
                            "reason": summary,
                            "detail": {},
                        }
                        for code, label in listed
                    ],
                },
            }
        )
    return result + list(ran.values())


def case_dict(row) -> dict[str, Any]:
    d = dict(row)
    d["fields"] = loads(d.pop("fields_json", "{}"), {})
    d["validation"] = loads(d.pop("validation_json", "{}"), {})
    d["validation"]["agent_trace"] = all_agents(
        d["validation"].get("agent_trace") or [],
        d["status"] in {"RECEIVED", "PROCESSING"}
        or (d["validation"].get("first_approval") or {}).get("status") == "PENDING"
        and d["status"] == "PENDING_APPROVAL",
    )
    # Provisional extraction is a read model only. It cannot change business state or routing fields.
    if d["status"] in {"RECEIVED", "PROCESSING"}:
        live = d["validation"].get("live_fields", {})
        d["fields"] = dict(live)
        for name in (
            "invoice_number",
            "supplier_id",
            "supplier_name",
            "company_code",
            "currency",
            "total_amount",
            "invoice_date",
            "po_number",
        ):
            d[name] = live.get(name)
    # Top-level copy so clients do not have to dig into fields. Same rule as the document_type filter below.
    d["document_type"] = (
        d["fields"].get("document_type")
        or (d["validation"].get("ai_core") or {}).get("document_type")
        or DEFAULT_DOCUMENT_TYPE
    )
    return d


# ---------------------------------------------------------------------------
# Case filters. ONE list of the query params that can filter cases.
# Used by GET /api/v1/cases and GET /api/v1/cases/search.
# To allow a new filter, add one line to CASE_FILTERS. Nothing else changes.
#
#   ?document_type=credit_note
#   ?document_type=invoice&status=NEEDS_REVIEW,RETURNED
#   ?po_number=4500000101&supplier_name=hydraulics
#
# mode "in"   : value must equal one of the (comma separated) values
# mode "ci"   : same, but ignores case and spaces around the stored value
# mode "like" : partial match, case-insensitive. Commas are NOT split (names contain commas).
# ---------------------------------------------------------------------------
DEFAULT_DOCUMENT_TYPE = "invoice"


class CaseFilter(NamedTuple):
    expr: str  # SQL expression to compare
    mode: str = "in"  # "in" | "ci" | "like"
    default: str | None = None  # used when expr is NULL (mode "in" only)
    normalize: Callable[[str], str] = str  # applied to each value from the URL


# document_type is not a column. It lives in the JSON columns, so look in the places it is written:
# the saved fields, the live fields while agents run, and the classifier's answer.
# Rows with none of them count as DEFAULT_DOCUMENT_TYPE.
DOCUMENT_TYPE_SQL = (
    "COALESCE("
    "json_extract(fields_json,'$.document_type'),"
    "json_extract(validation_json,'$.live_fields.document_type'),"
    "json_extract(validation_json,'$.ai_core.document_type'))"
)

ASSIGNED_TO_SQL = "json_extract(validation_json,'$.first_approval.assigned_to')"

CASE_FILTERS: dict[str, CaseFilter] = {
    "status": CaseFilter("status", "in", None, str.upper),
    "document_type": CaseFilter(
        DOCUMENT_TYPE_SQL, "in", DEFAULT_DOCUMENT_TYPE, str.lower
    ),
    "po_number": CaseFilter("po_number", "ci", None, str.casefold),
    "supplier_id": CaseFilter("supplier_id", "ci", None, str.casefold),
    "invoice_number": CaseFilter("invoice_number", "ci", None, str.casefold),
    "company_code": CaseFilter("company_code", "ci", None, str.casefold),
    "supplier_name": CaseFilter("supplier_name", "like", None, str.casefold),
    "currency": CaseFilter("currency", "in", None, str.upper),
    "created_by": CaseFilter("created_by", "ci", None, str.casefold),
    "assigned_to": CaseFilter(ASSIGNED_TO_SQL, "ci", None, str.casefold),
}

PAGING_PARAMS = {"limit", "offset"}

# ?q=text searches all of these columns at once (any one may match). Other filters are ANDed with it.
SEARCH_PARAM = "q"
SEARCH_COLUMNS = ("invoice_number", "supplier_name", "supplier_id", "po_number", "id")

# ?state=open or ?state=closed is a shortcut for a group of statuses, so clients do not send the whole list.
# "closed" is the list below. "open" is every other status, so a new status counts as open by default.
STATE_PARAM = "state"
CLOSED_STATUSES = ("APPROVED", "POSTED", "REJECTED")


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_case_filters(params) -> tuple[str, list[Any]]:
    """Query string -> ("WHERE a AND b", [args]). Returns ("", []) when nothing is filtered."""
    unknown = (
        set(params.keys())
        - set(CASE_FILTERS)
        - PAGING_PARAMS
        - {SEARCH_PARAM, STATE_PARAM}
    )
    if unknown:
        # A typo such as ?documnt_type=... would otherwise quietly return every case.
        raise HTTPException(400, f"Unknown filter: {', '.join(sorted(unknown))}")

    clauses: list[str] = []
    args: list[Any] = []

    for name, f in CASE_FILTERS.items():
        raw = params.get(name)
        if raw is None or not raw.strip():
            continue

        if f.mode == "like":
            clauses.append(f"lower(coalesce({f.expr},'')) LIKE ? ESCAPE '\\'")
            args.append(f"%{_like_escape(f.normalize(raw.strip()))}%")
            continue

        values = [f.normalize(v.strip()) for v in raw.split(",") if v.strip()]
        if not values:
            continue
        marks = ",".join("?" * len(values))

        if f.mode == "ci":
            clauses.append(f"lower(trim(coalesce({f.expr},''))) IN ({marks})")
        elif f.default is not None:
            clauses.append(f"COALESCE({f.expr}, ?) IN ({marks})")
            args.append(f.default)
        else:
            clauses.append(f"{f.expr} IN ({marks})")
        args.extend(values)

    state = (params.get(STATE_PARAM) or "").strip().lower()
    if state:
        if state not in ("open", "closed"):
            raise HTTPException(400, "state must be 'open' or 'closed'")
        marks = ",".join("?" * len(CLOSED_STATUSES))
        clauses.append(f"status {'IN' if state == 'closed' else 'NOT IN'} ({marks})")
        args.extend(CLOSED_STATUSES)

    q = (params.get(SEARCH_PARAM) or "").strip()
    if q:
        any_col = " OR ".join(
            f"lower(coalesce({col},'')) LIKE ? ESCAPE '\\'" for col in SEARCH_COLUMNS
        )
        clauses.append(f"({any_col})")
        args.extend([f"%{_like_escape(q.casefold())}%"] * len(SEARCH_COLUMNS))

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, args


@app.get("/health")
def health():
    return {"status": "ok", "service": "ap-core", "version": "0.1.0"}


@app.get("/api/v1/notifications", dependencies=[Depends(service_auth)])
def list_my_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: Actor = Depends(require_signed_in),
):
    """Inbox for the signed-in user (first-approval assignments and related alerts)."""
    with connect() as c:
        items, total = notes.list_notifications(
            c, actor.user_id, unread_only=unread_only, limit=limit, offset=offset
        )
        pending = notes.unread_count(c, actor.user_id)
    return {
        "items": items,
        "total": total,
        "unread": pending,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/v1/notifications/unread-count", dependencies=[Depends(service_auth)])
def notification_unread_count(actor: Actor = Depends(require_signed_in)):
    with connect() as c:
        return {"unread": notes.unread_count(c, actor.user_id)}


@app.post(
    "/api/v1/notifications/{note_id}/read", dependencies=[Depends(service_auth)]
)
def mark_notification_read(
    note_id: str, actor: Actor = Depends(require_signed_in)
):
    with transaction() as c:
        updated = notes.mark_read(c, note_id, actor.user_id)
        pending = notes.unread_count(c, actor.user_id)
    if not updated:
        # Already read, or not owned by this user — still return current unread count.
        with connect() as c:
            owned = c.execute(
                "SELECT 1 FROM notifications WHERE id=? AND lower(recipient)=lower(?)",
                (note_id, actor.user_id),
            ).fetchone()
        if not owned:
            raise HTTPException(404, "Notification not found")
    return {"ok": True, "unread": pending}


@app.post("/api/v1/notifications/read-all", dependencies=[Depends(service_auth)])
def mark_all_notifications_read(actor: Actor = Depends(require_signed_in)):
    with transaction() as c:
        cleared = notes.mark_all_read(c, actor.user_id)
    return {"ok": True, "cleared": cleared, "unread": 0}


@app.get("/api/v1/cases/stats", dependencies=[Depends(service_auth)])
def case_stats(request: Request):
    """Lightweight aggregated counts for Dashboard, Worklist, and sidebar badges."""
    where, args = build_case_filters(request.query_params)
    with connect() as c:
        status_rows = c.execute(
            f"SELECT status, COUNT(*) AS cnt FROM cases {where} GROUP BY status",
            args,
        ).fetchall()
        by_status = {r["status"]: r["cnt"] for r in status_rows}
        agg = c.execute(
            f"""
            SELECT
                COUNT(*) AS total,
                COUNT(DISTINCT NULLIF(TRIM(supplier_name), '')) AS distinct_suppliers,
                COUNT(DISTINCT NULLIF(TRIM(company_code), '')) AS distinct_company_codes,
                AVG(CASE
                    WHEN json_type(validation_json, '$.confidence') IN ('real', 'integer')
                    THEN CAST(json_extract(validation_json, '$.confidence') AS REAL)
                END) AS avg_confidence,
                SUM(CASE
                    WHEN status IN ('NEEDS_REVIEW','RETURNED','PROCESSING_ERROR','READY_FOR_APPROVAL','PENDING_APPROVAL')
                     AND (po_number IS NULL OR TRIM(po_number) = '' OR json_extract(validation_json, '$.checks.po') = 'UNKNOWN')
                    THEN 1 ELSE 0
                END) AS missing_po,
                SUM(CASE
                    WHEN status IN ('NEEDS_REVIEW','RETURNED','PROCESSING_ERROR','READY_FOR_APPROVAL','PENDING_APPROVAL')
                     AND json_type(validation_json, '$.confidence') IN ('real', 'integer')
                     AND CAST(json_extract(validation_json, '$.confidence') AS REAL) < 0.75
                    THEN 1 ELSE 0
                END) AS low_confidence,
                SUM(CASE
                    WHEN status IN ('NEEDS_REVIEW','RETURNED','PROCESSING_ERROR','READY_FOR_APPROVAL','PENDING_APPROVAL')
                     AND COALESCE(json_array_length(json_extract(validation_json, '$.missing_fields')), 0) > 0
                    THEN 1 ELSE 0
                END) AS missing_fields_count
            FROM cases {where}
            """,
            args,
        ).fetchone()

    attention_statuses = (
        "NEEDS_REVIEW",
        "RETURNED",
        "PROCESSING_ERROR",
        "READY_FOR_APPROVAL",
        "PENDING_APPROVAL",
    )
    processing_statuses = ("RECEIVED", "PROCESSING")
    cleared_statuses = ("APPROVED", "POSTING", "POSTED", "POSTING_ERROR")

    return {
        "total": agg["total"] or 0,
        "by_status": by_status,
        "needs_attention": sum(by_status.get(s, 0) for s in attention_statuses),
        "processing": sum(by_status.get(s, 0) for s in processing_statuses),
        "cleared": sum(by_status.get(s, 0) for s in cleared_statuses),
        "rejected": by_status.get("REJECTED", 0),
        "avg_confidence": (
            float(agg["avg_confidence"]) if agg["avg_confidence"] is not None else None
        ),
        "distinct_suppliers": agg["distinct_suppliers"] or 0,
        "distinct_company_codes": agg["distinct_company_codes"] or 0,
        "blockers": {
            "missing_po": agg["missing_po"] or 0,
            "low_confidence": agg["low_confidence"] or 0,
            "missing_fields": agg["missing_fields_count"] or 0,
        },
    }


@app.get("/api/v1/cases/search", dependencies=[Depends(service_auth)])
def search_cases(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Find cases by PO number, vendor name, document type or other key fields. Filters are ANDed.
    Which fields work is listed in CASE_FILTERS. At least one filter is required."""
    where, args = build_case_filters(request.query_params)
    if not where:
        raise HTTPException(
            400,
            f"Give at least one search field: {', '.join([*CASE_FILTERS, SEARCH_PARAM, STATE_PARAM])}",
        )

    with connect() as c:
        rows = c.execute(
            "SELECT id,status,invoice_number,supplier_id,supplier_name,company_code,po_number,total_amount,currency,created_at "
            f"FROM cases {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        total = c.execute(f"SELECT COUNT(*) n FROM cases {where}", args).fetchone()["n"]

    return {
        "items": [
            {"case_id": r["id"], **{k: r[k] for k in r.keys() if k != "id"}}
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/v1/cases/{case_id}", dependencies=[Depends(service_auth)])
def get_case(case_id: str):
    with connect() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Case not found")
    return case_dict(row)


@app.get("/api/v1/cases", dependencies=[Depends(service_auth)])
def list_cases(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """List cases, newest first. Any filter in CASE_FILTERS can be sent as a query param,
    for example ?document_type=credit_note or ?status=NEEDS_REVIEW,RETURNED. No filter returns everything.
    """
    where, args = build_case_filters(request.query_params)

    with connect() as c:
        rows = c.execute(
            f"SELECT * FROM cases {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        total = c.execute(f"SELECT COUNT(*) n FROM cases {where}", args).fetchone()["n"]

    return {
        "items": [case_dict(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.post("/api/v1/cases/upload", dependencies=[Depends(service_auth)])
def upload_invoice(
    request: Request,
    file: UploadFile = File(...),
    source: str = Form(default="frontend"),
    correlation_id: str | None = Form(default=None),
    actor: Actor = require_roles(*PROCESSOR_ROLES),
):
    """Store a PDF invoice and register its case and processing work item.

    An identical file (same SHA-256) returns the existing case. The UNIQUE index on cases.sha256
    keeps this true when two identical uploads arrive at the same time.
    """
    source = (source or "").strip().lower()
    if source not in ALLOWED_SOURCES:
        raise HTTPException(
            422, f"source must be one of: {', '.join(sorted(ALLOWED_SOURCES))}"
        )
    filename = os.path.basename((file.filename or "invoice.pdf").replace("\\", "/"))
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Only PDF invoices are supported")
    declared = request.headers.get("content-length", "")
    if (
        declared.isdigit()
        and int(declared) > MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES
    ):
        raise HTTPException(
            status_code=413, detail="PDF exceeds the 25 MiB upload limit"
        )

    created_by = actor.user_id
    storage_root = DB_PATH.parent / "documents"
    storage_root.mkdir(parents=True, exist_ok=True)
    document_id = str(uuid.uuid4())
    temp_path = storage_root / f".{document_id}.upload"
    final_path = storage_root / f"{document_id}.pdf"
    storage_key = final_path.name
    digest = hashlib.sha256()
    head = bytearray()
    size = 0
    moved = False

    try:
        with temp_path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413, detail="PDF exceeds the 25 MiB upload limit"
                    )
                if len(head) < 5:
                    head.extend(chunk[: 5 - len(head)])
                digest.update(chunk)
                out.write(chunk)
        if bytes(head) != b"%PDF-":
            raise HTTPException(
                status_code=415,
                detail="Uploaded file does not have a valid PDF signature",
            )

        sha = digest.hexdigest()
        logger.info("upload received file=%s size=%d sha256=%s", filename, size, sha)

        existing = _find_case_by_sha(sha)
        if existing:
            return _duplicate_response(
                existing, filename, sha, created_by, correlation_id
            )

        stamp = now()
        case_id = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        payload = {
            "document_ref": storage_key,
            "file_name": filename,
            "sha256": sha,
            "content_type": "application/pdf",
        }
        try:
            with transaction() as c:
                # The case insert comes first: a duplicate fails here, before the file is moved.
                c.execute(
                    "INSERT INTO cases(id,source,file_name,sha256,document_ref,status,created_by,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,'RECEIVED',?,?,?)",
                    (
                        case_id,
                        source,
                        filename,
                        sha,
                        storage_key,
                        created_by,
                        stamp,
                        stamp,
                    ),
                )
                os.replace(temp_path, final_path)
                moved = True
                c.execute(
                    "INSERT INTO work_items(id,case_id,task_type,status,payload_json,attempts,max_attempts,available_at,idempotency_key,created_at,updated_at) "
                    "VALUES(?,?,?,'QUEUED',?,0,?,?,?,?,?)",
                    (
                        task_id,
                        case_id,
                        "PROCESS_DOCUMENT",
                        dumps(payload),
                        MAX_WORK_ATTEMPTS,
                        stamp,
                        f"process-document:{case_id}",
                        stamp,
                        stamp,
                    ),
                )
                c.execute(
                    "INSERT INTO documents(id,case_id,storage_key,file_name,content_type,size_bytes,sha256,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        document_id,
                        case_id,
                        storage_key,
                        filename,
                        "application/pdf",
                        size,
                        sha,
                        stamp,
                    ),
                )
                event(
                    c,
                    case_id,
                    "CASE_REGISTERED",
                    "SYSTEM_ACTION",
                    created_by,
                    "PDF stored; case and processing work item created.",
                    {
                        "sha256": sha,
                        "document_id": document_id,
                        "work_item_id": task_id,
                    },
                    correlation_id,
                )
        except sqlite3.IntegrityError:
            # Another identical upload committed first. Return its case.
            existing = _find_case_by_sha(sha)
            if existing is None:
                raise
            return _duplicate_response(
                existing, filename, sha, created_by, correlation_id
            )

        return {
            "case_id": case_id,
            "document_id": document_id,
            "document_ref": storage_key,
            "status": "RECEIVED",
            "duplicate": False,
            "work_item_id": task_id,
            "file_name": filename,
            "size_bytes": size,
            "sha256": sha,
            "message": say(
                "CORE_UPLOAD_REGISTERED", "PDF stored and case/work item registered."
            ),
        }
    except BaseException:
        if moved:
            final_path.unlink(missing_ok=True)
        raise
    finally:
        temp_path.unlink(missing_ok=True)
        file.file.close()


@app.post("/internal/v1/cases/register-upload", dependencies=[Depends(service_auth)])
def register_upload(req: RegisterUpload):
    """Register a document whose bytes are stored by the intake service/DMS. Hash is exact-file identity."""
    sha = req.sha256.lower()
    existing = _find_case_by_sha(sha)
    if existing:
        return _duplicate_response(
            existing, req.file_name, sha, req.created_by, req.correlation_id
        )

    stamp = now()
    case_id = str(uuid.uuid4())
    task_id = str(uuid.uuid4())
    try:
        with transaction() as c:
            c.execute(
                "INSERT INTO cases(id,source,file_name,sha256,document_ref,status,created_by,created_at,updated_at) VALUES(?,?,?,?,?,'RECEIVED',?,?,?)",
                (
                    case_id,
                    req.source,
                    req.file_name,
                    sha,
                    req.document_ref,
                    req.created_by,
                    stamp,
                    stamp,
                ),
            )
            c.execute(
                "INSERT INTO work_items(id,case_id,task_type,status,payload_json,attempts,max_attempts,available_at,idempotency_key,created_at,updated_at) VALUES(?,?,?,'QUEUED','{}',0,?,?,?,?,?)",
                (
                    task_id,
                    case_id,
                    "PROCESS_DOCUMENT",
                    MAX_WORK_ATTEMPTS,
                    stamp,
                    f"process-document:{case_id}",
                    stamp,
                    stamp,
                ),
            )
            event(
                c,
                case_id,
                "CASE_REGISTERED",
                "SYSTEM_ACTION",
                req.created_by,
                "Document registered; processing work item created.",
                {"sha256": sha, "work_item_id": task_id},
                req.correlation_id,
            )
    except sqlite3.IntegrityError:
        # Another identical registration committed first. Return its case.
        existing = _find_case_by_sha(sha)
        if existing is None:
            raise
        return _duplicate_response(
            existing, req.file_name, sha, req.created_by, req.correlation_id
        )

    return {
        "case_id": case_id,
        "status": "RECEIVED",
        "duplicate": False,
        "work_item_id": task_id,
        "message": "Case and work item committed atomically.",
    }


@app.post("/internal/v1/work-items/lease", dependencies=[Depends(service_auth)])
def lease_work(req: LeaseRequest):
    """Lease one available task; expired leases are eligible for reclaim."""
    stamp = datetime.now(timezone.utc)
    stamp_s = stamp.isoformat(timespec="milliseconds")
    until = (stamp + timedelta(seconds=req.lease_seconds)).isoformat(
        timespec="milliseconds"
    )
    with transaction() as c:
        placeholders = ",".join("?" for _ in req.task_types)
        if not req.task_types:
            raise HTTPException(400, "task_types cannot be empty")
        row = c.execute(
            f"SELECT * FROM work_items WHERE task_type IN ({placeholders}) AND available_at<=? AND attempts < max_attempts AND (status IN ('QUEUED','RETRY') OR (status='LEASED' AND lease_until<?)) ORDER BY created_at LIMIT 1",
            (*req.task_types, stamp_s, stamp_s),
        ).fetchone()
        if not row:
            return {"work_item": None}
        c.execute(
            "UPDATE work_items SET status='LEASED',lease_owner=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE id=?",
            (req.worker_id, until, stamp_s, row["id"]),
        )
        c.execute(
            "UPDATE cases SET status='PROCESSING',updated_at=?,version=version+1 WHERE id=? AND status IN ('RECEIVED','PROCESSING_ERROR')",
            (stamp_s, row["case_id"]),
        )
        event(
            c,
            row["case_id"],
            "WORK_ITEM_LEASED",
            "SYSTEM_ACTION",
            req.worker_id,
            "Worker leased document processing task.",
            {"work_item_id": row["id"], "attempt": row["attempts"] + 1},
        )
        return {
            "work_item": {
                "id": row["id"],
                "case_id": row["case_id"],
                "task_type": row["task_type"],
                "payload": loads(row["payload_json"], {}),
                "attempt": row["attempts"] + 1,
                "lease_until": until,
            }
        }


@app.post(
    "/internal/v1/cases/{case_id}/agent-judgements",
    dependencies=[Depends(service_auth)],
)
def save_agent_judgement(case_id: str, req: AgentResult):
    """Persist an advisory model output. This endpoint never changes case status."""
    stamp = now()
    with transaction() as c:
        if not c.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone():
            raise HTTPException(404, "Case not found")
        cur = c.execute(
            "INSERT OR IGNORE INTO model_judgements(id,case_id,agent_name,judgement_type,payload_json,model_version,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                case_id,
                req.agent_name,
                req.judgement_type,
                dumps(req.payload),
                req.model_version,
                req.idempotency_key,
                stamp,
            ),
        )
        if cur.rowcount:
            event(
                c,
                case_id,
                "MODEL_JUDGEMENT_RECORDED",
                "MODEL_JUDGEMENT",
                req.agent_name,
                "Agent recommendation stored; no business state transition performed.",
                {
                    "judgement_type": req.judgement_type,
                    "idempotency_key": req.idempotency_key,
                },
                req.correlation_id,
            )
    return {
        "accepted": True,
        "duplicate_submission": cur.rowcount == 0,
        "decision_class": "MODEL_JUDGEMENT",
        "state_changed": False,
    }


def route_case(
    c,
    case_id: str,
    f: dict[str, Any],
    validation: dict[str, Any],
    correlation_id: str | None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Apply the deterministic checks to a case's fields and commit the route. Used for agent extraction and human corrections alike.

    summary: the review reason to show instead of the generic one (the SAP data check's verdict).
    """
    stamp = now()
    # Normalize business identity. The extraction itself is an external observation, not a final decision.
    invoice = str(f.get("invoice_number") or "").strip()
    supplier_id = str(f.get("supplier_id") or "").strip()
    supplier_name = str(f.get("supplier_name") or "").strip()
    company = str(f.get("company_code") or "").strip()
    currency = str(f.get("currency") or "").strip().upper()
    po_number = str(f.get("po_number") or "").strip()
    amount = f.get("total_amount")
    duplicate = None
    if invoice and company and (supplier_id or supplier_name):
        if supplier_id:
            match = c.execute(
                "SELECT id,status FROM cases WHERE id<>? AND lower(trim(coalesce(invoice_number,'')))=? AND lower(trim(coalesce(company_code,'')))=? AND lower(trim(coalesce(supplier_id,'')))=? AND status<>'REJECTED' ORDER BY created_at LIMIT 1",
                (
                    case_id,
                    invoice.casefold(),
                    company.casefold(),
                    supplier_id.casefold(),
                ),
            ).fetchone()
        else:
            match = c.execute(
                "SELECT id,status FROM cases WHERE id<>? AND lower(trim(coalesce(invoice_number,'')))=? AND lower(trim(coalesce(company_code,'')))=? AND lower(trim(coalesce(supplier_name,'')))=? AND status<>'REJECTED' ORDER BY created_at LIMIT 1",
                (
                    case_id,
                    invoice.casefold(),
                    company.casefold(),
                    supplier_name.casefold(),
                ),
            ).fetchone()
        if match:
            duplicate = {
                "matched_case_id": match["id"],
                "matched_case_status": match["status"],
                "rule": "SUPPLIER_INVOICE_COMPANY_MATCH",
            }
    required = {
        "invoice_number": invoice,
        "supplier_name": supplier_name,
        "currency": currency,
        "total_amount": amount,
        "company_code": company,
    }
    missing = [k for k, v in required.items() if v is None or str(v).strip() == ""]
    blocking = []
    if missing:
        blocking.append("REQUIRED_FIELDS_MISSING")
    if duplicate:
        blocking.append("POTENTIAL_BUSINESS_DUPLICATE")
    if validation.get("blocking"):
        blocking.extend([str(x) for x in validation["blocking"]])
    # Use Decimal for amount validation; never use binary float for financial arithmetic.
    amount_error = None
    if amount not in (None, ""):
        try:
            if not Decimal(str(amount)).is_finite():
                amount_error = "AMOUNT_NOT_FINITE"
        except (InvalidOperation, ValueError):
            amount_error = "AMOUNT_INVALID"
    if amount_error:
        blocking.append(amount_error)
    # Re-evaluate fields/duplicates from this correction, not the previous stored result.
    exceptions = review_exceptions(
        {
            **validation,
            "missing_fields": missing,
            "checks": {
                **validation.get("checks", {}),
                "duplicate": "suspected_duplicate" if duplicate else "not_checked",
            },
        }
    )
    if exceptions:
        blocking.append("VALIDATION_EXCEPTION")
    next_status = "NEEDS_REVIEW" if blocking else "READY_FOR_APPROVAL"
    full_match = (validation.get("source_verdict") or {}).get("status") == "MATCH"
    if duplicate:
        reason = say(
            "CORE_POTENTIAL_DUPLICATE",
            "Potential duplicate invoice; compare with matched case.",
        )
    # A full-match verdict says "approve right away"; it must not be shown when AP Core's own checks block.
    elif summary and not (blocking and full_match):
        reason = summary
    elif exceptions:
        reason = say(
            "CORE_PAYMENT_BLOCKED",
            "Payment blocked · {reasons}",
            reasons="; ".join(exceptions),
        )
    elif blocking:
        reason = say(
            "CORE_REVIEW_NEEDED", "Required fields or validations need human review."
        )
    else:
        reason = say(
            "CORE_AWAITING_APPROVAL",
            "Required fields present; awaiting independent approval.",
        )
    # Until the first approval is given the case waits there, whatever the checks say so far.
    first = validation.get("first_approval") or {}
    if first.get("status") == "PENDING":
        next_status = "PENDING_APPROVAL"
        reason = say(
            "CORE_AWAITING_FIRST_APPROVAL",
            "Waiting for first approval by {approver}. PO checks start after approval.",
            approver=first.get("assigned_to") or "an approver",
        )
        if exceptions:
            reason += " " + say(
                "CORE_FIRST_APPROVAL_NOTES",
                "Found so far: {reasons}",
                reasons="; ".join(exceptions),
            )
    # Agent checks (e.g. VERIFIER's PO match) are kept; the duplicate check is AP Core's own.
    merged_validation = {
        **validation,
        "blocking": list(dict.fromkeys(blocking)),
        "missing_fields": missing,
        "business_duplicate": duplicate,
        "checks": {
            **validation.get("checks", {}),
            "duplicate": "suspected_duplicate" if duplicate else "not_checked",
        },
    }
    c.execute(
        "UPDATE cases SET invoice_number=?,supplier_id=?,supplier_name=?,company_code=?,currency=?,total_amount=?,invoice_date=?,po_number=?,fields_json=?,validation_json=?,status=?,review_reason=?,updated_at=?,version=version+1 WHERE id=?",
        (
            invoice or None,
            supplier_id or None,
            supplier_name or None,
            company or None,
            currency or None,
            str(amount) if amount is not None else None,
            f.get("invoice_date"),
            po_number or None,
            dumps(f),
            dumps(merged_validation),
            next_status,
            reason,
            stamp,
            case_id,
        ),
    )
    c.execute(
        "INSERT INTO rule_results(id,case_id,rule_code,outcome,reason,evidence_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()),
            case_id,
            "REQUIRED_FIELDS_PRESENT",
            "FAIL" if missing else "PASS",
            (
                say(
                    "CORE_MISSING_FIELDS",
                    "Missing fields: {fields}",
                    fields=", ".join(missing),
                )
                if missing
                else say(
                    "CORE_REQUIRED_PRESENT", "All required invoice fields are present."
                )
            ),
            dumps({"missing_fields": missing}),
            stamp,
        ),
    )
    c.execute(
        "INSERT INTO rule_results(id,case_id,rule_code,outcome,reason,evidence_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()),
            case_id,
            "BUSINESS_DUPLICATE",
            "FAIL" if duplicate else "PASS" if invoice and company else "UNKNOWN",
            reason,
            dumps(duplicate or {}),
            stamp,
        ),
    )
    event(
        c,
        case_id,
        "CASE_ROUTED",
        "RULE_RESULT",
        "ap-core",
        reason,
        {"status": next_status, "blocking": merged_validation["blocking"]},
        correlation_id,
    )
    return {
        "case_id": case_id,
        "status": next_status,
        "blocking": merged_validation["blocking"],
        "missing_fields": missing,
        "business_duplicate": duplicate,
        "next_step": (
            "FIRST_APPROVAL"
            if first.get("status") == "PENDING"
            else (
                "HUMAN_REVIEW"
                if next_status == "NEEDS_REVIEW"
                else "INDEPENDENT_APPROVAL"
            )
        ),
    }


@app.post("/internal/v1/cases/{case_id}/progress", dependencies=[Depends(service_auth)])
def save_progress(case_id: str, req: ProgressUpdate):
    """Live progress for the UI while the agents run. Only for a case that is PROCESSING; it changes no
    business state and is replaced by the extraction result."""
    with transaction() as c:
        row = c.execute(
            "SELECT status,validation_json FROM cases WHERE id=?", (case_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        if row["status"] != "PROCESSING":
            return {"case_id": case_id, "accepted": False}
        validation = {
            **loads(row["validation_json"], {}),
            "agent_trace": req.agent_trace,
            "source_checks": req.source_checks,
        }
        if req.validation is not None:
            # Only display evidence can be supplied through progress, never authorization flags.
            for name in (
                "ai_core",
                "document_ai_status",
                "document_ai_job_id",
                "confidence",
                "missing_fields",
                "finance_rules",
                "triage_review_reason",
                "blocking",
                "verifier_matching",
                "source_verdict",
                "investigation",
            ):
                if name in req.validation:
                    validation[name] = req.validation[name]
                else:
                    # Snapshots contain all evidence collected in this attempt; do not retain a prior attempt's result.
                    validation.pop(name, None)
        if req.fields is not None:
            validation["live_fields"] = req.fields
        c.execute(
            "UPDATE cases SET validation_json=?,updated_at=? WHERE id=?",
            (dumps(validation), now(), case_id),
        )
    return {"case_id": case_id, "accepted": True}


@app.post(
    "/internal/v1/cases/{case_id}/extraction-result",
    dependencies=[Depends(service_auth)],
)
def submit_extraction(case_id: str, req: ExtractionResult):
    """Accept extraction observations, then AP Core applies deterministic checks and chooses the route."""
    with transaction() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        if row["status"] not in {"PROCESSING", "RECEIVED"}:
            prior = c.execute(
                "SELECT 1 FROM model_judgements WHERE case_id=? AND idempotency_key=?",
                (case_id, req.idempotency_key),
            ).fetchone()
            if not prior:
                raise HTTPException(
                    409, "Case is no longer accepting extraction results"
                )
        previous = c.execute(
            "SELECT 1 FROM model_judgements WHERE idempotency_key=?",
            (req.idempotency_key,),
        ).fetchone()
        if previous:
            return {
                "case_id": case_id,
                "duplicate_submission": True,
                "status": row["status"],
            }
        c.execute(
            "INSERT OR IGNORE INTO model_judgements(id,case_id,agent_name,judgement_type,payload_json,model_version,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                case_id,
                "SCANNER",
                "EXTRACTION_RESULT",
                dumps(req.fields),
                None,
                req.idempotency_key,
                now(),
            ),
        )
        event(
            c,
            case_id,
            "EXTRACTION_ACCEPTED",
            "EXTERNAL_OBSERVATION",
            "agentic-ai",
            "Extraction persisted; deterministic routing applied next.",
            {"fields": sorted(req.fields)},
            req.correlation_id,
        )
        # Marks that the agents delivered fields; it stays on the case through later corrections.
        validation = {**req.validation, "agents_completed": True}
        resume_state = validation.pop("resume_state", None)
        if validation.pop("awaiting_first_approval", False) and resume_state:
            c.execute(
                "INSERT OR IGNORE INTO model_judgements(id,case_id,agent_name,judgement_type,payload_json,model_version,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    case_id,
                    "SCANNER",
                    "RESUME_STATE",
                    dumps(resume_state),
                    None,
                    f"resume:{req.idempotency_key}",
                    now(),
                ),
            )
            validation["first_approval"] = {
                "status": "PENDING",
                "assigned_to": FIRST_APPROVER,
            }
            _notify_first_approval(c, case_id, row, FIRST_APPROVER)
        else:
            earlier = loads(row["validation_json"], {}).get("first_approval") or {}
            if earlier.get("status") == "APPROVED":
                validation["first_approval"] = earlier
        blocking = list(validation.get("blocking", []))
        verdict = validation.get("source_verdict") or {}
        if verdict.get("status") == "MATCH":
            # Every compared field is confirmed by the SAP data, so the agents' own review flags no longer
            # apply; AP Core's checks (required fields, duplicates, amount) still run in route_case.
            blocking = [code for code in blocking if code not in AGENT_REVIEW_FLAGS]
        elif verdict.get("status") in SOURCE_VERDICT_BLOCKS:
            blocking.append(SOURCE_VERDICT_BLOCKS[verdict["status"]])
        elif str(validation.get("checks", {}).get("po", "")).upper() == "FAIL":
            # Without a verdict, VERIFIER's PO match decides: a FAIL sends the case to a reviewer, UNKNOWN does not block.
            blocking.append("PO_MATCH_FAILED")
        validation["blocking"] = blocking
        return route_case(
            c,
            case_id,
            req.fields,
            validation,
            req.correlation_id,
            verdict.get("summary"),
        )


# The SAP data check's verdict (agentic-ai SOURCE_CHECK): anything but a full match goes to a reviewer.
SOURCE_VERDICT_BLOCKS = {
    "MISMATCH": "SOURCE_DATA_MISMATCH",
    "NOT_FOUND": "SOURCE_DATA_NOT_FOUND",
    "INCOMPLETE": "SOURCE_DATA_INCOMPLETE",
    "ERROR": "SOURCE_DATA_CHECK_FAILED",
}
AGENT_REVIEW_FLAGS = {"TRIAGE_REVIEW_REQUIRED", "EXTRACTION_NOT_COMPLETED"}

ALLOWED_TRANSITIONS = {
    "RECEIVED": {"PROCESSING", "NEEDS_REVIEW", "PROCESSING_ERROR"},
    "PROCESSING": {"NEEDS_REVIEW", "READY_FOR_APPROVAL", "PROCESSING_ERROR"},
    "PROCESSING_ERROR": {"PROCESSING", "NEEDS_REVIEW"},
    "NEEDS_REVIEW": {"RETURNED", "READY_FOR_APPROVAL", "REJECTED"},
    "RETURNED": {"NEEDS_REVIEW", "REJECTED"},
    "READY_FOR_APPROVAL": {"PENDING_APPROVAL", "NEEDS_REVIEW", "REJECTED"},
    "PENDING_APPROVAL": {"APPROVED", "RETURNED", "REJECTED"},
    "APPROVED": {"POSTING"},
    "POSTING": {"POSTED", "POSTING_ERROR"},
    "POSTING_ERROR": {"POSTING", "POSTED"},
    "POSTED": set(),
    "REJECTED": set(),
}


@app.post(
    "/internal/v1/cases/{case_id}/transition", dependencies=[Depends(service_auth)]
)
def transition(case_id: str, req: TransitionRequest):
    stamp = now()
    with transaction() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        prior = c.execute(
            "SELECT 1 FROM audit_events WHERE case_id=? AND event_type='STATE_TRANSITION' AND json_extract(payload_json,'$.idempotency_key')=?",
            (case_id, req.idempotency_key),
        ).fetchone()
        if prior:
            return {
                "case_id": case_id,
                "status": row["status"],
                "duplicate_submission": True,
                "version": row["version"],
            }
        if req.expected_version is not None and req.expected_version != row["version"]:
            raise HTTPException(
                409,
                detail={
                    "code": "VERSION_CONFLICT",
                    "current_version": row["version"],
                    "current_status": row["status"],
                },
            )
        target = req.target_status.upper()
        current = row["status"]
        if target not in ALLOWED_TRANSITIONS.get(current, set()):
            raise HTTPException(
                409,
                detail={"code": "INVALID_TRANSITION", "from": current, "to": target},
            )
        if target == "APPROVED":
            # Never trust a role string supplied by a worker/agent. Human approval needs a
            # separately authenticated approval route and an independently resolved actor.
            raise HTTPException(
                403,
                "Approval cannot be committed through the service transition endpoint; use the authenticated human approval workflow",
            )
        if target == "POSTING":
            # Do not accept caller-supplied permit strings as authorization. The dedicated
            # posting-command service must issue and validate a signed permit in a later tranche.
            raise HTTPException(
                409,
                "SAP posting is not enabled in this AP Core build; implement the isolated posting-command service first",
            )
        c.execute(
            "UPDATE cases SET status=?,review_reason=?,updated_at=?,version=version+1 WHERE id=?",
            (target, req.reason, stamp, case_id),
        )
        event(
            c,
            case_id,
            "STATE_TRANSITION",
            req.decision_class,
            req.actor,
            req.reason,
            {
                "from": current,
                "to": target,
                "idempotency_key": req.idempotency_key,
                **req.payload,
            },
            req.correlation_id,
        )
    return {
        "case_id": case_id,
        "status": target,
        "version": row["version"] + 1,
        "duplicate_submission": False,
    }


@app.get("/api/v1/cases/{case_id}/history", dependencies=[Depends(service_auth)])
@app.get("/internal/v1/cases/{case_id}/audit", dependencies=[Depends(service_auth)])
def get_audit(case_id: str):
    with connect() as c:
        if not c.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone():
            raise HTTPException(404, "Case not found")
        # rowid keeps events of the same millisecond in the order they were written.
        rows = c.execute(
            "SELECT * FROM audit_events WHERE case_id=? ORDER BY created_at,rowid",
            (case_id,),
        ).fetchall()
    return {
        "items": [{**dict(r), "payload": loads(r["payload_json"], {})} for r in rows]
    }


@app.get(
    "/internal/v1/cases/{case_id}/judgements", dependencies=[Depends(service_auth)]
)
def get_judgements(case_id: str):
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM model_judgements WHERE case_id=? ORDER BY created_at",
            (case_id,),
        ).fetchall()
    return {
        "items": [{**dict(r), "payload": loads(r["payload_json"], {})} for r in rows]
    }


@app.get("/api/v1/cases/{case_id}/rule-results", dependencies=[Depends(service_auth)])
@app.get(
    "/internal/v1/cases/{case_id}/rule-results", dependencies=[Depends(service_auth)]
)
def get_rule_results(case_id: str):
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM rule_results WHERE case_id=? ORDER BY created_at", (case_id,)
        ).fetchall()
    return {
        "items": [{**dict(r), "evidence": loads(r["evidence_json"], {})} for r in rows]
    }


@app.post(
    "/internal/v1/work-items/{work_item_id}/complete",
    dependencies=[Depends(service_auth)],
)
def complete_work(work_item_id: str, req: WorkCompletion):
    stamp = now()
    with transaction() as c:
        row = c.execute(
            "SELECT * FROM work_items WHERE id=?", (work_item_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Work item not found")
        if row["status"] in {"SUCCEEDED", "FAILED"}:
            return {
                "work_item_id": work_item_id,
                "status": row["status"],
                "duplicate_submission": True,
            }
        if row["status"] != "LEASED" or row["lease_owner"] != req.worker_id:
            raise HTTPException(409, "Worker does not own the active lease")
        if req.outcome == "SUCCEEDED":
            state = "SUCCEEDED"
            available = stamp
            err = None
        elif req.outcome == "RETRY" and row["attempts"] < row["max_attempts"]:
            state = "RETRY"
            available = (
                datetime.now(timezone.utc)
                + timedelta(seconds=min(300, 2 ** row["attempts"]))
            ).isoformat(timespec="milliseconds")
            err = req.error
        else:
            state = "FAILED"
            available = stamp
            err = req.error or "Worker failed"
        c.execute(
            "UPDATE work_items SET status=?,available_at=?,lease_owner=NULL,lease_until=NULL,last_error=?,updated_at=? WHERE id=?",
            (state, available, err, stamp, work_item_id),
        )
        # The technical error stays in the work item and the event payload; reasons are read by business users.
        reason = {
            "SUCCEEDED": "Worker task completed.",
            "RETRY": "Processing attempt failed; it will be retried.",
            "FAILED": "Automatic processing failed.",
        }[state]
        event(
            c,
            row["case_id"],
            "WORK_ITEM_COMPLETED",
            "SYSTEM_ACTION",
            req.worker_id,
            reason,
            {
                "work_item_id": work_item_id,
                "outcome": req.outcome,
                "result": req.result,
                "error": err,
                "idempotency_key": req.idempotency_key,
            },
        )
        if state == "FAILED":
            c.execute(
                "UPDATE cases SET status='PROCESSING_ERROR',review_reason=?,updated_at=?,version=version+1 WHERE id=? AND status='PROCESSING'",
                (
                    say(
                        "CORE_PROCESSING_FAILED",
                        "Automatic processing failed. Open the invoice from the dashboard and enter its details from the PDF.",
                    ),
                    stamp,
                    row["case_id"],
                ),
            )
    return {
        "work_item_id": work_item_id,
        "status": state,
        "attempts": row["attempts"],
        "available_at": available,
    }


# Human workflow, called through the gateway on behalf of a signed-in user.


@app.get("/api/v1/cases/{case_id}/document", dependencies=[Depends(service_auth)])
def get_document(case_id: str):
    with connect() as c:
        doc = c.execute(
            "SELECT * FROM documents WHERE case_id=? ORDER BY created_at DESC LIMIT 1",
            (case_id,),
        ).fetchone()
    path = DB_PATH.parent / "documents" / doc["storage_key"] if doc else None
    if not path or not path.is_file():
        raise HTTPException(404, "Stored document not found")
    return FileResponse(
        path,
        media_type=doc["content_type"],
        filename=doc["file_name"],
        content_disposition_type="inline",
    )


@app.patch("/api/v1/cases/{case_id}/fields", dependencies=[Depends(service_auth)])
def correct_fields(
    case_id: str, req: FieldCorrection, actor: Actor = require_roles(*PROCESSOR_ROLES)
):
    """A reviewer corrects extracted fields; AP Core then re-runs its deterministic checks and routes the case."""
    with transaction() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        if row["status"] not in {"NEEDS_REVIEW", "RETURNED", "PROCESSING_ERROR"}:
            raise HTTPException(
                409,
                detail={
                    "code": "INVALID_TRANSITION",
                    "from": row["status"],
                    "to": "NEEDS_REVIEW",
                },
            )
        changes = {k: (v or "").strip() or None for k, v in req.fields.items()}
        if changes.get("currency"):
            changes["currency"] = changes["currency"].upper()
            if len(changes["currency"]) != 3:
                raise HTTPException(422, "Currency must be a 3-letter code")
        if changes.get("total_amount"):
            try:
                amount = Decimal(changes["total_amount"])
            except (InvalidOperation, ValueError):
                raise HTTPException(422, "Total amount must be a number") from None
            if not amount.is_finite() or amount < 0:
                raise HTTPException(422, "Total amount must be zero or more")
        fields = loads(row["fields_json"], {})
        before = {k: row[k] for k in changes}
        fields.update(changes)
        c.execute(
            "UPDATE cases SET last_edited_by=? WHERE id=?", (actor.user_id, case_id)
        )
        event(
            c,
            case_id,
            "FIELDS_CORRECTED",
            "HUMAN_DECISION",
            actor.user_id,
            req.comment,
            {"role": actor.role, "before": before, "after": changes},
        )
        if row["status"] != "NEEDS_REVIEW":
            event(
                c,
                case_id,
                "STATE_TRANSITION",
                "SYSTEM_ACTION",
                "ap-core",
                say("CORE_REOPENED", "Reopened for review after correction."),
                {"from": row["status"], "to": "NEEDS_REVIEW"},
            )
        # A person checked the fields against the document, so earlier agent flags no longer apply; AP Core's own rules run again.
        validation = {**loads(row["validation_json"], {}), "blocking": []}
        validation.pop("processor_review", None)
        if "po_number" in changes and changes["po_number"] != before["po_number"]:
            # A person's PO replaces whatever was read or suggested.
            fields["po_source"] = "USER" if changes["po_number"] else None
            validation.pop("po_suggestion", None)
        return route_case(c, case_id, fields, validation, None)


DECISIONS = {
    "approve": ("APPROVED", "APPROVAL_APPROVED"),
    "return": ("RETURNED", "APPROVAL_RETURNED"),
    "reject": ("REJECTED", "APPROVAL_REJECTED"),
}


@app.post(
    "/api/v1/cases/{case_id}/processor/{action}", dependencies=[Depends(service_auth)]
)
def processor_action(
    case_id: str,
    action: Literal["review", "flag", "rerun"],
    req: Decision,
    actor: Actor = require_roles(*PROCESSOR_ROLES),
):
    with transaction() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        if row["status"] not in {
            "NEEDS_REVIEW",
            "RETURNED",
            "PROCESSING_ERROR",
            "READY_FOR_APPROVAL",
        }:
            raise HTTPException(
                409, "This invoice is not available for processor review"
            )
        validation = loads(row["validation_json"], {})
        if action == "review":
            if (validation.get("first_approval") or {}).get("status") == "PENDING":
                raise HTTPException(
                    409,
                    "First approval has not been given yet: save a correction or re-run to send it back to the approver",
                )
            if row["status"] == "PROCESSING_ERROR":
                raise HTTPException(
                    409, "Correct the fields or re-run extraction first"
                )
            result = route_case(
                c, case_id, loads(row["fields_json"], {}), validation, None
            )
            if result["blocking"]:
                raise HTTPException(
                    409, "Resolve the invoice exceptions before marking it reviewed"
                )
            validation = loads(
                c.execute(
                    "SELECT validation_json FROM cases WHERE id=?", (case_id,)
                ).fetchone()[0],
                {},
            )
            validation["processor_review"] = {
                "user_id": actor.user_id,
                "reviewed_at": now(),
            }
            target, event_type, reason = (
                "READY_FOR_APPROVAL",
                "PROCESSOR_REVIEWED",
                say(
                    "CORE_REVIEWED",
                    "Reviewed by processor; awaiting independent approval.",
                ),
            )
        elif action == "flag":
            if len(req.comment.strip()) < 3:
                raise HTTPException(
                    422, "Describe the discrepancy in at least 3 characters"
                )
            validation["processor_exception"] = req.comment.strip()
            validation["blocking"] = list(
                dict.fromkeys([*validation.get("blocking", []), "PROCESSOR_EXCEPTION"])
            )
            validation.pop("processor_review", None)
            target, event_type, reason = (
                "NEEDS_REVIEW",
                "PROCESSOR_EXCEPTION_REPORTED",
                req.comment.strip(),
            )
        else:
            if c.execute(
                "SELECT 1 FROM work_items WHERE case_id=? AND status IN ('QUEUED','LEASED','RETRY')",
                (case_id,),
            ).fetchone():
                raise HTTPException(409, "Processing is already queued or running")
            doc = c.execute(
                "SELECT * FROM documents WHERE case_id=? ORDER BY created_at DESC LIMIT 1",
                (case_id,),
            ).fetchone()
            if not doc:
                raise HTTPException(
                    409, "Stored document is required to re-run extraction"
                )
            task_id, stamp = str(uuid.uuid4()), now()
            payload = {
                "document_ref": doc["storage_key"],
                "file_name": doc["file_name"],
            }
            c.execute(
                "INSERT INTO work_items(id,case_id,task_type,status,payload_json,attempts,max_attempts,available_at,idempotency_key,created_at,updated_at) VALUES(?,?,'PROCESS_DOCUMENT','QUEUED',?,0,?,?,?,?,?)",
                (
                    task_id,
                    case_id,
                    dumps(payload),
                    MAX_WORK_ATTEMPTS,
                    stamp,
                    f"rerun:{task_id}",
                    stamp,
                    stamp,
                ),
            )
            validation = {"agent_trace": [], "source_checks": []}
            target, event_type, reason = (
                "RECEIVED",
                "EXTRACTION_REQUEUED",
                say(
                    "CORE_REEXTRACTION",
                    "Processor requested a new extraction and validation run.",
                ),
            )
        # Processor review also participates in separation of duties.
        c.execute(
            "UPDATE cases SET status=?,validation_json=?,review_reason=?,last_edited_by=?,updated_at=?,version=version+1 WHERE id=?",
            (target, dumps(validation), reason, actor.user_id, now(), case_id),
        )
        event(
            c,
            case_id,
            event_type,
            "HUMAN_DECISION",
            actor.user_id,
            reason,
            {
                "role": actor.role,
                "from": row["status"],
                "to": target,
                "comment": req.comment.strip(),
            },
        )
    return {"case_id": case_id, "status": target}


# Finally approved: their quantities are used up, whether or not SAP has them yet.
APPROVED_INVOICE_STATUSES = ("APPROVED", "POSTING", "POSTED", "POSTING_ERROR")


def _approved_invoices(c, case_id: str, po_number: str | None) -> list[dict]:
    """Other approved invoices with a PO (this PO's only, when it is known)."""

    def key(value) -> str:
        return "".join(ch for ch in str(value or "") if ch.isdigit()).lstrip("0")

    marks = ",".join("?" for _ in APPROVED_INVOICE_STATUSES)
    rows = c.execute(
        f"SELECT invoice_number, po_number, fields_json, validation_json FROM cases WHERE id<>? AND status IN ({marks})",
        (case_id, *APPROVED_INVOICE_STATUSES),
    ).fetchall()
    wanted, found = key(po_number), []
    for other in rows:
        fields = loads(other["fields_json"], {})
        po = other["po_number"] or fields.get("po_number")
        if not key(po) or (wanted and key(po) != wanted):
            continue
        found.append(
            {
                "invoice_number": other["invoice_number"] or fields.get("invoice_number"),
                "po_number": key(po),
                "document_type": fields.get("document_type"),
                "line_items": fields.get("line_items") or [],
                # what it billed against the PO, its lines and entry sheets
                "amounts": (loads(other["validation_json"], {}).get("amounts") or {}).get("rows") or [],
            }
        )
    return found


def _require_goods_still_open(c, case_id: str, row, validation: dict) -> None:
    """Another invoice may have been approved since the goods receipt check ran: the quantity
    billed must still fit in received - invoiced in SAP - approved here."""
    checked = validation.get("grn") or {}
    if loads(row["fields_json"], {}).get("document_type") == "credit_note":
        return

    def number(value) -> str:
        return str(value or "").strip().lstrip("0").casefold()

    def quantity(value) -> Decimal:
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return Decimal("0")

    marks = ",".join("?" for _ in APPROVED_INVOICE_STATUSES)
    others = c.execute(
        f"SELECT invoice_number, fields_json, validation_json FROM cases WHERE id<>? AND status IN ({marks})",
        (case_id, *APPROVED_INVOICE_STATUSES),
    ).fetchall() if checked.get("lines") else []

    for line in checked.get("lines") or []:
        in_sap = {number(r) for r in line.get("invoiced_references") or []}
        used = Decimal("0")
        for other in others:
            grn = loads(other["validation_json"], {}).get("grn") or {}
            if number(grn.get("po_number")) != number(checked.get("po_number")):
                continue
            if other["invoice_number"] and number(other["invoice_number"]) in in_sap:
                continue  # already part of invoiced_in_sap
            credit = loads(other["fields_json"], {}).get("document_type") == "credit_note"
            for theirs in grn.get("lines") or []:
                if theirs.get("po_item") == line.get("po_item"):
                    billed = abs(quantity(theirs.get("billed_quantity")))
                    used += -billed if credit else billed
        open_quantity = (
            quantity(line.get("received_quantity"))
            - quantity(line.get("invoiced_in_sap"))
            - used
        )
        if quantity(line.get("billed_quantity")) > open_quantity:
            raise HTTPException(
                409,
                say(
                    "CORE_GOODS_ALREADY_APPROVED",
                    "PO item {item}: only {open} is still open to bill, this invoice bills {billed}.",
                    item=line.get("po_item"),
                    open=str(max(open_quantity, Decimal("0"))),
                    billed=str(line.get("billed_quantity")),
                ),
            )


def _require_amounts_still_open(c, case_id: str, row, validation: dict) -> None:
    """The same re-check for services: the amounts billed must still fit in what invoices
    approved here have left of the entry sheets, PO lines and PO."""
    checked = validation.get("amounts") or {}
    if not checked.get("rows") or loads(row["fields_json"], {}).get("document_type") == "credit_note":
        return

    def number(value) -> str:
        return str(value or "").strip().lstrip("0").casefold()

    def amount(value) -> Decimal:
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return Decimal("0")

    marks = ",".join("?" for _ in APPROVED_INVOICE_STATUSES)
    used: dict[str, Decimal] = {}
    for other in c.execute(
        f"SELECT fields_json, validation_json FROM cases WHERE id<>? AND status IN ({marks})",
        (case_id, *APPROVED_INVOICE_STATUSES),
    ).fetchall():
        theirs = loads(other["validation_json"], {}).get("amounts") or {}
        if number(theirs.get("po_number")) != number(checked.get("po_number")):
            continue
        sign = -1 if loads(other["fields_json"], {}).get("document_type") == "credit_note" else 1
        for item in theirs.get("rows") or []:
            used[item.get("key")] = used.get(item.get("key"), Decimal("0")) + sign * amount(item.get("billed"))

    for item in checked["rows"]:
        open_amount = amount(item.get("limit")) - used.get(item.get("key"), Decimal("0"))
        if amount(item.get("billed")) > open_amount + Decimal("0.01"):
            raise HTTPException(
                409,
                say(
                    "CORE_AMOUNT_ALREADY_APPROVED",
                    "{what}: only {open} is still open to bill, this invoice bills {billed}.",
                    what=str(item.get("key")).replace("_", " ").capitalize(),
                    open=str(max(open_amount, Decimal("0"))),
                    billed=str(item.get("billed")),
                ),
            )


def _approve_first(c, row, validation, actor: Actor, comment: str, stamp: str) -> dict:
    """First approval given: queue the agents to continue from the VERIFIER."""
    case_id = row["id"]
    saved = c.execute(
        "SELECT payload_json FROM model_judgements WHERE case_id=? AND judgement_type='RESUME_STATE' ORDER BY created_at DESC,rowid DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    doc = c.execute(
        "SELECT * FROM documents WHERE case_id=? ORDER BY created_at DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if not saved or not doc:
        raise HTTPException(
            409, "The saved extraction is missing; re-run the automated processing"
        )
    fields = loads(row["fields_json"], {})
    task_id = str(uuid.uuid4())
    payload = {
        "document_ref": doc["storage_key"],
        "file_name": doc["file_name"],
        "stage": "matching",
        "resume": {
            "state": loads(saved["payload_json"], {}),
            "prior_invoices": _approved_invoices(
                c, case_id, fields.get("po_number") or row["po_number"]
            ),
            "fields": {
                k: fields.get(k)
                for k in (
                    "supplier_name",
                    "supplier_id",
                    "invoice_number",
                    "invoice_date",
                    "po_number",
                    "currency",
                    "total_amount",
                    "company_code",
                )
            },
        },
    }
    c.execute(
        "INSERT INTO work_items(id,case_id,task_type,status,payload_json,attempts,max_attempts,available_at,idempotency_key,created_at,updated_at) VALUES(?,?,'PROCESS_DOCUMENT','QUEUED',?,0,?,?,?,?,?)",
        (
            task_id,
            case_id,
            dumps(payload),
            MAX_WORK_ATTEMPTS,
            stamp,
            f"matching:{task_id}",
            stamp,
            stamp,
        ),
    )
    validation["first_approval"] = {
        **validation["first_approval"],
        "status": "APPROVED",
        "approved_by": actor.user_id,
        "approved_at": stamp,
    }
    reason = say(
        "CORE_FIRST_APPROVED",
        "First approval given by {approver}; running the PO checks.",
        approver=actor.user_id,
    )
    c.execute(
        "UPDATE cases SET status='RECEIVED',validation_json=?,review_reason=?,updated_at=?,version=version+1 WHERE id=?",
        (dumps(validation), reason, stamp, case_id),
    )
    notes.resolve_case_notifications(c, case_id, FIRST_APPROVAL_KINDS)
    event(
        c,
        case_id,
        "FIRST_APPROVAL_APPROVED",
        "HUMAN_DECISION",
        actor.user_id,
        comment or "First approval.",
        {
            "role": actor.role,
            "from": row["status"],
            "to": "RECEIVED",
            "work_item_id": task_id,
        },
    )
    return {
        "case_id": case_id,
        "status": "RECEIVED",
        "stage": "FIRST_APPROVAL",
        "version": row["version"] + 1,
    }


@app.post("/api/v1/cases/{case_id}/{decision}", dependencies=[Depends(service_auth)])
def decide(
    case_id: str,
    decision: Literal["approve", "return", "reject"],
    req: Decision,
    actor: Actor = require_roles(*APPROVER_ROLES),
):
    """The authenticated human approval workflow: an approver's decision, within ALLOWED_TRANSITIONS."""
    target, event_type = DECISIONS[decision]
    stamp = now()
    comment = req.comment.strip()
    if target != "APPROVED" and len(comment) < 3:
        raise HTTPException(
            422,
            "A comment of at least 3 characters is required to return or reject an invoice",
        )
    with transaction() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        current = row["status"]
        validation = loads(row["validation_json"], {})
        first_gate = (
            current == "PENDING_APPROVAL"
            and (validation.get("first_approval") or {}).get("status") == "PENDING"
        )
        if first_gate:
            _require_first_assignee(validation, actor)
        # The first approval only lets the PO checks run, so open exceptions do not block it;
        # they still block the final approval.
        if target == "APPROVED" and not first_gate and review_exceptions(validation):
            raise HTTPException(409, "Resolve validation exceptions before approval")
        if target == "APPROVED" and actor.user_id in {
            row["created_by"],
            row["last_edited_by"],
        }:
            raise HTTPException(
                403,
                "Approval must be independent: you uploaded or corrected this invoice",
            )
        if first_gate and target == "APPROVED":
            return _approve_first(c, row, validation, actor, comment, stamp)
        # Inside the write transaction, so two approvals cannot both take the same goods.
        if target == "APPROVED":
            _require_goods_still_open(c, case_id, row, validation)
            _require_amounts_still_open(c, case_id, row, validation)
        if first_gate and target in {"RETURNED", "REJECTED"}:
            validation["first_approval"] = {
                **(validation.get("first_approval") or {}),
                "status": target,
                "decided_by": actor.user_id,
                "decided_at": stamp,
                "comment": comment,
            }
            c.execute(
                "UPDATE cases SET status=?,validation_json=?,review_reason=?,updated_at=?,version=version+1 WHERE id=?",
                (target, dumps(validation), comment, stamp, case_id),
            )
            notes.resolve_case_notifications(c, case_id, FIRST_APPROVAL_KINDS)
            event(
                c,
                case_id,
                "FIRST_APPROVAL_RETURNED" if target == "RETURNED" else "FIRST_APPROVAL_REJECTED",
                "HUMAN_DECISION",
                actor.user_id,
                comment,
                {"role": actor.role, "from": current, "to": target},
            )
            return {"case_id": case_id, "status": target, "version": row["version"] + 1, "stage": "FIRST_APPROVAL"}
        if current == "READY_FOR_APPROVAL" and target != "REJECTED":
            # The approver picking up the case is the approval request.
            event(
                c,
                case_id,
                "STATE_TRANSITION",
                "SYSTEM_ACTION",
                "ap-core",
                "Approval requested.",
                {"from": current, "to": "PENDING_APPROVAL"},
            )
            current = "PENDING_APPROVAL"
        if target not in ALLOWED_TRANSITIONS.get(current, set()):
            raise HTTPException(
                409,
                detail={
                    "code": "INVALID_TRANSITION",
                    "from": row["status"],
                    "to": target,
                },
            )
        reason = (
            say(
                "CORE_APPROVED_NO_POSTING",
                "Approved. SAP posting is not enabled in this AP Core build.",
            )
            if target == "APPROVED"
            else comment
        )
        c.execute(
            "UPDATE cases SET status=?,review_reason=?,updated_at=?,version=version+1 WHERE id=?",
            (target, reason, stamp, case_id),
        )
        event(
            c,
            case_id,
            event_type,
            "HUMAN_DECISION",
            actor.user_id,
            comment or "Approved.",
            {"role": actor.role, "from": current, "to": target},
        )
    return {"case_id": case_id, "status": target, "version": row["version"] + 1}


def _find_case_by_sha(sha: str):
    with connect() as c:
        return c.execute("SELECT * FROM cases WHERE sha256=?", (sha,)).fetchone()


def _duplicate_response(
    existing, filename: str, sha: str, actor_id: str, correlation_id: str | None
) -> dict[str, Any]:
    with transaction() as c:
        event(
            c,
            existing["id"],
            "DUPLICATE_UPLOAD_DETECTED",
            "FACT",
            actor_id,
            "Exact SHA-256 match; existing canonical case reused.",
            {"sha256": sha, "incoming_file_name": filename},
            correlation_id,
        )
    return {
        "case_id": existing["id"],
        "status": existing["status"],
        "duplicate": True,
        "duplicate_type": "EXACT_FILE",
        "document_ref": existing["document_ref"],
        "message": say(
            "CORE_UPLOAD_DUPLICATE",
            "Existing case returned; no second work item created.",
        ),
    }
