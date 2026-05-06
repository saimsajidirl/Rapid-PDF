import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import structlog
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, Security, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pydantic import BaseModel, ConfigDict, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from storage import (
    build_database_client,
    get_database,
    get_document_for_owner,
    init_db,
    insert_document,
    insert_workflow_run,
    list_documents_by_ids,
    list_documents_for_owner,
    list_workflows_for_owner,
    log_audit,
)

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None
    types = None


structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ]
)
logger = structlog.get_logger()

limiter = Limiter(key_func=get_remote_address)
security = HTTPBearer(auto_error=False)


class Settings(BaseModel):
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY")
    jwt_secret: str = os.getenv("JWT_SECRET", "development-secret")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    allowed_origin: str = os.getenv("ALLOWED_ORIGIN", "*")
    alert_email: str = os.getenv("ALERT_EMAIL", "ops@example.com")
    slack_webhook_url: str | None = os.getenv("SLACK_WEBHOOK_URL")
    database_url: str = os.getenv("DATABASE_URL", "mongodb://localhost:27017")
    database_name: str = os.getenv("DATABASE_NAME", "agentic_hub")
    access_token_minutes: int = int(os.getenv("ACCESS_TOKEN_MINUTES", "120"))


settings = Settings()


class LineItem(BaseModel):
    description: str
    quantity: float = 1
    unit_price: Decimal = Decimal("0")
    total: Decimal = Decimal("0")


class ExtractedInvoice(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"vendor": "Northwind Office Supplies", "invoice_number": "INV-2026-0042", "invoice_date": "2026-05-01", "currency": "USD", "subtotal": "450.00", "tax": "49.50", "total": "499.50", "items": [{"description": "Paper", "quantity": 10, "unit_price": "20.00", "total": "200.00"}]}})

    vendor: str
    invoice_number: str
    invoice_date: str
    currency: str = "USD"
    subtotal: Decimal
    tax: Decimal = Decimal("0")
    total: Decimal
    items: list[LineItem] = Field(default_factory=list)
    summary: str


class IngestResponse(BaseModel):
    document_id: str
    filename: str
    content_type: str
    extracted: ExtractedInvoice
    used_gemini: bool
    persisted: bool = True


class QueryRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1)
    question: str = Field(min_length=5)


class QueryResponse(BaseModel):
    answer: str
    cited_documents: list[str]
    used_gemini: bool


class TokenRequest(BaseModel):
    username: str = Field(min_length=3)
    password: str = Field(min_length=3)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: str


class DocumentSummary(BaseModel):
    id: str
    filename: str
    content_type: str
    source_kind: str
    extraction_status: str
    created_at: datetime


class DocumentDetail(DocumentSummary):
    extracted: ExtractedInvoice


class WorkflowSummary(BaseModel):
    id: str
    workflow_type: str
    status: str
    created_at: datetime
    updated_at: datetime
    result: dict[str, Any]


class QueryStreamRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1)
    question: str = Field(min_length=5)


class WorkflowRequest(BaseModel):
    invoices: list[ExtractedInvoice] = Field(min_length=1)
    threshold: Decimal = Decimal("500")


class WorkflowResponse(BaseModel):
    flagged_count: int
    flagged_invoice_numbers: list[str]
    message: str


mongo_client = build_database_client(settings.database_url)
database = get_database(mongo_client, settings.database_name)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db(database)
    yield
    mongo_client.close()


app = FastAPI(
    title="Agentic Document Intelligence Hub",
    version="0.1.0",
    description="Enterprise-oriented FastAPI service for multimodal ingestion, document orchestration, and Gemini reasoning.",
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.allowed_origin] if settings.allowed_origin != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def get_database_dependency() -> Any:
    """Share the active MongoDB database.
    This gives each endpoint the same database handle.
    It keeps data access simple and central.
    """
    return database


