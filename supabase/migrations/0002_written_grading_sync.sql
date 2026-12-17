-- Keep the existing JSON contract so older offline scanners can still pull.
-- Validate versioned snapshots only. An all-null rubric set disables grading.
CREATE OR REPLACE FUNCTION public.guard_written_snapshot()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    q jsonb;
    rubric jsonb;
    criterion jsonb;
    expected text[];
    tagged text[];
    previous bigint := 0;
    current_version bigint;
    enabled boolean;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.active_questions_json = OLD.active_questions_json
           AND NEW.template_json = OLD.template_json THEN RETURN NEW; END IF;
        SELECT coalesce(max((v->>'rubric_revision')::bigint),0) INTO previous
        FROM jsonb_array_elements(OLD.active_questions_json) AS v;
    END IF;
    IF jsonb_typeof(NEW.active_questions_json) <> 'array' THEN
        RAISE EXCEPTION 'Expected an array of questions';
    END IF;
    SELECT array_agg(v->>'id' ORDER BY v->>'id') INTO expected
    FROM jsonb_array_elements(NEW.template_json->'crops') AS v
    WHERE v->>'kind' IN ('short_answer','essay');
    FOR q IN SELECT value FROM jsonb_array_elements(NEW.active_questions_json)
             WHERE value ?| ARRAY['rubric_revision','written_rubric'] LOOP
        IF NOT (q ?& ARRAY['id','written_rubric','rubric_revision'])
           OR coalesce(q->>'kind','') NOT IN ('essay','short_answer')
           OR jsonb_typeof(q->'rubric_revision') <> 'number'
           OR (q->>'rubric_revision') !~ '^[1-9][0-9]*$' THEN
            RAISE EXCEPTION 'Invalid written question snapshot';
        END IF;
        rubric := q->'written_rubric';
        IF current_version IS NULL THEN
            current_version := (q->>'rubric_revision')::bigint;
            enabled := rubric <> 'null'::jsonb;
        END IF;
        IF current_version <> (q->>'rubric_revision')::bigint
           OR enabled <> (rubric <> 'null'::jsonb) THEN
            RAISE EXCEPTION 'Mixed rubric versions or partial disable';
        END IF;
        IF NOT enabled THEN CONTINUE; END IF;
        IF jsonb_typeof(rubric->'model_answer') IS DISTINCT FROM 'string'
           OR btrim(rubric->>'model_answer') = ''
           OR (rubric ? 'criteria' AND jsonb_typeof(rubric->'criteria') <> 'array')
           OR jsonb_array_length(rubric->'criteria') > 10 THEN
            RAISE EXCEPTION 'Invalid model answer or criteria for %', q->>'id';
        END IF;
        FOR criterion IN SELECT value FROM jsonb_array_elements(rubric->'criteria') LOOP
            IF jsonb_typeof(criterion->'description') IS DISTINCT FROM 'string'
               OR btrim(criterion->>'description') = ''
               OR jsonb_typeof(criterion->'weight') IS DISTINCT FROM 'number'
               OR (criterion->>'weight')::numeric <= 0
               OR (criterion->>'weight')::numeric > 100 THEN
                RAISE EXCEPTION 'Invalid criterion for %', q->>'id';
            END IF;
        END LOOP;
    END LOOP;
    IF previous = 0 AND current_version IS NULL THEN RETURN NEW; END IF;
    SELECT array_agg(v->>'id' ORDER BY v->>'id') INTO tagged
    FROM jsonb_array_elements(NEW.active_questions_json) AS v WHERE v ? 'rubric_revision';
    IF tagged IS DISTINCT FROM expected OR current_version IS NULL
       OR current_version <= previous THEN
        RAISE EXCEPTION 'Incomplete or stale written rubric for exam %', NEW.id;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS guard_written_snapshot ON public.exams;
CREATE TRIGGER guard_written_snapshot BEFORE INSERT OR UPDATE OF active_questions_json, template_json
ON public.exams FOR EACH ROW EXECUTE FUNCTION public.guard_written_snapshot();

-- A revision must belong to this submission and exam, even during retries.
CREATE UNIQUE INDEX IF NOT EXISTS grading_revision_owner
    ON public.grading_revisions (id, submission_ref, exam_id);
ALTER TABLE public.submissions DROP CONSTRAINT IF EXISTS active_grade_owner;
ALTER TABLE public.submissions ADD CONSTRAINT active_grade_owner
    FOREIGN KEY (active_grading_revision_ref, id, exam_id)
    REFERENCES public.grading_revisions (id, submission_ref, exam_id);

-- Read the grading-time snapshot, never a later edit to the teacher's key.
CREATE OR REPLACE VIEW public.current_written_results WITH (security_invoker = true) AS
SELECT s.id AS submission_id, s.exam_id, g.id AS revision_id,
       a->>'question_id' AS question_id, a->'reference' AS rubric,
       a->'criterion_scores' AS criterion_scores, a->>'ocr_text' AS ocr_text,
       a->'awarded_points' AS awarded_points, a->'max_points' AS max_points
FROM public.submissions s
JOIN public.grading_revisions g ON g.id = s.active_grading_revision_ref
    AND g.submission_ref = s.id AND g.exam_id = s.exam_id
CROSS JOIN LATERAL jsonb_array_elements(g.answers_json) a
WHERE a->>'kind' IN ('essay','short_answer') AND g.finalized_at IS NOT NULL;
GRANT SELECT ON public.current_written_results TO anon, authenticated;
