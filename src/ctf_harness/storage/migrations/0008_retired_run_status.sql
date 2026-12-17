-- The state "it ended, nobody knows" is retired: a run that ended is either
-- solved or it is not.  Records written before the change are stopped, never
-- promoted - only the acceptance rule can make a run a success, and that rule
-- needs the bytes the target returned, which a record may no longer have.
--
-- The wording of the reason matches LEGACY_UNVERIFIED_REASON in
-- ctf_harness.models.run, so the re-judgement script finds the same records
-- whether the migration or the script got there first.
UPDATE runs
   SET status = 'STOPPED',
       stop_code = CASE WHEN stop_code IS NULL OR stop_code = '' THEN 'candidate_rejected'
                        ELSE stop_code END,
       verification_status = CASE WHEN verification_status = 'VERIFIED' THEN 'VERIFIED'
                                 ELSE 'REJECTED' END,
       reason = CASE WHEN reason IS NULL OR reason = ''
                     THEN 'legacy run without an accepted validation'
                     ELSE reason END,
       ended_at = COALESCE(ended_at, updated_at)
 WHERE status = 'COMPLETED_UNVERIFIED';