def create_access_token(subject: str) -> TokenResponse:
    """Make a signed login token.
    This lets the frontend call protected routes.
    The token expires after a set amount of time.
    """
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)
    token = jwt.encode(
        {"sub": subject, "exp": expires_at, "scope": "platform"},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return TokenResponse(access_token=token, expires_at=expires_at.isoformat())


def require_user(credentials: HTTPAuthorizationCredentials | None = Security(security)) -> dict[str, Any]:
    """Read the current user from the bearer token.
    This blocks requests with missing or bad tokens.
    It returns the decoded token data on success.
    """
    if credentials is None:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc
    if not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Token missing subject")
    return payload


def generate_demo_invoice(filename: str) -> ExtractedInvoice:
    """Build a fallback invoice example.
    This is used when Gemini is not configured yet.
    It keeps the API usable during setup.
    """
    return ExtractedInvoice(
        vendor="Demo Vendor",
        invoice_number=f"DEMO-{filename[:8].upper()}",
        invoice_date=datetime.now(timezone.utc).date().isoformat(),
        currency="USD",
        subtotal=Decimal("420.00"),
        tax=Decimal("37.80"),
        total=Decimal("457.80"),
        items=[
            LineItem(description="AI document parsing", quantity=1, unit_price=Decimal("320.00"), total=Decimal("320.00")),
            LineItem(description="Workflow setup", quantity=1, unit_price=Decimal("100.00"), total=Decimal("100.00")),
        ],
        summary="Fallback extraction used because Gemini is not configured.",
    )


async def extract_with_gemini(upload: UploadFile, raw_bytes: bytes) -> tuple[ExtractedInvoice, bool]:
    """Ask Gemini to extract invoice data.
    This turns a file into clean structured JSON.
    It falls back to demo data when Gemini is off.
    """
    if not settings.gemini_api_key or genai is None or types is None:
        return generate_demo_invoice(upload.filename or "document"), False

    started = time.perf_counter()
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = "Extract this invoice into strict JSON with vendor, invoice_number, invoice_date, currency, subtotal, tax, total, items, and summary."
    response = await client.aio.models.generate_content(
        model="gemini-1.5-flash",
        contents=[
            types.Part.from_text(prompt),
            types.Part.from_bytes(data=raw_bytes, mime_type=upload.content_type or "application/octet-stream"),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )
    payload = json.loads(response.text)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info("gemini.invoice_extraction", filename=upload.filename, latency_ms=elapsed_ms)
    return ExtractedInvoice.model_validate(payload), True


async def answer_query_with_gemini(request_body: QueryRequest) -> QueryResponse:
    """Ask Gemini a question about many documents.
    This creates one answer over the selected records.
    It uses a stub reply when Gemini is unavailable.
    """
    if not settings.gemini_api_key or genai is None or types is None:
        answer = (
            "Gemini is not configured, so this is a stubbed response. "
            f"Question received for {len(request_body.document_ids)} documents: {request_body.question}"
        )
        return QueryResponse(answer=answer, cited_documents=request_body.document_ids, used_gemini=False)

    started = time.perf_counter()
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = (
        "You are analyzing a document batch. Answer clearly, reference the provided document ids, "
        "and keep the output concise.\n"
        f"Document IDs: {', '.join(request_body.document_ids)}\n"
        f"Question: {request_body.question}"
    )
    response = await client.aio.models.generate_content(
        model="gemini-1.5-pro",
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.2),
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info("gemini.long_context_query", latency_ms=elapsed_ms, document_count=len(request_body.document_ids))
    return QueryResponse(answer=response.text, cited_documents=request_body.document_ids, used_gemini=True)


async def stream_query_chunks(body: QueryStreamRequest, database_handle: Any, owner_id: str):
    """Send a query answer in small pieces.
    This lets the client show progress while waiting.
    It reads the chosen documents first.
    """
    records = await list_documents_by_ids(database_handle, owner_id, body.document_ids)
    context = [json.loads(record.extracted_payload) for record in records]
    preview = {
        "question": body.question,
        "documents_loaded": len(context),
        "mode": "gemini" if settings.gemini_api_key and genai is not None and types is not None else "fallback",
    }
    yield f"data: {json.dumps({'stage': 'accepted', 'preview': preview})}\n\n"

    response = await answer_query_with_gemini(QueryRequest(document_ids=body.document_ids, question=body.question))
    words = response.answer.split()
    chunk = []
    for index, word in enumerate(words, start=1):
        chunk.append(word)
        if len(chunk) == 12 or index == len(words):
            yield f"data: {json.dumps({'stage': 'delta', 'text': ' '.join(chunk)})}\n\n"
            chunk = []
    yield f"data: {json.dumps({'stage': 'completed', 'cited_documents': response.cited_documents, 'used_gemini': response.used_gemini})}\n\n"


async def send_alert(flagged_invoice_numbers: list[str]) -> None:
    """Send a workflow alert.
    This posts flagged invoice details to Slack when set.
    It keeps alerts outside the main request path.
    """
    logger.info("workflow.alert_dispatch", invoice_numbers=flagged_invoice_numbers)
    if settings.slack_webhook_url:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(
                settings.slack_webhook_url,
                json={"text": f"Flagoged invoices: {', '.join(flagged_invoice_numbers)}"},
            )


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "gemini_configured": bool(settings.gemini_api_key),
        "database_url": settings.database_url,
        "database_name": settings.database_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/auth/token", response_model=TokenResponse)
@limiter.limit("30/minute")
async def issue_token(request: Request, body: TokenRequest) -> TokenResponse:
    if not body.username.strip() or body.password != "admin123":
        raise HTTPException(status_code=401, detail="Invalid credentials")
    logger.info("auth.token_issued", username=body.username)
    return create_access_token(body.username)


@app.get("/api/documents", response_model=list[DocumentSummary])
@limiter.limit("30/minute")
async def list_documents(request: Request, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> list[DocumentSummary]:
    records = await list_documents_for_owner(database_handle, user["sub"])
    return [
        DocumentSummary(
            id=record["id"],
            filename=record["filename"],
            content_type=record["content_type"],
            source_kind=record["source_kind"],
            extraction_status=record["extraction_status"],
            created_at=record["created_at"],
        )
        for record in records
    ]


@app.get("/api/documents/{document_id}", response_model=DocumentDetail)
@limiter.limit("40/minute")
async def get_document(document_id: str, request: Request, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> DocumentDetail:
    record = await get_document_for_owner(database_handle, user["sub"], document_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentDetail(
        id=record["id"],
        filename=record["filename"],
        content_type=record["content_type"],
        source_kind=record["source_kind"],
        extraction_status=record["extraction_status"],
        created_at=record["created_at"],
        extracted=ExtractedInvoice.model_validate_json(record["extracted_payload"]),
    )


@app.post("/api/documents/ingest", response_model=IngestResponse)
@limiter.limit("10/minute")
async def ingest_document(request: Request, upload: UploadFile = File(...), source_kind: str = Form("upload"), user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> IngestResponse:
    raw_bytes = await upload.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    extracted, used_gemini = await extract_with_gemini(upload, raw_bytes)
    document_id = f"doc-{uuid4().hex[:12]}"
    await insert_document(
        database_handle,
        {
            "id": document_id,
            "filename": upload.filename or "uploaded-document",
            "content_type": upload.content_type or "application/octet-stream",
            "owner_id": user["sub"],
            "source_kind": source_kind,
            "extraction_status": "completed",
            "extracted_payload": extracted.model_dump_json(),
            "created_at": datetime.now(timezone.utc),
        },
    )
    await log_audit(database_handle, user["sub"], "document.ingested", document_id, {"filename": upload.filename, "used_gemini": used_gemini})
    logger.info(
        "document.ingested",
        document_id=document_id,
        filename=upload.filename,
        user_id=user["sub"],
        content_type=upload.content_type,
    )
    return IngestResponse(
        document_id=document_id,
        filename=upload.filename or "uploaded-document",
        content_type=upload.content_type or "application/octet-stream",
        extracted=extracted,
        used_gemini=used_gemini,
        persisted=True,
    )


@app.post("/api/documents/query", response_model=QueryResponse)
@limiter.limit("20/minute")
async def query_documents(request: Request, body: QueryRequest, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> QueryResponse:
    records = await list_documents_by_ids(database_handle, user["sub"], body.document_ids)
    if len(records) != len(body.document_ids):
        raise HTTPException(status_code=404, detail="One or more documents were not found")
    logger.info("document.query_requested", user_id=user["sub"], document_count=len(body.document_ids))
    await log_audit(database_handle, user["sub"], "document.query", metadata={"document_count": len(body.document_ids), "question": body.question})
    return await answer_query_with_gemini(body)


@app.post("/api/documents/query/stream")
@limiter.limit("10/minute")
async def stream_document_query(request: Request, body: QueryStreamRequest, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> StreamingResponse:
    return StreamingResponse(stream_query_chunks(body, database_handle, user["sub"]), media_type="text/event-stream")


@app.post("/api/workflows/flag-invoices", response_model=WorkflowResponse)
@limiter.limit("10/minute")
async def flag_invoices(request: Request, body: WorkflowRequest, background_tasks: BackgroundTasks, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> WorkflowResponse:
    flagged = [invoice.invoice_number for invoice in body.invoices if invoice.total > body.threshold]
    run_id = f"wf-{uuid4().hex[:12]}"
    await insert_workflow_run(
        database_handle,
        {
            "id": run_id,
            "owner_id": user["sub"],
            "workflow_type": "flag_invoices",
            "status": "completed",
            "request_payload": body.model_dump_json(),
            "result_payload": json.dumps({"flagged_invoice_numbers": flagged, "threshold": str(body.threshold)}),
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        },
    )
    await log_audit(database_handle, user["sub"], "workflow.flag_invoices", run_id, {"flagged_count": len(flagged)})
    if flagged:
        background_tasks.add_task(send_alert, flagged)
    logger.info("workflow.flagged", user_id=user["sub"], flagged_count=len(flagged), threshold=str(body.threshold))
    return WorkflowResponse(
        flagged_count=len(flagged),
        flagged_invoice_numbers=flagged,
        message="Background alert scheduled" if flagged else "No invoices exceeded the threshold",
    )


@app.get("/api/workflows", response_model=list[WorkflowSummary])
@limiter.limit("30/minute")
async def list_workflows(request: Request, user: dict[str, Any] = Security(require_user), database_handle: Any = Depends(get_database_dependency)) -> list[WorkflowSummary]:
    records = await list_workflows_for_owner(database_handle, user["sub"])
    return [
        WorkflowSummary(
            id=record["id"],
            workflow_type=record["workflow_type"],
            status=record["status"],
            created_at=record["created_at"],
            updated_at=record["updated_at"],
            result=json.loads(record["result_payload"]),
        )
        for record in records
    ]


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_exception", error=str(exc))
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})