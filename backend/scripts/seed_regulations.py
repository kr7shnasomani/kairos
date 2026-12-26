"""
Seed regulatory framework — merges Concept nodes into Neo4j.
Run inside the API container:
  docker exec kairos-backend-api python scripts/seed_regulations.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import structlog
from neo4j import AsyncGraphDatabase

from api.config import settings

log = structlog.get_logger(__name__)

# Clause numbers and pages were read in the Gazette text (26 December 2026), and the duties are in our own words. The
# OISD standards are named by the subject on OISD's own list; their text is sold, so no clause of theirs is cited.
# Until then these eight said OISD-117, which is about fire protection at depots.
PNGRB = (
    "PNGRB (Technical Standards and Specifications including Safety Standards for Petroleum Refineries and Gas "
    "Processing Plants) Regulations, 2023, PDF page "
)

REGULATIONS = [
    # ── PNGRB refinery safety regulations, 2023: Schedule 3 (asset integrity), Schedule 6 (safety management) ──
    {
        "concept_id": "PNGRB-2023-3.4.5(b)(ii)",
        "replaces": "OISD-117-4.1.1",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(b)(ii)",
        "requirement_text": "Maintenance procedures should cover safety: the work permit, whether the job is done on line or off line, incident reporting and maintenance analysis. OISD-STD-240 covers rotary equipment.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": "pump",
        "authority_level": 1,
        "source": PNGRB + "133",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(c)(x)",
        "replaces": "OISD-117-4.1.2",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(c)(x)",
        "requirement_text": "Rotating equipment shall be monitored regularly, maintained preventively and overhauled as its manufacturer specifies. OISD-STD-240 covers rotary equipment.",
        "requires_document_type": ["inspection_report"],
        "applies_to_equipment_class": "pump",
        "authority_level": 1,
        "source": PNGRB + "134",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(c)(vi)",
        "replaces": "OISD-117-4.2.1",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(c)(vi)",
        "requirement_text": "Inspection shall cover the condition of vessels, by regular external checks in service and full inspection out of service. OISD-STD-128 covers unfired pressure vessels.",
        "requires_document_type": ["inspection_report"],
        "applies_to_equipment_class": "vessel",
        "authority_level": 1,
        "source": PNGRB + "133",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(c)(xxiv)",
        "replaces": "OISD-117-4.2.2",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(c)(xxiv)",
        "requirement_text": "As-built drawings and the manufacturer's inspection and testing certificates shall be kept and followed.",
        "requires_document_type": ["oem_manual"],
        "applies_to_equipment_class": "vessel",
        "authority_level": 1,
        "source": PNGRB + "134",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(a)(i)(I)",
        "replaces": "OISD-117-4.3.1",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(a)(i)(I)",
        "requirement_text": "The mechanical integrity programme should set maintenance procedures, test frequencies, acceptance criteria and training for inspectors. OISD-STD-132 covers pressure relieving devices.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": "valve",
        "authority_level": 1,
        "source": PNGRB + "133",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(c)(iii)",
        "replaces": "OISD-117-4.3.2",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(c)(iii)",
        "requirement_text": "Each inspection or test record should give the date, the person who did it, the equipment number, what was done and the result.",
        "requires_document_type": ["inspection_report"],
        "applies_to_equipment_class": "valve",
        "authority_level": 1,
        "source": PNGRB + "133",
    },
    {
        "concept_id": "PNGRB-2023-3.4.5(b)(vi)",
        "replaces": "OISD-117-5.1.1",
        "framework": "PNGRB_2023",
        "clause_id": "3.4.5(b)(vi)",
        "requirement_text": "Every maintenance procedure should be authorised before use. OISD-STD-240 covers rotary equipment.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": "compressor",
        "authority_level": 1,
        "source": PNGRB + "133",
    },
    {
        "concept_id": "PNGRB-2023-1.5.1(c)(xi)(IV)",
        "replaces": "OISD-117-5.1.2",
        "framework": "PNGRB_2023",
        "clause_id": "1.5.1(c)(xi)(IV)",
        "requirement_text": "Operating procedures shall cover emergency shutdown: when it is needed, and which qualified operator is responsible for it.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": "compressor",
        "authority_level": 1,
        "source": PNGRB + "178",
    },
    # ── ISO 45001:2018 — Occupational Health & Safety (all equipment) ─────────
    {
        "concept_id": "ISO-45001-8.1.1",
        "framework": "ISO_45001",
        "clause_id": "8.1.1",
        "requirement_text": "Operational planning and control procedures shall be established for all hazardous activities, including documented safe work instructions.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": None,  # applies to all
        "authority_level": 2,
    },
    {
        "concept_id": "ISO-45001-8.2",
        "replaces": "ISO-45001-8.2.1",  # the standard has no such sub-clause
        "framework": "ISO_45001",
        "clause_id": "8.2",
        "requirement_text": "Emergency preparedness and response procedures shall be documented, tested, and communicated to all personnel who may be involved.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": None,
        "authority_level": 2,
    },
    {
        "concept_id": "ISO-45001-9.1.1",
        "framework": "ISO_45001",
        "clause_id": "9.1.1",
        "requirement_text": "Performance monitoring and measurement procedures shall be in place for all safety-critical equipment to track against agreed operational parameters.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": None,
        "authority_level": 2,
    },
    {
        "concept_id": "ISO-45001-10.2",
        "replaces": "ISO-45001-10.2.1",  # the standard has no such sub-clause
        "framework": "ISO_45001",
        "clause_id": "10.2",
        "requirement_text": "Incident investigation procedures shall be documented and applied to all incidents and near-misses; findings shall feed corrective action tracking.",
        "requires_document_type": ["procedure"],
        "applies_to_equipment_class": None,
        "authority_level": 2,
    },
]

# Renames a clause seeded under a wrong number in place, so nothing is deleted. Does nothing the second time.
RENAME = """
MATCH (c:Concept {concept_id: $replaces})
WHERE NOT EXISTS { MATCH (:Concept {concept_id: $concept_id}) }
SET c.concept_id = $concept_id
"""

CYPHER = """
MERGE (c:Concept {concept_id: $concept_id})
ON CREATE SET
    c.type = 'Regulation',
    c.framework = $framework,
    c.clause_id = $clause_id,
    c.requirement_text = $requirement_text,
    c.applies_to_equipment_class = $applies_to_equipment_class,
    c.applies_to_sites = $applies_to_sites,
    c.source = $source,
    c.requires_document_type = $requires_document_type,
    c.authority_level = $authority_level
ON MATCH SET
    c.framework = $framework,
    c.clause_id = $clause_id,
    c.requirement_text = $requirement_text,
    c.applies_to_equipment_class = $applies_to_equipment_class,
    c.applies_to_sites = $applies_to_sites,
    c.source = $source,
    c.requires_document_type = $requires_document_type,
    c.authority_level = $authority_level
RETURN c.concept_id AS concept_id
"""


async def seed():
    driver = AsyncGraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD),
    )
    try:
        async with driver.session(database=settings.NEO4J_DATABASE) as session:
            for reg in REGULATIONS:
                if reg.get("replaces"):
                    await (await session.run(RENAME, replaces=reg["replaces"], concept_id=reg["concept_id"])).consume()
                result = await session.run(CYPHER, **{"applies_to_sites": None, "source": None, **reg})
                record = await result.single()
                log.info("regulation.seeded", concept_id=record["concept_id"])
        log.info("seed.complete", total=len(REGULATIONS))
    finally:
        await driver.close()


if __name__ == "__main__":
    asyncio.run(seed())
