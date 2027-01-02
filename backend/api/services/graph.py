"""
Graph service — Neo4j temporal graph operations (Layer 4).
All write operations enforce the six mandatory edge properties.
"""

import re
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from typing import Any

import structlog
from neo4j import AsyncDriver

from api.services.corpus import REAL_ASSET_CYPHER
from api.services.limits import label
from api.services.tags import named_on
from api.services.tenant import DEMO_PREFIX, DEMO_VISIBLE_CYPHER, PUBLIC_PREFIX, SITE_PIN_CYPHER
from api.services.timeline import as_utc

log = structlog.get_logger(__name__)


# ARCHITECTURE.md §7: "traversal depth limits enforced by query policy". One named bound rather
# than a literal inlined per query, so a new variable-length traversal cannot quietly ship unbounded
# — an unbounded `*` on a temporal graph is the pathological case the section is about.
#
# 10 is deliberately generous: physical plant hierarchies (site → unit → system → equipment → part)
# are 4-6 deep, so this is headroom, not a working limit. It bounds the planner's work, it does not
# shape results. Raise it only with a `PROFILE` showing the deeper plan is still a seek + expand.
MAX_TRAVERSAL_DEPTH = 10

# What the pipeline's provenance edges say about the node at the far end of them.
_ENTITY_TYPE_BY_RELATIONSHIP = {
    "DOCUMENTED_BY": "asset_tag",
    "MENTIONS_PERSON": "person",
    "MENTIONS_ORGANISATION": "organisation",
    "CONTAINS_TOPOLOGY_ELEMENT": "topology_element",
}


def entities_from_edges(document_id: str, affected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn `get_blast_radius` rows into the extracted entities they record, one per value.

    Each row is an edge carrying this document's id; the entity is whichever endpoint is not the
    document itself (an Asset for `DOCUMENTED_BY`, a Person for `MENTIONS_PERSON`, ...).
    """
    entities: dict[tuple[str, str], dict[str, Any]] = {}
    for row in affected:
        edge = row.get("edge") or {}
        source, target = row.get("source") or {}, row.get("target") or {}
        node = target if source.get("document_id") == document_id else source
        if edge.get("value"):  # a limit: shown as what it says, not as the equipment it is about
            edge = {**edge, "relationship_type": "limit"}
            node = {"asset_id": node.get("asset_id"), "limit": f"{node.get('asset_id')}, {label(row['edge']['relationship_type']).lower()} {edge['value']}"}
        value = node.get("limit") or node.get("asset_id") or node.get("name") or node.get("tag_number") or node.get("element_id")
        if not value:
            continue
        relationship = str(edge.get("relationship_type") or "")
        entity_type = _ENTITY_TYPE_BY_RELATIONSHIP.get(relationship, relationship.lower() or "fact")
        confidence = min(max(float(edge.get("confidence") or 0.0), 0.0), 1.0)
        key = (entity_type, str(value))
        # Re-runs can link the same entity twice; keep the strongest link.
        if key in entities and entities[key]["confidence"] >= confidence:
            continue
        entities[key] = {
            "entity_type": entity_type,
            "value": str(value),
            "confidence": confidence,
            "linked_asset_id": node.get("asset_id"),
            "requires_review": edge.get("verification_status") != "verified",
        }
    return list(entities.values())


def person_names_from_edges(affected: list[dict[str, Any]]) -> list[str]:
    """Names of the Person nodes a document mentions — the redaction list for its export."""
    names = {
        str((row.get("target") or {}).get("name") or "").strip()
        for row in affected
        if (row.get("edge") or {}).get("relationship_type") == "MENTIONS_PERSON"
    }
    return sorted(n for n in names if n)



def _plain(entity: Any) -> dict[str, Any]:
    """A node or relationship as JSON-safe properties. Neo4j temporal values (`neo4j.time.DateTime`)
    are not serialisable: the blast radius of any document whose edges stored one answered 500."""
    return {k: (v.iso_format() if hasattr(v, "iso_format") else v) for k, v in dict(entity).items()}

# Read on their own, and again inside the transaction that replaces a document.
_LIMITS_IN_FORCE = """
MATCH (a:Asset)-[r:KNOWLEDGE_EDGE]->(:Concept)
WHERE a.asset_id IN $asset_ids AND r.value IS NOT NULL AND NOT coalesce(r.restated, false)
  AND ($ever OR (r.valid_to IS NULL OR datetime(r.valid_to) > datetime()) AND NOT r.verification_status IN ['superseded', 'disputed'])
RETURN DISTINCT a.asset_id AS asset_id, r
ORDER BY r.authority_level, r.valid_from DESC
"""
_LIMITS_OF_DOCUMENT = """
MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {document_id: $document_id}]->(:Concept)
WHERE r.value IS NOT NULL AND NOT coalesce(r.restated, false)
  AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime()) AND NOT r.verification_status IN ['superseded', 'disputed']
RETURN DISTINCT a.asset_id AS asset_id, r
"""
_VERIFY_LIMIT = """
MATCH ()-[r:KNOWLEDGE_EDGE {edge_id: $edge_id}]->(:Concept)
WHERE r.verification_status = 'unverified'
SET r.verification_status = 'verified'
"""
_CLOSE_DOCUMENT = """
MATCH ()-[r:KNOWLEDGE_EDGE {document_id: $document_id}]-()
WHERE (r.valid_to IS NULL OR datetime(r.valid_to) > datetime())
SET r.valid_to = $valid_to, r.verification_status = 'superseded'
RETURN count(DISTINCT r) AS closed
"""
_CLOSE_FACT = """
MATCH ()-[r:KNOWLEDGE_EDGE {edge_id: $edge_id}]->()
WHERE r.valid_to IS NULL OR datetime(r.valid_to) > datetime()
SET r.valid_to = $valid_to, r.verification_status = 'superseded'
"""
_DISPUTE_FACTS = """
MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {document_id: $document_id}]-()
WHERE a.asset_id IN $asset_ids
  AND (coalesce(r.verification_status, '') <> 'disputed' OR r.disputed_for = $why OR $take_over)
  AND ($relationship_type IS NULL OR r.relationship_type = $relationship_type)
  AND ($edge_id IS NULL OR r.edge_id = $edge_id) AND NOT r.edge_id IN $leave
  AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime())
WITH DISTINCT r, CASE WHEN r.verification_status = 'disputed' THEN r.disputed_was ELSE r.verification_status END AS was
SET r.verification_status = 'disputed', r.disputed_was = was, r.disputed_for = $why,
    r.disputed_by = $disputed_by, r.disputed_at = datetime()
