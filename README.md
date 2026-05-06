# Agentic Document Intelligence Hub

A FastAPI and Gemini project for document ingestion, structured extraction, long-context reasoning, and workflow automation.

This project is designed as an enterprise-style backend with a lightweight operations frontend. It accepts uploaded documents, extracts invoice-style data, stores records in MongoDB, lets users query across many documents, and records workflow actions for operational review.

## What This Project Is

The goal of this project is to demonstrate how to combine:

- FastAPI for async API development and high-throughput request handling
- Gemini for multimodal extraction and reasoning
- MongoDB for flexible document storage
- A simple frontend operations console for testing and review

It is not just a chatbot. It is a small document operations platform with authentication, persistence, rate limiting, structured logging, document history, streaming responses, and workflow tracking.

## Main Capabilities

### 1. Document ingestion

Users can upload a document through the API. The backend reads the file, sends it to Gemini when configured, and expects structured invoice-like output.

If Gemini is not configured, the backend returns a fallback demo invoice so the rest of the system can still be tested.

### 2. Structured extraction

The extracted result is validated with Pydantic models before it is returned to the client or stored in the database.

This makes the AI output machine-readable and safer to use in downstream logic.

### 3. MongoDB-backed persistence

Document records, workflow runs, and audit events are stored in MongoDB.

MongoDB is a good fit here because:

- extracted document payloads are naturally JSON-like
- schemas may evolve over time
- audit and workflow records are document-oriented
- nested AI outputs fit well in a document database

### 4. Long-context document reasoning

Users can ask questions across multiple stored document IDs.

The project includes:

- a normal query endpoint that returns a final answer
- a streaming query endpoint that sends answer chunks as server-sent events

### 5. Workflow automation

A workflow endpoint can inspect extracted invoices, flag invoices over a threshold, store the workflow run, and optionally send an alert through Slack.

### 6. Operations frontend

The frontend is intentionally lightweight and exists mainly to exercise the backend.

It supports:

- issuing a JWT token
- checking backend health
- listing documents
- loading document detail
- running standard reasoning queries
- running streaming reasoning queries
- viewing workflow history

## Current Project Structure

```text
Learning/
├── backend/
│   ├── .env.example
│   ├── Dockerfile
│   ├── main.py
│   ├── requirements.txt
│   └── storage.py
├── frontend/
│   └── index.html
├── docker-compose.yml
├── txt
└── README.md
```

## Backend Overview

### backend/main.py

This is the main FastAPI application file.

It contains:

- app setup and lifespan management
- environment-driven settings
- Pydantic models for requests and responses
- JWT creation and validation
- Gemini extraction and reasoning logic
- document, query, and workflow endpoints
- structured logging
- rate limiting
- CORS setup
- streaming response support

### backend/storage.py

This file contains MongoDB storage helpers.

It is responsible for:

- creating the MongoDB client
- selecting the active database
- preparing indexes on startup
- inserting and loading documents
- inserting and loading workflow runs
- writing audit events

### backend/.env.example

This file documents the environment variables the backend expects.

### backend/requirements.txt

This lists the Python dependencies required by the backend.

### backend/Dockerfile

This builds the backend into a container image.

## Frontend Overview

### frontend/index.html

The frontend is a single HTML file with embedded CSS and JavaScript.

It is not meant to be a large production web app. It is an internal-style operations console that helps test and inspect the backend.

It includes:

- a login panel for issuing JWT tokens
- query controls for document reasoning
- workflow controls for invoice flagging
- document and workflow listing panels
- a console area for responses and streaming output

## Technology Stack

### Backend

- FastAPI
- Pydantic v2
- Motor for async MongoDB access
- python-jose for JWT handling
- slowapi for rate limiting
- structlog for structured logging
- httpx for outbound HTTP calls
- Uvicorn for local serving

### AI

- Google Gemini via the `google-genai` package

### Database

- MongoDB

### Frontend

- Plain HTML
- Plain CSS
- Plain JavaScript

This keeps the frontend lightweight and avoids adding a full frontend toolchain.

## Configuration

The backend reads configuration from environment variables.

### Required or important variables

```env
GEMINI_API_KEY=your-gemini-api-key
JWT_SECRET=replace-with-a-long-random-secret
JWT_ALGORITHM=HS256
ALLOWED_ORIGIN=http://127.0.0.1:5500
ALERT_EMAIL=ops@example.com
SLACK_WEBHOOK_URL=
DATABASE_URL=mongodb://localhost:27017
DATABASE_NAME=agentic_hub
ACCESS_TOKEN_MINUTES=120
```

### Variable details

`GEMINI_API_KEY`
Used for Gemini extraction and reasoning. If missing, the project falls back to demo behavior.

`JWT_SECRET`
Used to sign and verify JWT access tokens.

