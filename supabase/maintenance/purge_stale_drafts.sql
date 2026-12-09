-- MANUAL maintenance. Not a migration; never run automatically.
-- Deletes working drafts (not saved resume versions) that were already finalized, or were abandoned
-- and untouched for more than 90 days. Review the SELECT first, run on staging before production.
-- select count(*) from public.resume_drafts
--  where (status = 'finalized' and updated_at < now() - interval '30 days')
--     or (status = 'active'    and updated_at < now() - interval '90 days');
delete from public.resume_drafts
 where (status = 'finalized' and updated_at < now() - interval '30 days')
    or (status = 'active'    and updated_at < now() - interval '90 days');
