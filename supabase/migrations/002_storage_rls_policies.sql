-- ============================================================
-- Fix Storage Bucket RLS Policies for agent-media
-- Run this in Supabase Dashboard -> SQL Editor -> Run
-- ============================================================

-- 1. Ensure agent-media bucket exists and is configured as public
INSERT INTO storage.buckets (id, name, public)
VALUES ('agent-media', 'agent-media', true)
ON CONFLICT (id) DO UPDATE SET public = true;

-- 2. Drop any previous conflicting policies on storage.objects
DROP POLICY IF EXISTS "Allow Public Uploads" ON storage.objects;
DROP POLICY IF EXISTS "Allow Public Reads" ON storage.objects;
DROP POLICY IF EXISTS "Allow Public Updates" ON storage.objects;
DROP POLICY IF EXISTS "Allow Public Deletes" ON storage.objects;

-- 3. Allow uploads (INSERT) into agent-media bucket for both authenticated and anon users
CREATE POLICY "Allow Public Uploads"
ON storage.objects FOR INSERT
TO public
WITH CHECK (bucket_id = 'agent-media');

-- 4. Allow reads (SELECT) from agent-media bucket
CREATE POLICY "Allow Public Reads"
ON storage.objects FOR SELECT
TO public
USING (bucket_id = 'agent-media');

-- 5. Allow overwrites/updates (UPDATE) on agent-media bucket
CREATE POLICY "Allow Public Updates"
ON storage.objects FOR UPDATE
TO public
USING (bucket_id = 'agent-media');

-- 6. Allow deletes (DELETE) if files are removed
CREATE POLICY "Allow Public Deletes"
ON storage.objects FOR DELETE
TO public
USING (bucket_id = 'agent-media');