RETURN r.edge_id AS edge_id, was
"""


async def _limits_on(run, asset_ids: Collection[str], *, ever: bool = False) -> dict[str, list[dict[str, Any]]]:
    """The limits in force on each of these assets. `run` is a session's or a transaction's."""
    found: dict[str, list[dict[str, Any]]] = {a: [] for a in asset_ids}
    async for record in await run(_LIMITS_IN_FORCE, asset_ids=list(asset_ids), ever=ever):
        found[record["asset_id"]].append(_plain(record["r"]))
    return found


class GraphService:
    """
    Service layer for all Neo4j temporal graph operations.
    Enforces: validity windows, authority hierarchy, provenance pointers,
    confidence scores, and verification status on every edge write.
    """

    # Relationship types that record PROVENANCE or STRUCTURE, never a claim about the asset.
    # Two of these on one asset is the normal, expected state — an archive holding several
    # documents about a pump is what an archive IS, and a document mentioning two people is not
    # a disagreement about who they are.
    #
    # This mattered: 93 of 94 live conflicts were `DOCUMENTED_BY`, so the entire governance queue
    # was co-documentation reported as contradiction, and the one real engineering conflict
    # (HE-301, 18.5 bar against 16.2 bar) was pushed off the first page by the noise.
    #
    # Only limits (`record_limit`) carry the value they assert, so only they can contradict one another
    # (`services/conflicts.py`). This list still says what counts as a fact on a page and in a search.
    NON_ASSERTING_RELATIONSHIPS = frozenset({
        "DOCUMENTED_BY",             # Asset → Document: provenance, not a claim
        "MENTIONS_PERSON",           # Document → Person: extraction provenance
        "MENTIONS_ORGANISATION",     # Document → Organisation: extraction provenance
        "CONTAINS_TOPOLOGY_ELEMENT", # Document → element: structural
    })

    @classmethod
    def is_asserting_relationship(cls, relationship_type: str | None) -> bool:
        """True when this edge type makes a claim that another source could contradict.

        Shared with `routers/governance.py`, which applies the same rule when reading the
        conflicts already stored in DSQL — those rows predate this guard and cannot be
        deleted (cloud data), so they are filtered on the way out instead.
        """
        return (relationship_type or "").upper() not in cls.NON_ASSERTING_RELATIONSHIPS

    def __init__(self, driver: AsyncDriver, database: str | None = None):
        self.driver = driver
        # Default to the configured database, not a hardcoded "neo4j" — Aura names its DB after the
        # instance id (eight hex characters), so callers that omit `database` must still hit the right one.
        if database is None:
            from api.config import settings
            database = settings.NEO4J_DATABASE
        self.database = database

    # -------------------------------------------------------------------------
    # Asset nodes (Layer 1)
    # -------------------------------------------------------------------------

    async def create_asset_node(self, asset_data: dict[str, Any]) -> str:
        """
        Creates or merges a canonical asset node. If parent_asset_id is provided,
        creates a PARENT_OF relationship from parent to this asset.
        """
        node_cypher = """
        MERGE (a:Asset {asset_id: $asset_id})
        ON CREATE SET
            a.tag_number = $tag_number,
            a.name = $name,
            a.equipment_class = $equipment_class,
            a.criticality = $criticality,
            a.site_id = $site_id,
            a.facility_id = $facility_id,
            a.eam_source = $eam_source,
            a.identity_confirmed = $identity_confirmed,
            a.created_at = $created_at
        RETURN a.asset_id AS asset_id
        """
        async with self.driver.session(database=self.database) as session:
            params = {k: v for k, v in asset_data.items() if k != "parent_asset_id"}
            params["created_at"] = datetime.now(UTC).isoformat()
            result = await session.run(node_cypher, **params)
            record = await result.single()
            asset_id = record["asset_id"]
        if asset_data.get("parent_asset_id"):
            await self.link_parent(asset_data["parent_asset_id"], asset_id)
        return asset_id

    async def link_parent(self, parent_asset_id: str, asset_id: str) -> None:
        async with self.driver.session(database=self.database) as session:
            await self._write(
                session, """
                MATCH (parent:Asset {asset_id: $parent_asset_id})
                MATCH (child:Asset {asset_id: $asset_id})
                MERGE (parent)-[:PARENT_OF]->(child)
                """,
                parent_asset_id=parent_asset_id, asset_id=asset_id,
            )

    async def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        # The parent lives only as a PARENT_OF edge (`create_asset_node` does not keep it as a
        # property), so the detail page's "Parent asset" always read "none" while the hierarchy
        # panel beside it showed one.
        cypher = """
        MATCH (a:Asset {asset_id: $asset_id})
        OPTIONAL MATCH (p:Asset)-[:PARENT_OF]->(a)
        RETURN a, head(collect(p.asset_id)) AS parent_asset_id
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, asset_id=asset_id)
            record = await result.single()
            if not record:
                return None
            return {**_plain(record["a"]), "parent_asset_id": record["parent_asset_id"]}

    async def existing_assets(self, asset_ids: list[str]) -> dict[str, str | None]:
        """`{asset id: site}` for those of these ids that already exist. One round-trip, not one per id.

        UNWIND rather than a loop of `get_asset` calls: a golden-record import checks thousands
        of ids at once, and the per-id form turns an existence check into the slowest part of
        the import. Uses the `asset_id_unique` index, so each lookup is a seek.
        """
        if not asset_ids:
            return {}
        cypher = """
        UNWIND $asset_ids AS aid
        MATCH (a:Asset {asset_id: aid})
        RETURN a.asset_id AS asset_id, a.site_id AS site_id
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, asset_ids=asset_ids)
            return {record["asset_id"]: record["site_id"] async for record in result}

    async def list_assets(
        self,
        site_id: str | None = None,
        equipment_class: str | None = None,
        skip: int = 0,
        limit: int = 50,
        hide_demo: bool = True,
    ) -> dict[str, Any]:
        """Returns paginated asset list with total count. Authority pre-filter before traversal.

        `hide_demo` defaults to True: showcase assets are shown only to a caller that asks for them
        (the demo role), so a new caller cannot leak them by forgetting the argument.
        """
        where_clauses = []
        params: dict[str, Any] = {"skip": skip, "limit": limit, "hide_demo": hide_demo}
        if site_id:
            where_clauses.append(SITE_PIN_CYPHER)
            params["site_id"] = site_id
        if equipment_class:
            where_clauses.append("a.equipment_class = $equipment_class")
            params["equipment_class"] = equipment_class

        where = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        list_where = "WHERE " + " AND ".join([*where_clauses, REAL_ASSET_CYPHER, DEMO_VISIBLE_CYPHER])

        list_cypher = f"""
        MATCH (a:Asset) {list_where}
        RETURN a
        ORDER BY a.created_at DESC
        SKIP $skip LIMIT $limit
        """
        # One pass counts both sides, so the response can say how many test assets it hid
        # (services/corpus.py: a filter that hides its own effect is how numbers go wrong).
        count_cypher = f"""
        MATCH (a:Asset) {where}
        RETURN count(CASE WHEN {REAL_ASSET_CYPHER} AND {DEMO_VISIBLE_CYPHER} THEN 1 END) AS total,
               count(CASE WHEN NOT {REAL_ASSET_CYPHER} AND {DEMO_VISIBLE_CYPHER} THEN 1 END) AS excluded
        """

        async with self.driver.session(database=self.database) as session:
            count_result = await session.run(count_cypher, **{k: v for k, v in params.items() if k not in ("skip", "limit")})
            count_record = await count_result.single()
            total = count_record["total"] if count_record else 0
            excluded = count_record["excluded"] if count_record else 0

            list_result = await session.run(list_cypher, **params)
            assets = [_plain(record["a"]) async for record in list_result]

        return {"assets": assets, "total": total, "excluded_test_assets": excluded}

    async def get_asset_hierarchy(self, asset_id: str) -> dict[str, Any] | None:
        """
        Returns the asset's position in the hierarchy:
        ancestors (walk up the PARENT_OF chain, bounded by `MAX_TRAVERSAL_DEPTH`) and direct
        children.
        """
        asset_cypher = "MATCH (a:Asset {asset_id: $asset_id}) RETURN a"
        # Depth interpolated from the module policy, not written inline. Cypher cannot parameterise
        # a variable-length bound (`*1..$n` is a syntax error), so it is an f-string over an int
        # constant — never over user input.
        ancestors_cypher = f"""
        MATCH path = (a:Asset {{asset_id: $asset_id}})<-[:PARENT_OF*1..{MAX_TRAVERSAL_DEPTH}]-(ancestor:Asset)
        WITH ancestor, max(length(path)) AS depth
        RETURN ancestor
        ORDER BY depth DESC
        """
        # Ordered by depth, not created_at: a parent registered after its child printed the chain
        # out of order. Children by id, so P-1101A comes before P-1101B.
        children_cypher = """
        MATCH (a:Asset {asset_id: $asset_id})-[:PARENT_OF]->(child:Asset)
        RETURN child
        ORDER BY child.asset_id
        """
        async with self.driver.session(database=self.database) as session:
            asset_result = await session.run(asset_cypher, asset_id=asset_id)
            asset_record = await asset_result.single()
            if not asset_record:
                return None

            asset = dict(asset_record["a"])

            anc_result = await session.run(ancestors_cypher, asset_id=asset_id)
            ancestors = [_plain(record["ancestor"]) async for record in anc_result]

            ch_result = await session.run(children_cypher, asset_id=asset_id)
            children = [_plain(record["child"]) async for record in ch_result]

        return {"asset": asset, "ancestors": ancestors, "children": children}

    # -------------------------------------------------------------------------
    # Knowledge edges (Layer 4 — all five properties enforced)
    # -------------------------------------------------------------------------

    # Maps Neo4j node labels to their primary key property name
    _LABEL_ID_FIELD = {
        "Asset": "asset_id",
        "Document": "document_id",
        "Event": "event_id",
        "Concept": "concept_id",
        "Person": "person_id",
        "Organisation": "org_id",
    }

    @staticmethod
    async def _write(session, cypher: str, **params: Any) -> None:
        """Run a write that returns nothing, and read its result. The driver drops an error that comes in after
        the query was accepted, unless someone reads the result: the write was lost and nothing knew."""
        await (await session.run(cypher, **params)).consume()

    async def merge_document_node(self, document_id: str, props: dict[str, Any] | None = None) -> None:
        """MERGE a Document node into Neo4j (idempotent). Called before creating edges to it."""
        cypher = """
        MERGE (d:Document {document_id: $document_id})
        ON CREATE SET d += $props, d.created_at = $created_at
        """
        async with self.driver.session(database=self.database) as session:
            await self._write(
                session, cypher,
                document_id=document_id,
                props=props or {},
                created_at=datetime.now(UTC).isoformat(),
            )

    @staticmethod
    def topology_node_id(document_id: str, element_id: str) -> str:
        """Graph node id of a P&ID element, scoped to its drawing.

        The vision model numbers elements per drawing ("TOPO-EQ-001"), so a bare id MERGEs two
        drawings onto one Concept and lets one document's edges, labels and verification attach to
        another's elements. DSQL rows keep the raw element id; only the graph node is prefixed.
        """
        return f"{document_id}:{element_id}"

    async def merge_concept_node(self, concept_id: str, props: dict[str, Any] | None = None) -> None:
        """MERGE a Concept node into Neo4j (idempotent). Used for topology elements, regulations, etc."""
        cypher = """
        MERGE (c:Concept {concept_id: $concept_id})
        ON CREATE SET c += $props, c.created_at = $created_at
        """
        async with self.driver.session(database=self.database) as session:
            await self._write(
                session, cypher,
                concept_id=concept_id,
                props=props or {},
                created_at=datetime.now(UTC).isoformat(),
            )

    async def merge_event_node(
        self,
        event_id: str,
        event_type: str,
        occurred_at: str,
        asset_id: str | None = None,
        props: dict[str, Any] | None = None,
    ) -> None:
        """MERGE an Event node and link it to its asset (Layer 4).

        `Event` is one of the six designed node types and the only one with an index already
        declared for it (`event_type_idx`, `event_occurred_idx` in `init_schema.cypher`) that
        nothing ever wrote to. Operational events lived only in DSQL, so a graph traversal
        could not reach them: `get_last_inspection_date` originally matched `(e:Event)` and was
        therefore permanently `null`, and was rewritten to read an edge instead.

        The `OCCURRED_ON` edge is a plain relationship, not a `KNOWLEDGE_EDGE` — an event is a
        fact about the world with its own timestamp, not a temporal knowledge assertion that
        could be superseded or carry an authority level. Overloading `KNOWLEDGE_EDGE` here would
        put rows into every authority-filtered query that are not knowledge claims.

        Best-effort by design: DSQL is the system of record for events, so a graph write
        failure must never fail the event ingest.
        """
        cypher = """
        MERGE (e:Event {event_id: $event_id})
        ON CREATE SET e.event_type = $event_type,
                      e.occurred_at = $occurred_at,
                      e.asset_id = $asset_id,
                      e += $props,
                      e.created_at = $created_at
        WITH e
        OPTIONAL MATCH (a:Asset {asset_id: $asset_id})
        // Conditional MERGE: an event may reference no asset (plant-state changes) or an asset
        // not yet in the MDM backbone. FOREACH-over-a-CASE is the idiom that skips the write
        // without a subquery — `CALL { }` without a variable scope clause is deprecated, and a
        // plain MATCH would drop the Event row entirely when the asset is absent.
        FOREACH (_ IN CASE WHEN a IS NULL THEN [] ELSE [1] END |
            MERGE (a)-[:OCCURRED_ON]->(e)
        )
        RETURN e.event_id AS event_id
        """
        try:
            async with self.driver.session(database=self.database) as session:
                await self._write(
                    session, cypher,
                    event_id=str(event_id),
                    event_type=event_type,
                    occurred_at=occurred_at,
                    asset_id=asset_id,
                    props=props or {},
                    created_at=datetime.now(UTC).isoformat(),
                )
        except Exception as exc:
            log.warning(
                "graph.event_node_failed",
                event_id=str(event_id), event_type=event_type, error=str(exc),
            )

    @staticmethod
    def entity_node_id(entity_type: str, text: str) -> str:
        """Deterministic node id for an extracted PERSON / ORGANIZATION.

        Same person named in two documents must MERGE onto one node, so the id is derived from
        the normalised surface form rather than generated — a uuid would create a new node per
        mention and the graph would hold ten "Rohit Menon"s with one edge each.

        Deliberately naive: case-folded, whitespace-collapsed. Real entity resolution (nicknames,
        initials, transliteration) is Layer 1's job for assets and is not attempted here; two
        spellings of a name stay two nodes, which is visible and fixable, rather than being
        silently merged onto the wrong person.
        """
        slug = "-".join(text.split()).upper()
        prefix = "PERSON" if entity_type.upper() == "PERSON" else "ORG"
        return f"{prefix}-{slug}"

    async def merge_person_node(self, person_id: str, props: dict[str, Any] | None = None) -> None:
        """MERGE a Person node (idempotent). Layer 4 designates Person a first-class node type."""
        cypher = """
        MERGE (p:Person {person_id: $person_id})
        ON CREATE SET p += $props, p.created_at = $created_at
        """
        async with self.driver.session(database=self.database) as session:
            await self._write(
                session, cypher,
                person_id=person_id,
                props=props or {},
                created_at=datetime.now(UTC).isoformat(),
            )

    async def person_names(self, limit: int = 5000) -> list[str]:
        """Every Person node's name: the redaction list for an export that is not tied to one
        document (the audit log). Read-only."""
        cypher = "MATCH (p:Person) WHERE p.name IS NOT NULL RETURN DISTINCT p.name AS name LIMIT $limit"
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, limit=limit)
            return [r["name"] async for r in result if r["name"]]

    async def merge_organisation_node(self, org_id: str, props: dict[str, Any] | None = None) -> None:
        """MERGE an Organisation node (idempotent).

        Label is `Organisation` — the spelling `db/neo4j/init_schema.cypher` declares the
        uniqueness constraint for and seeds `KAIROS_PLATFORM` under. `Organization` would create
        a second, unconstrained label that looks identical in query output.
        """
        cypher = """
        MERGE (o:Organisation {org_id: $org_id})
        ON CREATE SET o += $props, o.created_at = $created_at
        """
        async with self.driver.session(database=self.database) as session:
            await self._write(
                session, cypher,
                org_id=org_id,
                props=props or {},
                created_at=datetime.now(UTC).isoformat(),
            )

    async def link_mention(
        self, document_id: str, entity_type: str, name: str, *, source: str,
        valid_from: datetime, authority_level: int, confidence: float,
    ) -> None:
        """MERGE the PERSON / ORGANIZATION node a document names, and the edge that links the two."""
        node_id = self.entity_node_id(entity_type, name)
        props = {"name": name, "source": source}
        if entity_type == "PERSON":
            await self.merge_person_node(node_id, props)
            label, rel = "Person", "MENTIONS_PERSON"
        else:
            await self.merge_organisation_node(node_id, props)
            label, rel = "Organisation", "MENTIONS_ORGANISATION"
        edge = await self.create_knowledge_edge(
            source_id=document_id, source_label="Document", target_id=node_id, target_label=label,
            relationship_type=rel, valid_from=valid_from, authority_level=authority_level,
            document_id=document_id, confidence=confidence, verification_status="unverified",
        )
        if not edge["written"]:
            raise RuntimeError(f"{document_id} or {node_id} is not in the graph, so they were not linked")

    async def interview_documents(
        self, *, asset_id: str | None = None, equipment_class: str | None = None, showcase: bool = False, limit: int = 25
    ) -> list[dict[str, Any]]:
        """The current authority 1 to 3 documents of one asset, or of a whole equipment class in one plant (the
        real one, or the showcase), with whether any of their links is verified. Document nodes carry no name:
        callers read it from the vault."""
        cypher = """
        MATCH (a:Asset)-[r:KNOWLEDGE_EDGE]->(d:Document)
        WHERE (a.asset_id = $asset_id OR (toLower(a.equipment_class) = toLower($equipment_class)
               AND (a.asset_id STARTS WITH $demo_prefix) = $showcase AND NOT a.asset_id STARTS WITH $public_prefix))
          AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime())
          AND datetime(r.valid_from) <= datetime()
          AND r.authority_level <= 3
        WITH d.document_id AS document_id, max(r.confidence) AS confidence,
             max(CASE WHEN r.verification_status = 'verified' AND r.confidence >= 0.7 THEN 1 ELSE 0 END) AS verified
        RETURN document_id, verified = 1 AS verified
        ORDER BY verified DESC, confidence DESC, document_id
        LIMIT $limit
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(
                cypher, asset_id=asset_id, equipment_class=equipment_class, showcase=showcase,
                demo_prefix=DEMO_PREFIX, public_prefix=PUBLIC_PREFIX, limit=limit,
            )
            return [dict(r) async for r in result]

    # Sentinel: stored as valid_to when the edge has no expiry yet.
    # Neo4j drops null properties, so we use far-future to guarantee the key exists.
    _OPEN_VALID_TO = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)

    async def create_knowledge_edge(
        self,
        source_id: str,
        source_label: str,
        target_id: str,
        target_label: str,
        relationship_type: str,
        # Six mandatory edge properties:
        valid_from: datetime,
        authority_level: int,
        document_id: str,
        confidence: float,
        verification_status: str = "unverified",
        valid_to: datetime | None = None,
        edge_id: str | None = None,
        props: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Creates a temporal knowledge edge with all six mandatory properties.
        Labels must be from the known node label set (validated against whitelist).
        Returns {"edge_id": str, "written": bool}. `props` go on the edge beside the six.
        """
        if source_label not in self._LABEL_ID_FIELD or target_label not in self._LABEL_ID_FIELD:
            raise ValueError(f"Unknown label: {source_label!r} or {target_label!r}")
        if not (1 <= authority_level <= 5):
            raise ValueError(f"authority_level must be 1-5, got {authority_level}")
        if not (0.0 <= confidence <= 1.0):
            raise ValueError(f"confidence must be 0.0-1.0, got {confidence}")

        src_field = self._LABEL_ID_FIELD[source_label]
        tgt_field = self._LABEL_ID_FIELD[target_label]
        edge_id = edge_id or f"{source_id}_{relationship_type}_{target_id}_{valid_from.isoformat()}"

        cypher = f"""
        MATCH (src:{source_label} {{{src_field}: $source_id}})
        MATCH (tgt:{target_label} {{{tgt_field}: $target_id}})
        MERGE (src)-[r:KNOWLEDGE_EDGE {{edge_id: $edge_id}}]->(tgt)
        // edge_id is deterministic, so a Temporal retry of the same write finds the edge instead of
        // adding a duplicate. ON CREATE only: a retry must not reopen a window closed since.
        ON CREATE SET
            r += $props,
            r.relationship_type = $relationship_type,
            r.valid_from = $valid_from,
            r.valid_to = $valid_to,
            r.authority_level = $authority_level,
            r.document_id = $document_id,
            r.confidence = $confidence,
            r.verification_status = $verification_status
        RETURN r.edge_id AS edge_id
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(
                cypher,
                source_id=source_id,
                target_id=target_id,
                relationship_type=relationship_type,
                edge_id=edge_id,
                valid_from=valid_from.isoformat(),
                valid_to=(valid_to or self._OPEN_VALID_TO).isoformat(),
                authority_level=authority_level,
                document_id=document_id,
                confidence=confidence,
                verification_status=verification_status,
                props=props or {},
            )
            record = await result.single()

        # `written` is False when either node was missing: MATCH found nothing, so no edge exists.
        return {"edge_id": record["edge_id"] if record else edge_id, "written": record is not None}

    async def record_limit(
        self, asset_id: str, parameter: str, value: str, quote: str, *, restated: bool, document_id: str,
        valid_from: datetime, authority_level: int, confidence: float, verification_status: str = "unverified",
    ) -> dict[str, Any]:
        """Store that a document gives `value` as this limit of the asset.

        The edge goes to a node for the limit, not to the document, so nothing that reads an asset's documents
        (compliance evidence, interviews, the graph page) counts a limit as one more link to the paper.
        `restated`: the document repeats a limit and does not set it, so it contradicts nobody.
        """
        concept_id = f"LIMIT-{parameter}"
        await self.merge_concept_node(concept_id, {"type": "Limit", "name": parameter})
        return await self.create_knowledge_edge(
            source_id=asset_id, source_label="Asset", target_id=concept_id, target_label="Concept",
            relationship_type=parameter, valid_from=valid_from, authority_level=authority_level,
            document_id=document_id, confidence=confidence, verification_status=verification_status,
            # The document and the value are in the id: two documents of one day share the node.
            edge_id=f"{asset_id}_{parameter}_{document_id}_{value}_{valid_from.isoformat()}",
            props={"value": value, "quote": quote, "restated": restated},
        )

    async def limits_in_force(self, asset_id: str, *, ever: bool = False) -> list[dict[str, Any]]:
        """The limits current documents set for the asset, the highest authority first and then the newest. `ever`
        adds those that were closed or marked wrong since."""
        return (await self.limits_on([asset_id], ever=ever))[asset_id]

    async def limits_on(self, asset_ids: Collection[str], *, ever: bool = False) -> dict[str, list[dict[str, Any]]]:
        """`limits_in_force` of several assets, in one question."""
        async with self.driver.session(database=self.database) as session:
            return await _limits_on(session.run, asset_ids, ever=ever)

    async def limits_of_document(self, document_id: str) -> list[dict[str, Any]]:
        """The limits in force this document sets, each with its `asset_id`."""
        async with self.driver.session(database=self.database) as session:
            result = await session.run(_LIMITS_OF_DOCUMENT, document_id=document_id)
            return [_plain(record["r"]) | {"asset_id": record["asset_id"]} async for record in result]

    async def refused_limits(self, document_id: str) -> list[dict[str, Any]]:
        """The limits this document gives that a person marked wrong, each with its `asset_id`."""
        cypher = """
        MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {document_id: $document_id, verification_status: 'disputed'}]->(:Concept)
        WHERE r.value IS NOT NULL
        RETURN DISTINCT a.asset_id AS asset_id, r
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, document_id=document_id)
            return [_plain(record["r"]) | {"asset_id": record["asset_id"]} async for record in result]

    async def documents_about(self, asset_id: str) -> list[str]:
        """Every document with a fact about the asset, also a fact closed since: the paper still says it."""
        cypher = """
        MATCH (:Asset {asset_id: $asset_id})-[r:KNOWLEDGE_EDGE]->()
        WHERE r.document_id IS NOT NULL AND r.verification_status <> 'disputed'
        RETURN DISTINCT r.document_id AS document_id
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, asset_id=asset_id)
            return [record["document_id"] async for record in result]

    async def assets_of(self, document_id: str) -> list[str]:
        """`documents_about` from the other end: every asset the document has a fact about."""
        cypher = """
        MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {document_id: $document_id}]->()
        WHERE r.verification_status <> 'disputed'
        RETURN DISTINCT a.asset_id AS asset_id
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, document_id=document_id)
            return [record["asset_id"] async for record in result]

    async def verify_limit(self, edge_id: str) -> None:
        """Mark a limit as confirmed by a person, unless it has been withdrawn or disputed."""
        async with self.driver.session(database=self.database) as session:
            await self._write(session, _VERIFY_LIMIT, edge_id=edge_id)

    async def close_validity_windows_for_document(self, document_id: str, valid_to: datetime) -> int:
        """
        Closes all active edges that reference a specific document (document supersession).
        Returns the count of edges closed. Never deletes — only sets valid_to + status.
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(_CLOSE_DOCUMENT, document_id=document_id, valid_to=valid_to.isoformat())
            record = await result.single()
            return record["closed"] if record else 0

    async def replace_document(
        self, document_id: str, valid_to: datetime, may: Callable[[list[dict[str, Any]], dict[str, list[dict[str, Any]]]], list[str] | None],
    ) -> int | None:
        """Close every open fact of a document that is being replaced, unless `may` says no. It gets the limits the
        document sets and those in force on the same equipment, and answers with the facts to mark as confirmed, or None.

        Read, decided and written in one transaction that holds the equipment: of two papers replaced at the same
        moment each saw the other's limit still there, and none was left. Returns the count, or None when refused.
        """
        async def work(tx) -> int | None:
            # A write lock lasts to the end of the transaction. In one order, so two of them cannot wait for each other.
            await (await tx.run(
                "MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {document_id: $document_id}]->(:Concept) WHERE r.value IS NOT NULL "
                "WITH DISTINCT a ORDER BY a.asset_id SET a.replacing = true REMOVE a.replacing", document_id=document_id,
            )).consume()
            own = [_plain(r["r"]) | {"asset_id": r["asset_id"]} async for r in await tx.run(_LIMITS_OF_DOCUMENT, document_id=document_id)]
            if (confirmed := may(own, await _limits_on(tx.run, {f["asset_id"] for f in own}))) is None:
                return None
            for edge_id in confirmed:
                await (await tx.run(_VERIFY_LIMIT, edge_id=edge_id)).consume()
            record = await (await tx.run(_CLOSE_DOCUMENT, document_id=document_id, valid_to=valid_to.isoformat())).single()
            return record["closed"] if record else 0

        async with self.driver.session(database=self.database) as session:
            return await session.execute_write(work)

    async def settle_limits(
        self, asset_id: str | None, at: datetime, decide: Callable[[list[dict[str, Any]]], dict[str, list] | None], *, by: str, why: str,
    ) -> list[dict[str, Any]] | None:
        """Decide between the limits of one asset, in one transaction that holds it, as `replace_document` does: an
        approval looked, a paper was replaced, and the approval then closed the only limit that was left.

        `decide` gets the limits in force and answers what to do, or None for nothing: `close` and `confirm` list facts
        by id, `dispute` lists (document, kind of limit, id of the fact or None for all of that kind). Returns the facts
        it disputed, or None when nothing was done. Doing the same again changes nothing.
        """
        async def work(tx) -> list[dict[str, Any]] | None:
            limits = []
            if asset_id:
                await (await tx.run("MATCH (a:Asset {asset_id: $asset_id}) SET a.replacing = true REMOVE a.replacing", asset_id=asset_id)).consume()
                limits = (await _limits_on(tx.run, [asset_id]))[asset_id]
            if (todo := decide(limits)) is None:
                return None
            for edge_id in todo.get("close", []):
                await (await tx.run(_CLOSE_FACT, edge_id=edge_id, valid_to=at.isoformat())).consume()
            for edge_id in todo.get("confirm", []):
                await (await tx.run(_VERIFY_LIMIT, edge_id=edge_id)).consume()
            return [dict(r) for document_id, kind, edge_id in todo.get("dispute", []) async for r in await tx.run(
                _DISPUTE_FACTS, document_id=document_id, asset_ids=[asset_id], disputed_by=by, why=why, relationship_type=kind,
                take_over=True, edge_id=edge_id, leave=[],
            )]

        async with self.driver.session(database=self.database) as session:
            return await session.execute_write(work)

    async def isolates(self, document_id: str) -> list[str]:
        """The parts of this drawing an engineer confirmed, each with what it is now: permits take isolation points from
        them. One that was rejected since still counts, or one person could reject them all and replace the drawing."""
        cypher = """
        MATCH (:Document {document_id: $document_id})-[r:KNOWLEDGE_EDGE {relationship_type: 'CONTAINS_TOPOLOGY_ELEMENT'}]->(c)
        WHERE (r.valid_to IS NULL OR datetime(r.valid_to) > datetime()) AND (r.verification_status = 'verified' OR r.was_verified)
        RETURN c.concept_id + ' ' + r.verification_status AS part ORDER BY part
        """
        async with self.driver.session(database=self.database) as session:
            return [r["part"] async for r in await session.run(cypher, document_id=document_id)]

    async def dispute_document_facts(
        self, document_id: str, asset_ids: list[str], disputed_by: str, *, why: str, relationship_type: str | None = None,
        take_over: bool = False, edge_id: str | None = None, leave: Collection[str] = (),
    ) -> list[dict[str, Any]]:
        """Mark the open facts `document_id` states about these assets as disputed, on a reviewer's word.

        The window stays open: the document is still in force, but nothing counts these facts as verified
        any more. Returns each fact with the status it had. `why` is the review item or conflict that decided it:
        run again for the same one, the facts it marked are returned again, and those disputed for another
        reason are left out, unless `take_over`: then this reason replaces theirs, and only it can restore them.
        `relationship_type` keeps it to one kind of fact, `edge_id` to one fact, and `leave` names facts not to touch.
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(
                _DISPUTE_FACTS, document_id=document_id, asset_ids=asset_ids, disputed_by=disputed_by, why=why, relationship_type=relationship_type,
                take_over=take_over, edge_id=edge_id, leave=list(leave),
            )
            return [dict(r) async for r in result]

    async def is_fact_disputed(self, document_id: str, asset_id: str, relationship_type: str) -> bool:
        """Whether this document's open facts of this kind on the asset are all disputed, and there is at least one."""
        cypher = """
        MATCH (a:Asset {asset_id: $asset_id})-[r:KNOWLEDGE_EDGE {document_id: $document_id, relationship_type: $relationship_type}]-()
        WHERE r.valid_to IS NULL OR datetime(r.valid_to) > datetime()
        RETURN count(r) > 0 AND count(r) = sum(CASE WHEN r.verification_status = 'disputed' THEN 1 ELSE 0 END) AS disputed
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, document_id=document_id, asset_id=asset_id, relationship_type=relationship_type)
            record = await result.single()
        return bool(record and record["disputed"])

    async def restore_document_facts(self, asset_ids: list[str], *, why: str, still_wrong: list[str]) -> None:
        """Give back their earlier status to the facts on these assets that `why` had disputed, except those of the
        documents in `still_wrong`. For an answer that stopped halfway and was then given differently."""
        cypher = """
        MATCH (a:Asset)-[r:KNOWLEDGE_EDGE {verification_status: 'disputed', disputed_for: $why}]-()
        WHERE a.asset_id IN $asset_ids AND NOT r.document_id IN $still_wrong
        SET r.verification_status = r.disputed_was
        REMOVE r.disputed_was, r.disputed_for, r.disputed_by, r.disputed_at
        """
        async with self.driver.session(database=self.database) as session:
            await self._write(session, cypher, asset_ids=asset_ids, why=why, still_wrong=still_wrong)

    async def drawings_showing(self, labels: Collection[str]) -> list[dict[str, Any]]:
        """The drawings that print one of these tags: {document_id, sure, label, status}. `sure` is False where the label
        only may mean it ("20-P-101" for P-101), and where no engineer verified the label: a tag the model misread is
        another machine's. What a drawing says about isolation comes from
        `get_verified_topology_for_asset` alone.
        shortcut: the query keeps what shares the letters and either the number or a list, and `tags.named_on` decides.
        That reads some thousand labels; store the names a label gives with it past some hundred thousand."""
        wanted = [{"name": n.upper(), "letters": m[1], "number": m[2]} if (m := re.search(r"([A-Z]+)[^A-Z]*?0*(\d+)[^\d]*$", n.upper())) else {"name": n.upper(), "letters": None, "number": None}
                  for n in labels]
        cypher = """
        MATCH (d:Document)-[r:KNOWLEDGE_EDGE {relationship_type: 'CONTAINS_TOPOLOGY_ELEMENT'}]->(c:Concept)
        WITH d.document_id AS document_id, toStringOrNull(c.label) AS printed, collect(DISTINCT r.verification_status) AS statuses
        WITH document_id, printed, statuses, toUpper(printed) AS said
        WHERE any(w IN $wanted WHERE said = w.name OR said CONTAINS w.letters AND (said CONTAINS w.number OR said =~ $several) OR printed =~ $wide)
        RETURN document_id, printed, statuses
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, wanted=wanted, several=r"(?s).*\d\D+\d.*", wide="(?s).*[\uff01-\uff5e\u00b2\u00b3\u00b9].*")  # full-width print, which the query does not normalise
            rows = [(r["document_id"], r["printed"], r["statuses"]) async for r in result]
        found: dict[str, dict[str, Any]] = {}
        for document, printed, statuses in rows:
            status = next((s for s in ("verified", "disputed") if s in statuses), "unverified")
            # A tank called "A" would be in every label.
            read = [named_on(printed, w["name"]) if w["letters"] else printed.upper() == w["name"] for w in wanted]
            sure = True in read and status == "verified"
            if sure or (True in read or None in read) and document not in found:
                found[document] = {"document_id": document, "sure": sure, "label": printed, "status": status}
        return list(found.values())

    async def get_verified_topology_for_asset(
        self,
        asset_tag: str,
        limit: int = 5000,
        aliases: Collection[str] = (),
        documents: Collection[str] = (),
    ) -> list[dict[str, Any]]:
        """Engineer-verified P&ID elements on the drawing that contains `asset_tag`, each once.

        `aliases` are the asset's confirmed aliases: a drawing often prints the plant's own tag ("P-101")
        for an asset registered under another id ("EQ-101"). `documents` are drawings known to be about it some other way.

        `limit` is a ceiling no drawing should reach, and reaching it raises: it used to be 20, and the
        rows are ordered by type, so a larger drawing lost its isolation valves without a word.

        **Only `verification_status = 'verified'` elements are ever returned.** An unverified
        element is a vision model's candidate reading of a drawing, and the architecture is
        explicit that topology is not canonical until an engineer has confirmed it
        element-by-element. Returning an unverified element here would launder an extraction into
        an isolation claim — the single worst failure this system can have.

        The join is by element **label**, not by an `Asset`→`Document` edge: the extraction writes
        `(:Document)-[:KNOWLEDGE_EDGE {relationship_type:'CONTAINS_TOPOLOGY_ELEMENT'}]->(:Concept)`
        and the asset appears as a `Concept.label` (V-247 is an `equipment_nodes` element), so the
        drawing is located *through* the asset rather than pointed at by it. `brief_engine` used to
        query `(:Asset)-[{relationship_type:'pid_topology'}]->()`, a relationship type nothing ever
        writes and a direction that does not exist — so it silently returned `[]` for every asset,
        which is why PTW briefs carried no isolation devices. Callers must share this one query.
        """
        cypher = """
        MATCH (d:Document)-[r:KNOWLEDGE_EDGE {relationship_type: 'CONTAINS_TOPOLOGY_ELEMENT'}]->(c:Concept)
        WHERE d.document_id IN $documents AND r.verification_status = 'verified'
          AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime())
        // An element can carry several edges (a retried extraction wrote one per attempt).
        WITH d, c, head(collect(r)) AS r
        RETURN c.concept_id   AS element_id,
               c.label        AS label,
               c.element_type AS element_type,
               d.document_id  AS document_id,
               r.authority_level    AS authority_level,
               r.confidence         AS confidence,
               r.verified_by        AS verified_by,
               r.verification_status AS verification_status
        ORDER BY c.element_type, c.label
        LIMIT $limit
        """
        try:
            shown = {d["document_id"] for d in await self.drawings_showing((asset_tag, *aliases)) if d["sure"]} | set(documents)
            async with self.driver.session(database=self.database) as session:
                result = await session.run(cypher, documents=sorted(shown), limit=limit)
                rows = [dict(r) async for r in result]
            if len(rows) >= limit:
                raise RuntimeError(f"more than {limit} verified elements; the list would be incomplete")
            return rows
        except Exception as exc:
            log.warning("graph.verified_topology_failed", asset_tag=asset_tag, error=str(exc))
            # Raised, not `[]`: a brief must say the topology was not checked, never "no topology".
            raise

    async def set_topology_element_verification(
        self,
        document_id: str,
        element_id: str,
        verification_status: str,
        verified_by: str,
    ) -> int:
        """
        Flips a P&ID topology element's edge to its post-review state (Layer 3 → Layer 7 gate).

        The ingestion pipeline already writes a `CONTAINS_TOPOLOGY_ELEMENT` edge per element with
        `verification_status='unverified'`, so engineer verification *promotes an existing edge*
        rather than creating a new one — element-by-element, which is what the architecture
        requires before topology may be treated as canonical.

        `element_id` is the raw drawing-local id. Drawings ingested before node ids were scoped by
        document carry the bare id, so both forms are matched; the edge is still pinned to this
        document, so the legacy form cannot touch another drawing's edge.

        Returns the number of edges updated (0 if the element has no edge, e.g. the edge write
        failed during extraction).
        """
        cypher = """
        MATCH (d:Document {document_id: $document_id})
              -[r:KNOWLEDGE_EDGE {relationship_type: 'CONTAINS_TOPOLOGY_ELEMENT'}]->
              (c:Concept)
        WHERE c.concept_id IN [$node_id, $element_id]
        SET r.was_verified = coalesce(r.was_verified, false) OR r.verification_status = 'verified',
            r.verification_status = $verification_status,
            r.verified_by = $verified_by,
            r.verified_at = datetime()
        RETURN count(r) AS updated
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(
                cypher,
                document_id=document_id,
                node_id=self.topology_node_id(document_id, element_id),
                element_id=element_id,
                verification_status=verification_status,
                verified_by=verified_by,
            )
            record = await result.single()
            return record["updated"] if record else 0

    # -------------------------------------------------------------------------
    # Time-travel queries (Layer 4)
    # -------------------------------------------------------------------------

    async def get_asset_neighbourhood(
        self, asset_id: str, *, hide_demo: bool, site_id: str | None = None, as_of: datetime | None = None,
        max_documents: int = 12, max_people: int = 8, max_assets: int = 8, max_events: int = 6, max_children: int = 10,
    ) -> dict[str, Any]:
        """The asset and what surrounds it, two hops out, as raw nodes and edges for the graph view.

        Hop one: the asset's position (the unit above it, the instruments below it), the documents that
        document it (the best-authority, newest first) and its latest events. Hop two: the people and
        organisations those documents mention, and the other assets that same documents document, so the
        view is a network rather than a star. Every list is capped, because a hub asset would otherwise
        return hundreds of nodes.

        Every hop answers for `as_of`: a knowledge edge counts inside its validity window, an event once it
        has occurred, a neighbouring asset once Kairos registered it. Neighbouring assets are read like any
        asset list: no test assets, the showcase only when `hide_demo` is off, and only the caller's site.
        """
        # UTC, compared as datetimes: an as_of with an offset (or none) compared as a string
        # against stored `+00:00` values put the cut-off hours away from the moment asked for.
        now = (as_utc(as_of) or datetime.now(UTC)).isoformat()
        # Neighbouring assets are bound as `a`, the name the shared fragments use.
        visible = f"{REAL_ASSET_CYPHER} AND {DEMO_VISIBLE_CYPHER} AND {SITE_PIN_CYPHER}"
        known = "(a.created_at IS NULL OR datetime(a.created_at) <= datetime($now))"
        valid = "datetime(r.valid_from) <= datetime($now) AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime($now))"
        asset_cypher = "MATCH (a:Asset {asset_id: $id}) RETURN a"
        parent_cypher = f"MATCH (a:Asset)-[:PARENT_OF]->(:Asset {{asset_id: $id}}) WHERE {visible} AND {known} RETURN a AS p LIMIT 1"
        children_cypher = (
            f"MATCH (:Asset {{asset_id: $id}})-[:PARENT_OF]->(a:Asset) WHERE {visible} AND {known} "
            "RETURN a AS c ORDER BY a.asset_id LIMIT $n"
        )
        documents_cypher = f"""
        MATCH (a:Asset {{asset_id: $id}})-[r:KNOWLEDGE_EDGE]->(d:Document)
        WHERE {valid}
        WITH d, r ORDER BY r.authority_level ASC, r.valid_from DESC
        WITH d, head(collect(r)) AS r
        RETURN d, r ORDER BY r.authority_level ASC, r.valid_from DESC LIMIT $n
        """
        mentions_cypher = f"""
        MATCH (d:Document)-[r:KNOWLEDGE_EDGE]->(x)
        WHERE d.document_id IN $docs AND r.relationship_type IN ['MENTIONS_PERSON', 'MENTIONS_ORGANISATION'] AND {valid}
        RETURN d.document_id AS doc, x, labels(x)[0] AS kind, r
        """
        related_cypher = f"""
        MATCH (a:Asset)-[r:KNOWLEDGE_EDGE]->(d:Document)
        WHERE d.document_id IN $docs AND a.asset_id <> $id AND {visible} AND {valid}
        RETURN d.document_id AS doc, a AS o, r
        """
        events_cypher = """
        MATCH (:Asset {asset_id: $id})-[:OCCURRED_ON]->(e:Event)
        WHERE datetime(e.occurred_at) <= datetime($now)
        RETURN e ORDER BY datetime(e.occurred_at) DESC LIMIT $n
        """
        scope = {"hide_demo": hide_demo, "site_id": site_id, "now": now}
        async with self.driver.session(database=self.database) as session:
            record = await (await session.run(asset_cypher, id=asset_id)).single()
            if not record:
                return {}
            asset = _plain(record["a"])
            parent_rec = await (await session.run(parent_cypher, id=asset_id, **scope)).single()
            children = [_plain(r["c"]) async for r in await session.run(children_cypher, id=asset_id, n=max_children, **scope)]
            documents = [(_plain(r["d"]), _plain(r["r"])) async for r in await session.run(documents_cypher, id=asset_id, now=now, n=max_documents)]
            doc_ids = [d["document_id"] for d, _ in documents]
            mentions = [
                (r["doc"], _plain(r["x"]), r["kind"], _plain(r["r"]))
                async for r in await session.run(mentions_cypher, docs=doc_ids, now=now)
            ] if doc_ids else []
            related = [
                (r["doc"], _plain(r["o"]), _plain(r["r"]))
                async for r in await session.run(related_cypher, docs=doc_ids, id=asset_id, **scope)
            ] if doc_ids else []
            events = [_plain(r["e"]) async for r in await session.run(events_cypher, id=asset_id, n=max_events, now=now)]

        # Keep the people and organisations mentioned by the most of these documents, and the assets that
        # share the most of them: the connections that join one document to another.
        def top(rows, key, limit):
            counts: dict[str, int] = {}
            for row in rows:
                counts[key(row)] = counts.get(key(row), 0) + 1
            keep = {k for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]}
            return [row for row in rows if key(row) in keep]

        id_of = {"Person": "person_id", "Organisation": "org_id"}
        mentions = top([m for m in mentions if m[2] in id_of], lambda m: m[1].get(id_of[m[2]], ""), max_people)
        related = top(related, lambda r: r[1]["asset_id"], max_assets)
        return {
            "asset": asset, "parent": dict(parent_rec["p"]) if parent_rec else None, "children": children,
            "documents": documents, "mentions": mentions, "related": related, "events": events,
        }

    async def get_asset_knowledge_at(
        self,
        asset_id: str,
        as_of: datetime | None = None,
        authority_min: int = 5,
        include_limits: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Returns all temporal graph edges for an asset, optionally scoped to a
        historical point-in-time.

        The limits read out of documents are left out unless asked for: nobody has checked them, and as one more
        source each they would push documents out of a search and lend their authority to a safety answer.

        There is no composite index on (asset_id, valid_from, valid_to) — that
        composite cannot exist, because asset_id is a node property and the
        validity window is a relationship property. PROFILE (2026-08-22) shows the
        real plan: anchor on the Asset, Expand(All), then Filter the edges. The
        KNOWLEDGE_EDGE property indexes are not consulted for edges reached by
        expansion, so they do not serve this query. The anchor is what matters —
        it needs `asset_id_unique` present, or this plans as a NodeByLabelScan
        over every Asset. See db/neo4j/init_schema.cypher.
        """
        # Same UTC normalisation and datetime comparison as `get_asset_neighbourhood`.
        as_of_str = (as_utc(as_of) or datetime.now(UTC)).isoformat()
        cypher = """
        MATCH (a:Asset {asset_id: $asset_id})-[r:KNOWLEDGE_EDGE]->(target)
        WHERE datetime(r.valid_from) <= datetime($as_of)
          AND (r.valid_to IS NULL OR datetime(r.valid_to) > datetime($as_of))
          AND r.authority_level <= $authority_min
          AND ($include_limits OR r.value IS NULL)
        RETURN r, target
        ORDER BY r.authority_level ASC, r.valid_from DESC
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(
                cypher,
                asset_id=asset_id,
                as_of=as_of_str,
                authority_min=authority_min,
                include_limits=include_limits,
            )
            # Dedupe by edge_id property: the graph can hold multiple physical KNOWLEDGE_EDGE
            # relationships that share one logical edge_id (Cypher DISTINCT can't collapse them
            # — they're separate graph elements). Keep the first, drop repeats.
            seen: set[str] = set()
            facts: list[dict[str, Any]] = []
            async for record in result:
                edge = _plain(record["r"])
                edge_id = edge.get("edge_id")
                if edge_id in seen:
                    continue
                seen.add(edge_id)
                facts.append({"edge": edge, "target": _plain(record["target"])})
            return facts

    # -------------------------------------------------------------------------
    # Blast-radius analysis (Layer 7)
    # -------------------------------------------------------------------------

    async def get_event_timeline(
        self,
        asset_id: str,
        window_start: str,
        window_end: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """
        Returns the newest `limit` Event nodes linked to an asset (by property or relationship) with
        window_start <= occurred_at < window_end. Newest first: ascending with a limit kept the
        oldest events and cut the ones just before an incident. Callers re-sort (`merge_timeline`).
        """
        cypher = """
        MATCH (e:Event)
        WHERE (e.asset_id = $asset_id
               OR EXISTS { MATCH (a:Asset {asset_id: $asset_id})-[]->(e) })
          // As times, not text: events keep their source's own offset, and "+05:30" sorts wrongly against "+00:00".
          AND datetime(e.occurred_at) >= datetime($window_start)
          AND ($window_end IS NULL OR datetime(e.occurred_at) < datetime($window_end))
        RETURN DISTINCT
            e.event_id   AS event_id,
            e.event_type AS event_type,
            e.occurred_at AS occurred_at,
            e.description AS description,
            e.document_id AS document_id,
            e.source      AS source
        ORDER BY datetime(occurred_at) DESC
        LIMIT $limit
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, asset_id=asset_id, window_start=window_start, window_end=window_end, limit=limit)
            return [
                {
                    "event_id": r["event_id"],
                    "event_type": r["event_type"],
                    "occurred_at": r["occurred_at"],
                    "description": r["description"] or "",
                    "document_id": r["document_id"],
                    "source": r["source"] or "neo4j",
                }
                async for r in result
            ]

    async def get_blast_radius(self, document_id: str) -> dict[str, Any]:
        """
        Traverses the graph to find all facts and downstream relationships
        that derive from the specified document (provenance_pointer = document_id).
        """
        # Return both endpoints: the affected entity is the edge SOURCE (e.g. the asset
        # whose knowledge derives from this document); the target is usually the document
        # node itself. Dedupe by edge_id — re-runs can leave duplicate relationships.
        cypher = """
        MATCH (source)-[r:KNOWLEDGE_EDGE {document_id: $document_id}]->(target)
        RETURN r, source, target
        LIMIT 500
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, document_id=document_id)
            seen: set = set()
            affected = []
            async for record in result:
                edge = _plain(record["r"])
                edge_id = edge.get("edge_id")
                if edge_id and edge_id in seen:
                    continue
                if edge_id:
                    seen.add(edge_id)
                affected.append({
                    "edge": edge,
                    "source": _plain(record["source"]),
                    "target": _plain(record["target"]),
                })
            # An asset counts once, however many limits the document sets for it.
            things = {a["source"].get("asset_id") or a["edge"].get("edge_id") or i for i, a in enumerate(affected)}
            return {"document_id": document_id, "affected_count": len(things), "affected": affected}

    async def get_last_inspection_date(self, asset_id: str) -> str | None:
        """
        Most recent inspection date for an asset, from the `INSPECTION_RECORD` edge.

        The record is written by `POST /events/inspection-complete` (`routers/events.py`) as a
        `:KNOWLEDGE_EDGE {relationship_type: 'INSPECTION_RECORD'}`, never as a relationship type
        of its own (`create_knowledge_edge`), and its `valid_from` is the inspection time. An
        earlier query matched `[:INSPECTION_RECORD]`, which no edge has, so the asset-detail
        `last_inspection_date` was always null. (An `Event` node is also written, by
        `merge_event_node`, but it carries no inspection date, so the edge is the source here.)

        Superseded and disputed edges are excluded: a retracted inspection must not read as the latest one.
        An `inspection_complete` Event node is the fallback when no report edge counts. The event carries no document,
        so the newest one up to each report taken back is read as that report's own inspection, and left out.
        """
        cypher = """
        MATCH (a:Asset {asset_id: $asset_id})-[r:KNOWLEDGE_EDGE {relationship_type: 'INSPECTION_RECORD'}]->(:Document)
        WHERE NOT r.verification_status IN ['superseded', 'disputed']
        RETURN r.valid_from AS inspection_date
        ORDER BY r.valid_from DESC LIMIT 1
        """
        async with self.driver.session(database=self.database) as session:
            result = await session.run(cypher, asset_id=asset_id)
            record = await result.single()
            if not (record and record["inspection_date"]):
                # No report was attached to the event, so no edge was written; the event itself
                # still dates the inspection (the bulk loader and any feed without a document).
                result = await session.run(
                    "OPTIONAL MATCH (:Asset {asset_id: $asset_id})-[r:KNOWLEDGE_EDGE {relationship_type: 'INSPECTION_RECORD'}]->(:Document) "
                    "WITH collect(datetime(r.valid_from)) AS taken_back "
                    "MATCH (e:Event {asset_id: $asset_id, event_type: 'inspection_complete'}) "
                    "WITH taken_back, e ORDER BY datetime(e.occurred_at) DESC "
                    "WITH taken_back, collect(e.occurred_at) AS dates "
                    "WITH dates, [t IN taken_back | head([d IN dates WHERE datetime(d) <= t])] AS theirs "
                    "RETURN head([d IN dates WHERE NOT d IN [x IN theirs WHERE x IS NOT NULL]]) AS inspection_date",
                    asset_id=asset_id,
                )
                record = await result.single()
            if record and record["inspection_date"]:
                val = record["inspection_date"]
                return val.isoformat() if hasattr(val, "isoformat") else str(val)
            return None
