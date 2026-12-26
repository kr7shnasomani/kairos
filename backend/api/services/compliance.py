"""
Compliance gap rules shared by the compliance router and the asset pages: which clauses apply to an
asset, and what counts as evidence for one. One definition, so the two pages cannot disagree.
"""

from api.config import settings
from api.services.tenant import PUBLIC_PREFIX

# Gap detection — evaluated per (Regulation × applicable Asset) pair.
#
# A clause is *covered* for an asset when that asset has an active, non-superseded
# edge to a Document of the evidence type the clause actually requires
# (`reg.requires_document_type`, seeded in scripts/seed_regulations.py). Three outcomes:
#
#   gap                 no evidence document of the required type exists
#   unverified_evidence the document exists but no human has verified the edge
#   covered             verified evidence exists — not returned as a finding
#
# This replaces an earlier check that asked only "does this asset have any verified
# procedure at all", which ignored the clause entirely and — because nothing but manual
# quarantine promotion ever writes verification_status='verified' — reported every
# (regulation, asset) pair as a gap unconditionally.
#
# ponytail: `applies_to_equipment_class IS NULL` = clause applies to all equipment classes;
# `requires_document_type IS NULL` (pre-mapping seeds) = any document type counts, which
# keeps older graphs working instead of reporting a false gap on every clause.
# Evidence typing is exact document_type matching. Upgrade to embedding the clause's
# requirement_text against document chunks when clauses need finer granularity than type.
# `CALL { WITH reg, a ... }` is the pre-2025 subquery form. The modern `CALL (reg, a) { ... }`
# needs Neo4j 2025.01+, and the local-stores profile pins neo4j:5.20-community — this form
# runs on both 5.20 and Aura. Switch when the 5.20 pin moves.
_EVIDENCE_MATCH = """
  OPTIONAL MATCH (a)-[r:KNOWLEDGE_EDGE]->(d:Document)
  WHERE (r.valid_to IS NULL OR datetime(r.valid_to) > datetime())
    AND NOT r.verification_status IN ['superseded', 'disputed']
    AND (reg.requires_document_type IS NULL
         OR d.document_type IN reg.requires_document_type)
  RETURN count(DISTINCT d) AS evidence_count,
         count(DISTINCT CASE WHEN r.verification_status = 'verified' THEN d END) AS verified_count
"""

# Which equipment a clause applies to: by class, and by plant when the clause names its sites (an Indian duty
# says nothing about a refinery in New Mexico). A clause with no sites is the customer's own framework, so it
# covers every plant except public records.
CLAUSE_APPLIES = f"""(reg.applies_to_equipment_class IS NULL
    OR a.equipment_class = reg.applies_to_equipment_class
    OR a.equipment_class CONTAINS reg.applies_to_equipment_class
    OR reg.applies_to_equipment_class CONTAINS a.equipment_class)
  AND CASE WHEN reg.applies_to_sites IS NULL THEN NOT a.asset_id STARTS WITH '{PUBLIC_PREFIX}'
           ELSE a.site_id IN reg.applies_to_sites END"""

# Per-asset count of `gap` findings (no evidence of the required type), for the asset list and
# detail. Same applicability and evidence rules as /compliance/gaps, so the asset pages and the
# compliance page cannot disagree; they used to count open knowledge conflicts instead.
_GAP_COUNT_CYPHER = f"""
MATCH (reg:Concept {{type: 'Regulation'}})
MATCH (a:Asset)
WHERE {CLAUSE_APPLIES}
  AND a.asset_id IN $asset_ids
CALL {{
  WITH reg, a
  {_EVIDENCE_MATCH}
}}
WITH a, evidence_count
WHERE evidence_count = 0
RETURN a.asset_id AS asset_id, count(*) AS gaps
"""


async def compliance_gap_counts(driver, asset_ids: list[str]) -> dict[str, int]:
    """`gap` findings per asset id; an asset with none is absent (read it as 0)."""
    if not asset_ids:
        return {}
    async with driver.session(database=settings.NEO4J_DATABASE) as session:
        result = await session.run(_GAP_COUNT_CYPHER, asset_ids=asset_ids)
        return {r["asset_id"]: r["gaps"] async for r in result}
