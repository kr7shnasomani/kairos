-- 020: one copy of a file per plant, not one across both (red team round 4, batch 4).
-- NOT APPLIED to the live tables. Owner's call: docs/status.md, Open work.
-- Plain PostgreSQL: DSQL takes one schema change at a time and no BEGIN/COMMIT around them, so adapt it first.
--
-- The showcase plant shares this table. With one unique hash across both, a manual a demo visitor
-- uploads first can never be filed by the real plant. Until this runs, that upload is refused with a
-- 409 that says so; the code works either way. Idempotent, and it touches no rows.

BEGIN;
ALTER TABLE public.documents DROP CONSTRAINT IF EXISTS documents_sha256_hash_key;
CREATE UNIQUE INDEX IF NOT EXISTS documents_sha256_per_plant ON public.documents
    (sha256_hash, (COALESCE(access_tags ->> 'site_id', '') IN ('SITE_DEMO', 'SITE_DEMO_B')));
COMMIT;
