from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import DESCENDING


def utc_now() -> datetime:
    """Get the current UTC time.
    This keeps saved records on one shared clock.
    It helps timestamps stay consistent across the app.
    """
    return datetime.now(timezone.utc)


def build_database_client(database_url: str) -> AsyncIOMotorClient:
    """Create a MongoDB client.
    This opens the main connection object for the app.
    Other helpers use it to reach the database.
    """
    return AsyncIOMotorClient(database_url)


def get_database(client: AsyncIOMotorClient, database_name: str) -> AsyncIOMotorDatabase:
    """Pick the MongoDB database to use.
    This keeps the app pointed at one named database.
    Collections are read from this object.
    """
    return client[database_name]


async def init_db(database: AsyncIOMotorDatabase) -> None:
    """Prepare MongoDB indexes used by the app.
    This makes common lookups faster as data grows.
    It runs once when the service starts.
    """
    await database.documents.create_index([("owner_id", DESCENDING), ("created_at", DESCENDING)])
    await database.workflows.create_index([("owner_id", DESCENDING), ("created_at", DESCENDING)])
    await database.audit_events.create_index([("owner_id", DESCENDING), ("created_at", DESCENDING)])


async def insert_document(database: AsyncIOMotorDatabase, payload: dict[str, Any]) -> None:
    """Save one document record in MongoDB.
    This stores the extracted data and file metadata.
    The API can read it back later.
    """
    await database.documents.insert_one(payload)


async def list_documents_for_owner(database: AsyncIOMotorDatabase, owner_id: str) -> list[dict[str, Any]]:
    """Load documents for one user.
    This returns the newest items first.
    The dashboard uses it for the document list.
    """
    return await database.documents.find({"owner_id": owner_id}).sort("created_at", DESCENDING).to_list(length=500)


async def get_document_for_owner(database: AsyncIOMotorDatabase, owner_id: str, document_id: str) -> dict[str, Any] | None:
    """Find one document owned by one user.
    This keeps users from seeing each other's records.
    It returns nothing when the document is missing.
    """
    return await database.documents.find_one({"id": document_id, "owner_id": owner_id})


async def list_documents_by_ids(database: AsyncIOMotorDatabase, owner_id: str, document_ids: list[str]) -> list[dict[str, Any]]:
    """Load many documents by id for one user.
    This is used before reasoning over a batch.
    It only returns records the user owns.
    """
    return await database.documents.find({"owner_id": owner_id, "id": {"$in": document_ids}}).to_list(length=len(document_ids))


async def insert_workflow_run(database: AsyncIOMotorDatabase, payload: dict[str, Any]) -> None:
    """Save one workflow run.
    This records what job was triggered and what happened.
    The operations screen reads it later.
    """
    await database.workflows.insert_one(payload)


async def list_workflows_for_owner(database: AsyncIOMotorDatabase, owner_id: str) -> list[dict[str, Any]]:
    """Load workflow history for one user.
    This returns the latest runs first.
    It helps track automation activity.
    """
    return await database.workflows.find({"owner_id": owner_id}).sort("created_at", DESCENDING).to_list(length=500)


async def log_audit(database: AsyncIOMotorDatabase, owner_id: str, action: str, entity_id: str | None = None, metadata: dict[str, Any] | None = None) -> None:
    """Write a small audit event.
    This keeps a basic history of important actions.
    It helps with review and debugging later.
    """
    await database.audit_events.insert_one(
        {
            "id": f"audit-{int(datetime.now(timezone.utc).timestamp() * 1000)}",
            "owner_id": owner_id,
            "action": action,
            "entity_id": entity_id,
            "metadata_json": json.dumps(metadata or {}, default=str),
            "created_at": utc_now(),
        }
    )