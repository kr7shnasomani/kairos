"""
Off-Boarding Interview Worker — Layer 6: Retiring Expert Knowledge Transfer.
Generates graph-derived questions for each equipment family in an off-boarding programme.
"""

import asyncio
import re
import sys

sys.path.insert(0, "/app")

from datetime import UTC, datetime
from typing import Any

import structlog

from workers.celery_app import celery_app

log = structlog.get_logger(__name__)


@celery_app.task(
    queue="elicitation",
    name="workers.offboarding.generate_offboarding_questions",
    acks_late=True,
    time_limit=300,
    soft_time_limit=270,
)
def generate_offboarding_questions(item_id: str) -> dict[str, Any]:
    from api.services.http import run_with_client
    return run_with_client(_generate(item_id))


@celery_app.task(name="workers.offboarding.generate_due_questions")
def generate_due_questions() -> int:
    """Queue question generation for every session whose date has come (beat, every 15 minutes)."""
    from api.cloud import connect

    due = (
        connect()
        .table("offboarding_session_items").select("id")
        .eq("status", "pending").lte("scheduled_for", datetime.now(UTC).isoformat())
        .order("scheduled_for").limit(20).execute()
    ).data or []
    for row in due:
        generate_offboarding_questions.delay(row["id"])
    if due:
        log.info("offboarding.due_sessions_queued", count=len(due))
    return len(due)


async def _generate(item_id: str) -> dict[str, Any]:
    from neo4j import AsyncGraphDatabase

    from api.cloud import connect
    from api.config import Settings
    from api.services.corpus import interview_material
    from api.services.graph import GraphService
    from api.services.llm import LLMService
    from api.services.tenant import is_demo_id

    settings = Settings()
    db = connect()

    item_result = await asyncio.to_thread(
        lambda: db.table("offboarding_session_items")
        .select("id, session_id, session_number, equipment_family, status")
        .eq("id", item_id)
        .single()
        .execute()
    )
    item = item_result.data
    if item.get("status") != "pending":
        log.info("offboarding.skip_not_pending", item_id=item_id, status=item.get("status"))
        return {"skipped": True, "reason": "not_pending"}
    equipment_family = item["equipment_family"]
    session_id = item["session_id"]

    programme = await asyncio.to_thread(
        lambda: db.table("offboarding_sessions").select("personnel_id").eq("id", session_id).single().execute()
    )

    # What the vault already holds on this equipment family, in the expert's own plant
    driver = AsyncGraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD),
    )
    try:
        documents = await GraphService(driver, settings.NEO4J_DATABASE).interview_documents(
            equipment_class=equipment_family, showcase=is_demo_id(programme.data["personnel_id"]),
        )
    finally:
        await driver.close()
    known, unknown = await interview_material(db, documents)

    context_items: list[dict[str, Any]] = [
        {"text": f"Verified document on file: {m}", "confidence": 0.9, "authority_level": 2}
        for m in known
    ] + [
        {"text": f"Document on file that nobody has verified: {m}", "confidence": 0.4, "authority_level": 4}
        for m in unknown
    ]
    if not context_items:
        context_items = [{
            "text": f"No documented failure history for equipment family: {equipment_family}.",
            "confidence": 0.5,
            "authority_level": 3,
        }]

    llm = LLMService(settings)
    prompt = (
        f"You are interviewing a retiring expert about {equipment_family} equipment. "
        f"Verified documents on file: {known or ['none']}. "
        f"Documents on file that nobody has verified: {unknown or ['none']}. "
        "Generate 5 questions a retiring engineer would uniquely know — focus on failure attribution accuracy, "
        "non-obvious operating conditions, and historical incidents not fully documented."
    )
    llm_result = await llm.synthesize(prompt, context_items)
    answer_text = llm_result.get("answer") or ""

    answer_match = re.search(r"ANSWER:\s*(.+?)(?:\nCONFIDENCE:|$)", answer_text, re.DOTALL | re.IGNORECASE)
    answer_block = answer_match.group(1).strip() if answer_match else answer_text

    questions: list[str] = []
    for part in re.split(r"\d+[\.\)]\s+", answer_block):
        q = part.strip()
        if q and "?" in q:
            questions.append(q)
        if len(questions) >= 5:
            break

    if not questions:
        for line in answer_text.split("\n"):
            line = line.strip().lstrip("0123456789.-) ")
            if line and "?" in line:
                questions.append(line)
            if len(questions) >= 5:
                break

    if not questions:
        # ponytail: fallback so item always reaches questions_ready even on LLM failure
        # Families are stored as class keys ("ROTATING_CENTRIFUGAL_PUMP"); an expert reads prose.
        family = equipment_family.replace("_", " ").lower()
        questions = [
            f"What are the most common {family} failure modes you have encountered?",
            f"Which {family} failure scenarios are hardest to diagnose and why?",
            f"What operating conditions are most likely to cause {family} failures?",
            f"Are there undocumented workarounds or field tricks for {family} issues?",
            f"Which historical {family} incidents should future engineers know about?",
        ]

    await asyncio.to_thread(
        lambda: db.table("offboarding_session_items").update({
            "questions": questions,
            "status": "questions_ready",
        }).eq("id", item_id).eq("status", "pending").execute()  # a redelivered task never replaces questions already shown
    )

    log.info(
        "offboarding.questions_generated",
        item_id=item_id,
        session_id=session_id,
        equipment_family=equipment_family,
        count=len(questions),
    )
    return {"item_id": item_id, "equipment_family": equipment_family, "questions": questions}
