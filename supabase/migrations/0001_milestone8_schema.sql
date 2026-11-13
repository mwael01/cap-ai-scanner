-- Milestone 8: Matching Supabase PostgreSQL schema and public exam-scans bucket.
-- Mirrors SQLite schema v2 (edge/edge_node/student_schema.py & local_store.py)
-- with stable 32-char hex UUIDs, RLS disabled, and public anon access.

CREATE TABLE IF NOT EXISTS students (
    id TEXT PRIMARY KEY,
    student_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    email TEXT,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_students_name ON students (lower(name));

CREATE TABLE IF NOT EXISTS classes (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    academic_year TEXT,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS subjects (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    academic_year TEXT,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS enrollments (
    id TEXT PRIMARY KEY,
    student_ref TEXT NOT NULL REFERENCES students(id),
    class_ref TEXT NOT NULL REFERENCES classes(id),
    joined_at TIMESTAMPTZ NOT NULL,
    left_at TIMESTAMPTZ,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_enrollments_active
    ON enrollments (student_ref, class_ref)
    WHERE left_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_enrollments_class
    ON enrollments (class_ref, left_at);

CREATE TABLE IF NOT EXISTS assessments (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    subject_ref TEXT REFERENCES subjects(id),
    due_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    points_exam_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_assessments_subject ON assessments (subject_ref);
CREATE INDEX IF NOT EXISTS idx_assessments_due ON assessments (due_at, closed_at);

CREATE TABLE IF NOT EXISTS exams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    template_id TEXT NOT NULL,
    template_json JSONB NOT NULL,
    answer_key_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    assessment_ref TEXT REFERENCES assessments(id),
    version_number INTEGER NOT NULL DEFAULT 1,
    active_questions_json JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_exam_versions
    ON exams (assessment_ref, version_number);

ALTER TABLE assessments
    DROP CONSTRAINT IF EXISTS fk_assessments_points_exam;
ALTER TABLE assessments
    ADD CONSTRAINT fk_assessments_points_exam
    FOREIGN KEY (points_exam_id) REFERENCES exams(id);

CREATE TABLE IF NOT EXISTS exam_assignments (
    id TEXT PRIMARY KEY,
    assessment_ref TEXT NOT NULL REFERENCES assessments(id),
    student_ref TEXT NOT NULL REFERENCES students(id),
    assigned_at TIMESTAMPTZ NOT NULL,
    max_points DOUBLE PRECISION NOT NULL CHECK (max_points > 0),
    withdrawn_at TIMESTAMPTZ,
    withdrawal_reason TEXT,
    origin TEXT NOT NULL DEFAULT 'teacher',
    revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE (student_ref, assessment_ref)
);
CREATE INDEX IF NOT EXISTS idx_assignments_assessment
    ON exam_assignments (assessment_ref);

CREATE TABLE IF NOT EXISTS exam_assignment_classes (
    assignment_ref TEXT NOT NULL REFERENCES exam_assignments(id),
    class_ref TEXT NOT NULL REFERENCES classes(id),
    PRIMARY KEY (assignment_ref, class_ref)
);
CREATE INDEX IF NOT EXISTS idx_assignment_classes_class
    ON exam_assignment_classes (class_ref);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    sequence BIGINT,
    exam_id TEXT NOT NULL REFERENCES exams(id),
    student_id TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    camera_mode TEXT NOT NULL,
    demo_sample TEXT,
    objective_score DOUBLE PRECISION NOT NULL,
    objective_max_score DOUBLE PRECISION NOT NULL,
    needs_review BOOLEAN NOT NULL DEFAULT FALSE,
    report_json JSONB NOT NULL,
    student_ref TEXT REFERENCES students(id),
    assignment_ref TEXT REFERENCES exam_assignments(id),
    identity_status TEXT NOT NULL DEFAULT 'unassigned',
    grading_status TEXT NOT NULL DEFAULT 'needs_review',
    active_grading_revision_ref TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_submissions_exam ON submissions (exam_id, created_at);
CREATE INDEX IF NOT EXISTS idx_submissions_student ON submissions (student_ref, exam_id, created_at);
CREATE INDEX IF NOT EXISTS idx_submissions_assignment ON submissions (assignment_ref);
CREATE INDEX IF NOT EXISTS idx_submissions_review ON submissions (identity_status, grading_status);

CREATE TABLE IF NOT EXISTS grading_revisions (
    id TEXT PRIMARY KEY,
    submission_ref TEXT NOT NULL REFERENCES submissions(id),
    exam_id TEXT NOT NULL REFERENCES exams(id),
    revision_number INTEGER NOT NULL,
    earned_points DOUBLE PRECISION NOT NULL,
    max_points DOUBLE PRECISION NOT NULL CHECK (max_points > 0),
    answers_json JSONB NOT NULL,
    feedback_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    source TEXT NOT NULL CHECK (source IN ('automated', 'teacher')),
    reason TEXT,
    reviewer TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    finalized_at TIMESTAMPTZ,
    UNIQUE (submission_ref, revision_number)
);
CREATE INDEX IF NOT EXISTS idx_grading_revisions_exam ON grading_revisions (exam_id);

ALTER TABLE submissions
    DROP CONSTRAINT IF EXISTS fk_submissions_active_grade;
ALTER TABLE submissions
    ADD CONSTRAINT fk_submissions_active_grade
    FOREIGN KEY (active_grading_revision_ref) REFERENCES grading_revisions(id);

CREATE TABLE IF NOT EXISTS submission_answers (
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    question_id TEXT NOT NULL,
    status TEXT NOT NULL,
    awarded_points DOUBLE PRECISION NOT NULL,
    max_points DOUBLE PRECISION NOT NULL,
    result_json JSONB NOT NULL,
    PRIMARY KEY (submission_id, question_id)
);

CREATE TABLE IF NOT EXISTS submission_images (
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (submission_id, name)
);

CREATE TABLE IF NOT EXISTS student_link_events (
    id TEXT PRIMARY KEY,
    submission_ref TEXT NOT NULL REFERENCES submissions(id),
    previous_student_ref TEXT REFERENCES students(id),
    student_ref TEXT REFERENCES students(id),
    method TEXT NOT NULL,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_link_events_submission ON student_link_events (submission_ref);
CREATE INDEX IF NOT EXISTS idx_link_events_student ON student_link_events (student_ref);

-- Disable RLS & grant public anon access per zero-friction capstone design.
ALTER TABLE students DISABLE ROW LEVEL SECURITY;
ALTER TABLE classes DISABLE ROW LEVEL SECURITY;
ALTER TABLE subjects DISABLE ROW LEVEL SECURITY;
ALTER TABLE enrollments DISABLE ROW LEVEL SECURITY;
ALTER TABLE assessments DISABLE ROW LEVEL SECURITY;
ALTER TABLE exams DISABLE ROW LEVEL SECURITY;
ALTER TABLE exam_assignments DISABLE ROW LEVEL SECURITY;
ALTER TABLE exam_assignment_classes DISABLE ROW LEVEL SECURITY;
ALTER TABLE submissions DISABLE ROW LEVEL SECURITY;
ALTER TABLE grading_revisions DISABLE ROW LEVEL SECURITY;
ALTER TABLE submission_answers DISABLE ROW LEVEL SECURITY;
ALTER TABLE submission_images DISABLE ROW LEVEL SECURITY;
ALTER TABLE student_link_events DISABLE ROW LEVEL SECURITY;

GRANT ALL ON ALL TABLES IN SCHEMA public TO anon, authenticated;

-- Public Storage bucket for exam sheet images (/raw/, /warped/, /crops/, /annotated/).
INSERT INTO storage.buckets (id, name, public)
VALUES ('exam-scans', 'exam-scans', TRUE)
ON CONFLICT (id) DO UPDATE SET public = TRUE;

DROP POLICY IF EXISTS "Public exam-scans read" ON storage.objects;
CREATE POLICY "Public exam-scans read"
    ON storage.objects FOR SELECT
    TO anon, authenticated
    USING (bucket_id = 'exam-scans');

DROP POLICY IF EXISTS "Public exam-scans write" ON storage.objects;
CREATE POLICY "Public exam-scans write"
    ON storage.objects FOR INSERT
    TO anon, authenticated
    WITH CHECK (bucket_id = 'exam-scans');

DROP POLICY IF EXISTS "Public exam-scans update" ON storage.objects;
CREATE POLICY "Public exam-scans update"
    ON storage.objects FOR UPDATE
    TO anon, authenticated
    USING (bucket_id = 'exam-scans')
    WITH CHECK (bucket_id = 'exam-scans');
