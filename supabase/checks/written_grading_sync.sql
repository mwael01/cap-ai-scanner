-- Run with supabase db query --file supabase/checks/written_grading_sync.sql
-- Exercise real constraints and the dashboard view without leaving test data.
BEGIN;
DO $$
DECLARE
    eid text := replace(gen_random_uuid()::text, '-', '');
    sid text := replace(gen_random_uuid()::text, '-', '');
    rid text := replace(gen_random_uuid()::text, '-', '');
    rubric jsonb := '{"model_answer":"Water leaves the cell.",
        "criteria":[{"description":"Direction of water movement","weight":2}]}';
    questions jsonb;
BEGIN
    questions := jsonb_build_array(jsonb_build_object(
        'id','q1','kind','essay','written_rubric',rubric,'rubric_revision',1));
    INSERT INTO public.exams(id,title,template_id,template_json,answer_key_json,
                             created_at,active_questions_json)
    VALUES (eid,'Rollback check','test','{"crops":[{"id":"q1","kind":"essay"}]}',
            '{}',now(),questions);
    BEGIN
        UPDATE public.exams SET active_questions_json = '[]' WHERE id = eid;
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'Stale update accepted';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'Incomplete or stale written rubric%' THEN RAISE; END IF;
    END;
    INSERT INTO public.submissions(id,exam_id,created_at,camera_mode,objective_score,
                                   objective_max_score,report_json)
    VALUES (sid,eid,now(),'mock',0,1,'{}');
    INSERT INTO public.grading_revisions(id,submission_ref,exam_id,revision_number,
        earned_points,max_points,answers_json,source,created_at,finalized_at)
    VALUES (rid,sid,eid,1,1,2,jsonb_build_array(jsonb_build_object(
        'kind','essay','question_id','q1','reference',rubric,
        'criterion_scores','[{"coverage":0.5}]'::jsonb,'awarded_points',1,
        'max_points',2)), 'automated',now(),now());
    UPDATE public.submissions SET active_grading_revision_ref = rid,
        grading_status = 'final' WHERE id = sid;
    UPDATE public.exams SET active_questions_json =
        jsonb_set(jsonb_set(questions,'{0,rubric_revision}','2'),
                  '{0,written_rubric}','null') WHERE id = eid;
    IF NOT EXISTS (SELECT FROM public.current_written_results v
                   WHERE v.submission_id = sid AND v.revision_id = rid
                   AND v.rubric->'criteria'->0->>'weight' = '2'
                   AND v.criterion_scores->0->>'coverage' = '0.5'
                   AND v.awarded_points = '1'::jsonb) THEN
        RAISE EXCEPTION 'Grade snapshot missing after rubric change';
    END IF;
END;
$$;
ROLLBACK;
