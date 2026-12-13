-- 019: no signed-in user reaches Supabase directly (red team round 4, batch 3).
-- APPLIED to the live project 2026-12-12 (owner-approved, db/maintenance/CHANGELOG.md).
--
-- Every Kairos login holds a Supabase access token, the public demo login included, and the token
-- names the project. These policies let that token alone read the whole vault bucket and upload to it
-- without limit, skipping roles, site scope, the showcase fence, PII redaction and the demo upload cap.
-- The two table policies were `ALL` live (`SELECT` in schema.sql): with the anon key, a recipient could
-- write both signatures on their own permit brief, and a submitter could release their own quarantine item.
--
-- The API, workers and scripts use the service-role key, which bypasses RLS; downloads are signed URLs
-- it issues. Nothing else talks to Supabase data. Idempotent, and it touches no rows or files.

DROP POLICY IF EXISTS authenticated_read ON storage.objects;
DROP POLICY IF EXISTS authenticated_insert ON storage.objects;
DROP POLICY IF EXISTS briefs_recipient_isolation ON public.briefs;
DROP POLICY IF EXISTS quarantine_submitter_isolation ON public.quarantine_items;
