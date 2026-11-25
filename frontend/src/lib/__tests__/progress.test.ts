import { describe, expect, it } from 'vitest';
import {
  computeClassAnalytics,
  computeStudentProgress,
  parseRosterCsvPreview,
  resolveSubmissionScore,
} from '@/lib/progress';
import { EMPTY_DATASET } from '@/lib/supabase';
import type { DashboardDataset, Student } from '@/types/domain';

function makeStudent(overrides: Partial<Student> = {}): Student {
  return {
    id: 'stu1',
    student_code: '0011',
    name: 'Amina Khalid',
    email: 'amina@school.edu',
    archived: false,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
    revision: 1,
    ...overrides,
  };
}

describe('Student & Class Progress Parity Engine', () => {
  it('computes points-weighted average using latest final revision and counts past-due missing as 0 while excluding pending', () => {
    const stu = makeStudent();
    const dataset: DashboardDataset = {
      ...EMPTY_DATASET,
      students: [stu],
      subjects: [
        {
          id: 'sub1',
          code: 'BIO',
          name: 'Biology',
          academic_year: '2026-2027',
          archived: false,
          created_at: '2026-11-01T00:00:00Z',
          updated_at: '2026-11-01T00:00:00Z',
          revision: 1,
        },
      ],
      assessments: [
        {
          id: 'a1',
          title: 'Midterm',
          subject_ref: 'sub1',
          due_at: '2026-11-05T00:00:00Z',
          closed_at: null,
          archived: false,
          created_at: '2026-11-01T00:00:00Z',
          updated_at: '2026-11-01T00:00:00Z',
          revision: 1,
          points_exam_id: 'e1',
        },
        {
          id: 'a2',
          title: 'Missed Quiz',
          subject_ref: 'sub1',
          due_at: '2026-11-05T00:00:00Z',
          closed_at: null,
          archived: false,
          created_at: '2026-11-01T00:00:00Z',
          updated_at: '2026-11-01T00:00:00Z',
          revision: 1,
          points_exam_id: 'e2',
        },
        {
          id: 'a3',
          title: 'Pending Essay',
          subject_ref: 'sub1',
          due_at: '2026-11-05T00:00:00Z',
          closed_at: null,
          archived: false,
          created_at: '2026-11-01T00:00:00Z',
          updated_at: '2026-11-01T00:00:00Z',
          revision: 1,
          points_exam_id: 'e3',
        },
      ],
      exams: [
        {
          id: 'e1',
          title: 'Midterm v1',
          template_id: 't1',
          template_json: {},
          answer_key_json: {},
          created_at: '2026-11-01T00:00:00Z',
          assessment_ref: 'a1',
          version_number: 1,
          active_questions_json: [],
        },
        {
          id: 'e3',
          title: 'Essay v1',
          template_id: 't1',
          template_json: {},
          answer_key_json: {},
          created_at: '2026-11-01T00:00:00Z',
          assessment_ref: 'a3',
          version_number: 1,
          active_questions_json: [],
        },
      ],
      exam_assignments: [
        {
          id: 'as1',
          assessment_ref: 'a1',
          student_ref: 'stu1',
          assigned_at: '2026-11-01T00:00:00Z',
          max_points: 25,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        },
        {
          id: 'as2',
          assessment_ref: 'a2',
          student_ref: 'stu1',
          assigned_at: '2026-11-01T00:00:00Z',
          max_points: 10,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        },
        {
          id: 'as3',
          assessment_ref: 'a3',
          student_ref: 'stu1',
          assigned_at: '2026-11-01T00:00:00Z',
          max_points: 10,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        },
      ],
      submissions: [
        {
          id: 'sub_old',
          sequence: 1,
          exam_id: 'e1',
          student_id: '0011',
          created_at: '2026-11-02T00:00:00Z',
          camera_mode: 'mock',
          demo_sample: null,
          objective_score: 10,
          objective_max_score: 20,
          needs_review: false,
          report_json: {},
          student_ref: 'stu1',
          assignment_ref: 'as1',
          identity_status: 'qr',
          grading_status: 'final',
          active_grading_revision_ref: null,
          revision: 1,
        },
        {
          id: 'sub_new',
          sequence: 2,
          exam_id: 'e1',
          student_id: '0011',
          created_at: '2026-11-03T00:00:00Z',
          camera_mode: 'mock',
          demo_sample: null,
          objective_score: 16,
          objective_max_score: 20,
          needs_review: false,
          report_json: {},
          student_ref: 'stu1',
          assignment_ref: 'as1',
          identity_status: 'qr',
          grading_status: 'final',
          active_grading_revision_ref: 'rev_teacher',
          revision: 2,
        },
        {
          id: 'sub_pending',
          sequence: 3,
          exam_id: 'e3',
          student_id: '0011',
          created_at: '2026-11-03T00:00:00Z',
          camera_mode: 'mock',
          demo_sample: null,
          objective_score: 0,
          objective_max_score: 10,
          needs_review: true,
          report_json: {},
          student_ref: 'stu1',
          assignment_ref: 'as3',
          identity_status: 'qr',
          grading_status: 'needs_review',
          active_grading_revision_ref: null,
          revision: 1,
        },
      ],
      grading_revisions: [
        {
          id: 'rev_teacher',
          submission_ref: 'sub_new',
          exam_id: 'e1',
          revision_number: 2,
          earned_points: 18,
          max_points: 20,
          answers_json: [],
          feedback_json: {},
          source: 'teacher',
          reason: 'Re-checked scan',
          reviewer: 'Teacher',
          created_at: '2026-11-04T00:00:00Z',
          finalized_at: '2026-11-04T00:00:00Z',
        },
      ],
    };

    const progress = computeStudentProgress(stu, dataset, {
      nowMs: Date.parse('2026-11-10T00:00:00Z'),
    });

    // Graded: 18/20, Missing: 0/10, Pending: excluded -> 18 / 30 = 60.0%
    expect(progress.counts.graded).toBe(1);
    expect(progress.counts.missing).toBe(1);
    expect(progress.counts.pending).toBe(1);
    expect(progress.earned_points).toBe(18);
    expect(progress.possible_points).toBe(30);
    expect(progress.average_percentage).toBeCloseTo(60, 5);
  });

  it('preserves leading-zero IDs and existing emails on CSV preview', () => {
    const existing = [makeStudent()];
    const csv = [
      'student_id,name,email',
      '0011,Amina K.,',
      '0042,Omar Tariq,omar@school.edu',
      '0042,Duplicate Omar,',
    ].join('\n');

    const preview = parseRosterCsvPreview(csv, existing);
    expect(preview).toHaveLength(3);
    expect(preview[0]).toMatchObject({
      student_code: '0011',
      name: 'Amina K.',
      email: 'amina@school.edu',
      action: 'update',
    });
    expect(preview[1]).toMatchObject({
      student_code: '0042',
      name: 'Omar Tariq',
      email: 'omar@school.edu',
      action: 'create',
    });
    expect(preview[2].action).toBe('error');
  });

  it('computes class analytics and question difficulty accurately', () => {
    const s1 = makeStudent({ id: 'stu1', student_code: '0011', name: 'Amina' });
    const s2 = makeStudent({ id: 'stu2', student_code: '0012', name: 'Bilal' });
    const dataset: DashboardDataset = {
      ...EMPTY_DATASET,
      students: [s1, s2],
      assessments: [
        {
          id: 'a1',
          title: 'Quiz 1',
          subject_ref: null,
          due_at: '2026-11-01T00:00:00Z',
          closed_at: null,
          archived: false,
          created_at: '2026-11-01T00:00:00Z',
          updated_at: '2026-11-01T00:00:00Z',
          revision: 1,
          points_exam_id: 'e1',
        },
      ],
      exams: [
        {
          id: 'e1',
          title: 'Quiz 1',
          template_id: 't1',
          template_json: {},
          answer_key_json: {},
          created_at: '2026-11-01T00:00:00Z',
          assessment_ref: 'a1',
          version_number: 1,
          active_questions_json: [],
        },
      ],
      exam_assignments: [
        {
          id: 'as1',
          assessment_ref: 'a1',
          student_ref: 'stu1',
          assigned_at: '2026-11-01T00:00:00Z',
          max_points: 10,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        },
        {
          id: 'as2',
          assessment_ref: 'a1',
          student_ref: 'stu2',
          assigned_at: '2026-11-01T00:00:00Z',
          max_points: 10,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        },
      ],
      submissions: [
        {
          id: 'sub1',
          sequence: 1,
          exam_id: 'e1',
          student_id: '0011',
          created_at: '2026-11-02T00:00:00Z',
          camera_mode: 'mock',
          demo_sample: null,
          objective_score: 10,
          objective_max_score: 10,
          needs_review: false,
          report_json: {},
          student_ref: 'stu1',
          assignment_ref: 'as1',
          identity_status: 'qr',
          grading_status: 'final',
          active_grading_revision_ref: null,
          revision: 1,
        },
        {
          id: 'sub2',
          sequence: 2,
          exam_id: 'e1',
          student_id: '0012',
          created_at: '2026-11-02T00:00:00Z',
          camera_mode: 'mock',
          demo_sample: null,
          objective_score: 5,
          objective_max_score: 10,
          needs_review: false,
          report_json: {},
          student_ref: 'stu2',
          assignment_ref: 'as2',
          identity_status: 'qr',
          grading_status: 'final',
          active_grading_revision_ref: null,
          revision: 1,
        },
      ],
      submission_answers: [
        {
          submission_id: 'sub1',
          question_id: 'Q1',
          status: 'correct',
          awarded_points: 1,
          max_points: 1,
          result_json: {},
        },
        {
          submission_id: 'sub2',
          question_id: 'Q1',
          status: 'incorrect',
          awarded_points: 0,
          max_points: 1,
          result_json: { selected_option: 'C' },
        },
      ],
    };

    for (const sub of dataset.submissions) {
      const id = `grade-${sub.id}`;
      sub.active_grading_revision_ref = id;
      dataset.grading_revisions.push({ id, submission_ref: sub.id, exam_id: sub.exam_id,
        revision_number: 1, earned_points: sub.objective_score, max_points: sub.objective_max_score,
        answers_json: [], feedback_json: {}, source: 'automated', reason: null, reviewer: null,
        created_at: sub.created_at, finalized_at: sub.created_at });
    }
    const analytics = computeClassAnalytics('a1', dataset, Date.parse('2026-11-10T00:00:00Z'));
    expect(analytics.countedCount).toBe(2);
    expect(analytics.meanPct).toBeCloseTo(75, 5);
    expect(analytics.passRatePct).toBeCloseTo(50, 5);
    expect(analytics.questionDifficulty[0]).toMatchObject({
      questionId: 'Q1',
      difficultyPct: 50,
      topDistractor: 'C',
    });
  });
  it('keeps an incomplete packet pending after closure without inventing a grade', () => {
    const student = makeStudent();
    const dataset: DashboardDataset = { ...EMPTY_DATASET, students: [student],
      assessments: [{ id: 'a', title: 'Packet', subject_ref: null, due_at: null,
        closed_at: '2026-11-10T00:00:00Z', archived: false,
        created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
        revision: 1, points_exam_id: null }],
      exam_assignments: [{ id: 'assignment', assessment_ref: 'a', student_ref: student.id,
        assigned_at: '2026-11-01T00:00:00Z', max_points: 8, withdrawn_at: null,
        withdrawal_reason: null, origin: 'teacher', revision: 1 }],
      paper_attempts: [{ id: 'packet', student_ref: student.id, assignment_ref: 'assignment',
        captured_at: '2026-11-09T00:00:00Z', submission_ref: null }],
    };
    const progress = computeStudentProgress(student, dataset, { nowMs: Date.parse('2026-11-15T00:00:00Z') });
    expect(progress.exams[0].status).toBe('pending');
    expect(progress.possible_points).toBe(0);
  });

  it('does not finalize a submission before its approved revision pointer arrives', () => {
    const submission = { id: 's', active_grading_revision_ref: null, grading_status: 'final',
      objective_score: 8, objective_max_score: 10, created_at: '2026-11-10T00:00:00Z' } as DashboardDataset['submissions'][number];
    expect(resolveSubmissionScore(submission, new Map(), new Map()).isFinal).toBe(false);
  });

});