`JWT_ALGORITHM`
JWT signing algorithm. Default is `HS256`.

`ALLOWED_ORIGIN`
CORS origin allowed to call the backend.

`SLACK_WEBHOOK_URL`
Optional Slack webhook for alert delivery.

`DATABASE_URL`
MongoDB connection string.

`DATABASE_NAME`
Name of the MongoDB database used by the application.

`ACCESS_TOKEN_MINUTES`
Token expiration time in minutes.

## How the Backend Works

### Startup flow

When the app starts:

1. settings are loaded from environment variables
2. a MongoDB client is created
3. the selected database is prepared
4. indexes are created for documents, workflows, and audit events
5. the FastAPI app becomes ready to serve requests

### Authentication flow

This project includes a simple bootstrap login flow.

The token endpoint accepts a username and password. If the password matches the current demo password, the backend issues a signed JWT.

Important: this is only a local bootstrap mechanism. It is not a full production authentication system.

### Document ingestion flow

1. a user uploads a file to the ingest endpoint
2. the backend reads the raw bytes
3. Gemini is called when configured
4. the response is validated as `ExtractedInvoice`
5. the document metadata and extracted JSON are saved in MongoDB
6. an audit event is written
7. the saved record is returned to the client

### Query flow

1. the user sends a list of document IDs and a question
2. the backend checks that the requested documents belong to that user
3. an audit event is written
4. Gemini is called to answer the question
5. the answer is returned as a normal JSON response or as a stream

### Workflow flow

1. the user sends invoice objects and a threshold
2. the backend checks which invoices exceed the threshold
3. a workflow run is stored in MongoDB
4. an audit event is written
5. a background task optionally sends a Slack alert
6. the workflow result is returned to the client

## MongoDB Data Model

This project uses three main collections.

### `documents`

Stores uploaded or generated document records.

Example shape:

```json
{
  "id": "doc-abc123",
  "filename": "invoice.pdf",
  "content_type": "application/pdf",
  "owner_id": "admin",
  "source_kind": "upload",
  "extraction_status": "completed",
  "extracted_payload": "{...json string...}",
  "created_at": "2026-05-06T12:00:00Z"
}
```

### `workflows`

Stores workflow run history.

Example shape:

```json
{
  "id": "wf-123abc",
  "owner_id": "admin",
  "workflow_type": "flag_invoices",
  "status": "completed",
  "request_payload": "{...json string...}",
  "result_payload": "{...json string...}",
  "created_at": "2026-05-06T12:05:00Z",
  "updated_at": "2026-05-06T12:05:00Z"
}
```

### `audit_events`

Stores a lightweight history of important actions.

Example shape:

```json
{
  "id": "audit-1715000000000",
  "owner_id": "admin",
  "action": "document.ingested",
  "entity_id": "doc-abc123",
  "metadata_json": "{...json string...}",
  "created_at": "2026-05-06T12:01:00Z"
}
```

## API Endpoints

### `GET /health`

Returns basic service health data.

It includes:

- status
- whether Gemini is configured
- active database URL
- active database name
- current timestamp

### `POST /api/auth/token`

Issues a JWT access token.

Request body:

```json
{
  "username": "admin",
  "password": "admin123"
}
```

Response body:

```json
{
  "access_token": "...",
  "token_type": "bearer",
  "expires_at": "2026-05-06T14:00:00+00:00"
}
```

### `GET /api/documents`

Lists documents owned by the authenticated user.

### `GET /api/documents/{document_id}`

Returns the full details of a stored document, including the extracted invoice payload.

### `POST /api/documents/ingest`

Uploads and processes a file.

This is a multipart endpoint.

Form fields:

- `upload`: file
- `source_kind`: optional string, default `upload`

### `POST /api/documents/query`

Runs a standard reasoning query over one or more stored documents.

Request body:

```json
{
  "document_ids": ["doc-1", "doc-2"],
  "question": "Which invoices are above the monthly average?"
}
```

### `POST /api/documents/query/stream`

Runs a streaming reasoning query.

This endpoint returns server-sent events.

The stream emits stages such as:

- accepted
- delta
- completed

### `POST /api/workflows/flag-invoices`

Checks invoice totals against a threshold and records the workflow run.

Request body:

```json
{
  "invoices": [
    {
      "vendor": "Northwind",
      "invoice_number": "INV-001",
      "invoice_date": "2026-05-01",
      "currency": "USD",
      "subtotal": "450.00",
      "tax": "45.00",
      "total": "495.00",
      "items": [],
      "summary": "Office supplies"
    }
  ],
  "threshold": "500"
}
```

### `GET /api/workflows`

Lists workflow runs for the authenticated user.

## Core Pydantic Models

### `ExtractedInvoice`

