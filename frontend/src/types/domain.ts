export interface Student {
  id: string;
  student_code: string;
  name: string;
  email: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  revision: number;
}

export interface SchoolClass {
  id: string;
  code: string;
  name: string;
  academic_year: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  revision: number;
}

export interface Subject {
  id: string;
  code: string;
  name: string;
  academic_year: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  revision: number;
}

export interface Enrollment {
  id: string;
  student_ref: string;
  class_ref: string;
  joined_at: string;
  left_at: string | null;
  revision: number;
}

export interface Assessment {
  id: string;
  title: string;
  subject_ref: string | null;
  due_at: string | null;
  closed_at: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  revision: number;
  points_exam_id: string | null;
}

export interface ExamSnapshot {
  id: string;
  title: string;
  template_id: string;
  template_json: Record<string, unknown>;
  answer_key_json: Record<string, unknown>;
  created_at: string;
  assessment_ref: string | null;
  version_number: number;
  active_questions_json: unknown[];
}

export interface ExamAssignment {
  id: string;
  assessment_ref: string;
  student_ref: string;
  assigned_at: string;
  max_points: number;
  withdrawn_at: string | null;
  withdrawal_reason: string | null;
  origin: string;
  revision: number;
}

export interface ExamAssignmentClass {
  assignment_ref: string;
  class_ref: string;
}

export interface Submission {
  id: string;
  sequence: number | null;
  exam_id: string;
  student_id: string | null;
  created_at: string;
  camera_mode: string;
  demo_sample: string | null;
  objective_score: number;
  objective_max_score: number;
  needs_review: boolean;
  report_json: Record<string, unknown>;
  student_ref: string | null;
  assignment_ref: string | null;
  identity_status: string;
  grading_status: string;
  active_grading_revision_ref: string | null;
  revision: number;
}

export interface GradingRevision {
  id: string;
  submission_ref: string;
  exam_id: string;
  revision_number: number;
  earned_points: number;
  max_points: number;
  answers_json: Record<string, unknown> | unknown[];
  feedback_json: Record<string, unknown>;
  source: 'automated' | 'teacher';
  reason: string | null;
  reviewer: string | null;
  created_at: string;
  finalized_at: string | null;
}

export interface SubmissionAnswer {
  submission_id: string;
  question_id: string;
  status: string;
  awarded_points: number;
  max_points: number;
  result_json: Record<string, unknown>;
}

export interface SubmissionImage {
  submission_id: string;
  name: string;
  sha256: string;
  storage_path: string;
  uploaded_at: string;
}

export interface StudentLinkEvent {
  id: string;
  submission_ref: string;
  previous_student_ref: string | null;
  student_ref: string | null;
  method: string;
  reason: string | null;
  created_at: string;
}

export interface DashboardDataset {
  paper_attempts?: { id: string; student_ref: string; assignment_ref: string; captured_at: string; submission_ref: string | null }[];
  students: Student[];
  classes: SchoolClass[];
  subjects: Subject[];
  enrollments: Enrollment[];
  assessments: Assessment[];
  exams: ExamSnapshot[];
  exam_assignments: ExamAssignment[];
  exam_assignment_classes: ExamAssignmentClass[];
  submissions: Submission[];
  grading_revisions: GradingRevision[];
  submission_answers: SubmissionAnswer[];
  submission_images: SubmissionImage[];
  student_link_events: StudentLinkEvent[];
}

export type ProgressExamStatus = 'graded' | 'pending' | 'open' | 'missing' | 'withdrawn';

export interface StudentProgressExamRow {
  assessment_id: string;
  assignment_id: string;
  title: string;
  subject_ref: string | null;
  subject_name: string | null;
  due_at: string | null;
  closed_at: string | null;
  status: ProgressExamStatus;
  earned_points: number | null;
  max_points: number;
  percentage: number | null;
  submission_id: string | null;
  grading_revision_id: string | null;
  graded_at: string | null;
}

export interface StudentProgressSummary {
  student_id: string;
  student_code: string;
  name: string;
  average_percentage: number | null;
  earned_points: number;
  possible_points: number;
  counts: Record<ProgressExamStatus, number>;
  exams: StudentProgressExamRow[];
}

export interface EndpointSettings {
  edgeUrl: string;
  backendUrl: string;
}