Represents the structured invoice payload returned from Gemini or the fallback extractor.

Fields include:

- vendor
- invoice_number
- invoice_date
- currency
- subtotal
- tax
- total
- items
- summary

### `LineItem`

Represents one invoice line item.

### `QueryRequest`

Contains the selected document IDs and the user question.

### `WorkflowRequest`

Contains invoice records and the threshold used to flag them.

## Frontend Walkthrough

The frontend is designed as a control room rather than a marketing site.

### Left panel

This section contains:

- API base URL
- username
- password
- login button
- token field
- buttons to check health, load documents, and load workflows

### Main workspace

This section contains:

- a reasoning query panel
- a workflow trigger panel
- a documents list
- a workflows list

### Console panel

This shows:

- raw JSON responses
- errors
- streaming output

## Local Development Setup

### 1. Create and activate a virtual environment

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Prepare environment variables

```bash
cp .env.example .env
```

Then update `.env` with your real values.

### 4. Start MongoDB

You need a running MongoDB instance.

If MongoDB is installed locally, a common default is:

```text
mongodb://localhost:27017
```

### 5. Start the backend

```bash
uvicorn main:app --reload
```

### 6. Open the API docs

```text
http://127.0.0.1:8000/docs
```

### 7. Open the frontend

Open `frontend/index.html` in a browser or serve it with any static file server.

## Docker Usage

A backend Dockerfile and a root `docker-compose.yml` are included.

### Current Docker behavior

The current compose file starts the backend container only.

That means you still need to provide access to a MongoDB instance separately unless you extend the compose stack.

### Start with Docker Compose

```bash
docker compose up --build
```

## Rate Limiting

The API uses `slowapi` for rate limiting.

Examples from the current implementation:

- token issuance: 30 requests per minute
- document ingestion: 10 requests per minute
- normal queries: 20 requests per minute
- streaming queries: 10 requests per minute
- workflow listing: 30 requests per minute

This protects the service from accidental or abusive overuse.

## Logging

The backend uses `structlog`.

Important events are logged, including:

- Gemini extraction latency
- Gemini long-context query latency
- token issuance
- document ingestion
- workflow dispatch
- unhandled exceptions

## Security Notes

This project includes some good building blocks, but it is not fully production-hardened yet.

### Included now

- JWT-protected routes
- bearer token validation
- CORS configuration
- rate limiting
- audit logging

### Still needed for a true production deployment

- real user storage
- hashed passwords
- refresh tokens
- role-based access control
- tenant isolation
- secret management
- TLS and reverse proxy setup
- stronger request validation around uploaded content
- antivirus or file scanning if needed

## Gemini Integration Notes

When `GEMINI_API_KEY` is configured:

- uploads can be processed by Gemini 1.5 Flash for structured extraction
- document queries can be answered by Gemini 1.5 Pro

When the key is missing:

- extraction falls back to demo invoice data
- query responses fall back to a stub answer

This makes the project easier to develop locally before connecting a live model.

## Known Limitations

These are the main limitations of the current codebase.

- authentication uses a demo password instead of a real identity system
- extracted payloads and workflow payloads are stored as JSON strings rather than richer nested Mongo documents
- the frontend is a single-file console, not a full user-facing product
- Docker Compose does not yet include a MongoDB service
- there are no automated tests yet
- there is no migration/versioning strategy for data model changes
- there is no retry or circuit-breaker strategy around Gemini or Slack failures

## Recommended Next Improvements

If you want to push this toward a stronger enterprise implementation, the next steps should be:

1. Add a real MongoDB service to `docker-compose.yml`.
2. Replace the demo login flow with a proper user model and hashed passwords.
3. Store extracted payloads as real nested Mongo objects instead of serialized strings.
4. Add automated tests for auth, ingestion, query, and workflow paths.
5. Add OpenTelemetry tracing and metrics.
6. Move alerts and long-running jobs into a real worker queue.
7. Add file storage support for raw uploads.
8. Introduce tenant-aware document isolation.

## Who This Project Is Good For

This project is useful for:

- learning how FastAPI services are structured
- experimenting with Gemini document extraction
- building internal AI operations tools
- demonstrating backend engineering skills in a portfolio
- using MongoDB for AI-generated structured content

## Quick Start Summary

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload
```

Then:

1. make sure MongoDB is running
2. open the Swagger docs at `http://127.0.0.1:8000/docs`
3. open the frontend file in a browser
4. issue a token with username `admin` and password `admin123`
5. start testing document and workflow endpoints

## Final Notes

This project already demonstrates a solid mix of API development, AI integration, async request handling, document persistence, and workflow recording.

Its strongest current value is as an enterprise-style prototype and a strong learning project. With stronger auth, testing, deployment, and operational hardening, it can evolve into a much more serious production foundation.
