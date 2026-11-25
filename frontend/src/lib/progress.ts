import type {
  Assessment,
  DashboardDataset,
  ExamAssignment,
  GradingRevision,
  ProgressExamStatus,
  Student,
  StudentProgressExamRow,
  StudentProgressSummary,
  Submission,
} from '@/types/domain';

function parseIsoMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : ms;
}

function isPastDueOrClosed(assessment: Assessment | undefined, nowMs: number): boolean {
  if (!assessment) return false;
  if (assessment.closed_at) {
    const closedMs = parseIsoMs(assessment.closed_at);
    if (closedMs !== null && closedMs <= nowMs) return true;
  }
  if (assessment.due_at) {
    const dueMs = parseIsoMs(assessment.due_at);
    if (dueMs !== null && dueMs <= nowMs) return true;
  }
  return false;
}

export function resolveSubmissionScore(
  sub: Submission,
  revisionById: Map<string, GradingRevision>,
  _revisionsBySub: Map<string, GradingRevision[]>,
): {
  earnedPoints: number;
  maxPoints: number;
  isFinal: boolean;
  revisionId: string | null;
  gradedAt: string;
} {
  let activeRev: GradingRevision | undefined;
  if (sub.active_grading_revision_ref) {
    activeRev = revisionById.get(sub.active_grading_revision_ref);
  }
  if (activeRev && activeRev.submission_ref === sub.id) {
    const isFinal = Boolean(activeRev.finalized_at);
    return {
      earnedPoints: Number(activeRev.earned_points),
      maxPoints: Number(activeRev.max_points),
      isFinal,
      revisionId: activeRev.id,
      gradedAt: activeRev.finalized_at ?? activeRev.created_at ?? sub.created_at,
    };
  }
  const isFinal = false; // No approved revision pointer: keep this submitted work pending.
  return {
    earnedPoints: Number(sub.objective_score),
    maxPoints: Number(sub.objective_max_score) || 1,
    isFinal,
    revisionId: null,
    gradedAt: sub.created_at,
  };
}

export interface ProgressFilter {
  subjectRef?: string | null;
  fromIso?: string | null;
  toIso?: string | null;
  nowMs?: number;
}

export function computeStudentProgress(
  student: Student,
  dataset: DashboardDataset,
  filter: ProgressFilter = {},
): StudentProgressSummary {
  const nowMs = filter.nowMs ?? Date.now();
  const assessmentMap = new Map(dataset.assessments.map((a) => [a.id, a]));
  const subjectMap = new Map(dataset.subjects.map((s) => [s.id, s]));
  const examMap = new Map(dataset.exams.map((e) => [e.id, e]));
  const revisionById = new Map(dataset.grading_revisions.map((r) => [r.id, r]));
  const revisionsBySub = new Map<string, GradingRevision[]>();
  for (const rev of dataset.grading_revisions) {
    const arr = revisionsBySub.get(rev.submission_ref) ?? [];
    arr.push(rev);
    revisionsBySub.set(rev.submission_ref, arr);
  }

  // Deduplicate assignments per logical assessment_ref for this student
  const assignmentByAssessment = new Map<string, ExamAssignment>();
  for (const a of dataset.exam_assignments) {
    if (a.student_ref !== student.id) continue;
    const prev = assignmentByAssessment.get(a.assessment_ref);
    if (!prev || a.assigned_at > prev.assigned_at) {
      assignmentByAssessment.set(a.assessment_ref, a);
    }
  }

  // Group submissions for this student by assessment_ref (via exam.assessment_ref or assignment.assessment_ref)
  const subsByAssessment = new Map<string, Submission[]>();
  for (const sub of dataset.submissions) {
    if (sub.student_ref !== student.id) continue;
    const exam = examMap.get(sub.exam_id);
    let assessmentRef = exam?.assessment_ref ?? null;
    if (!assessmentRef && sub.assignment_ref) {
      const linkedAssign = dataset.exam_assignments.find((x) => x.id === sub.assignment_ref);
      assessmentRef = linkedAssign?.assessment_ref ?? null;
    }
    if (!assessmentRef) continue;
    const list = subsByAssessment.get(assessmentRef) ?? [];
    list.push(sub);
    subsByAssessment.set(assessmentRef, list);
  }

  const fromMs = parseIsoMs(filter.fromIso);
  const toMs = parseIsoMs(filter.toIso);

  const counts: Record<ProgressExamStatus, number> = {
    graded: 0,
    pending: 0,
    open: 0,
    missing: 0,
    withdrawn: 0,
  };
  let earnedPoints = 0;
  let possiblePoints = 0;
  const rows: StudentProgressExamRow[] = [];

  for (const [assessmentId, assignment] of assignmentByAssessment.entries()) {
    const assessment = assessmentMap.get(assessmentId);
    if (!assessment) continue;
    if (filter.subjectRef && assessment.subject_ref !== filter.subjectRef) continue;
    const refDateMs = parseIsoMs(assessment.due_at ?? assessment.created_at);
    if (fromMs !== null && refDateMs !== null && refDateMs < fromMs) continue;
    if (toMs !== null && refDateMs !== null && refDateMs > toMs) continue;

    const subject = assessment.subject_ref ? subjectMap.get(assessment.subject_ref) : undefined;
    const subs = [...(subsByAssessment.get(assessmentId) ?? [])].sort((a, b) =>
      b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id),
    );

    if (assignment.withdrawn_at) {
      counts.withdrawn += 1;
      rows.push({
        assessment_id: assessmentId,
        assignment_id: assignment.id,
        title: assessment.title,
        subject_ref: assessment.subject_ref,
        subject_name: subject?.name ?? null,
        due_at: assessment.due_at,
        closed_at: assessment.closed_at,
        status: 'withdrawn',
        earned_points: null,
        max_points: assignment.max_points,
        percentage: null,
        submission_id: null,
        grading_revision_id: null,
        graded_at: null,
      });
      continue;
    }

    if (subs.length > 0) {
      const resolvedSubs = subs.map((s) => ({
        sub: s,
        res: resolveSubmissionScore(s, revisionById, revisionsBySub),
      }));
      const requiredVersion = assessment.points_exam_id ? examMap.get(assessment.points_exam_id)?.version_number ?? 0 : 0;
      const finalAttempt = resolvedSubs.find((entry) => {
        if (!entry.res.isFinal || !entry.res.revisionId) return false;
        const gradeExamId = revisionById.get(entry.res.revisionId)?.exam_id;
        return (gradeExamId ? examMap.get(gradeExamId)?.version_number ?? 0 : 0) >= requiredVersion;
      });
      if (finalAttempt) {
        const { sub, res } = finalAttempt;
        const maxPts = res.maxPoints;
        const pct = maxPts > 0 ? (res.earnedPoints / maxPts) * 100 : 0;
        counts.graded += 1;
        earnedPoints += res.earnedPoints;
        possiblePoints += maxPts;
        rows.push({
          assessment_id: assessmentId,
          assignment_id: assignment.id,
          title: assessment.title,
          subject_ref: assessment.subject_ref,
          subject_name: subject?.name ?? null,
          due_at: assessment.due_at,
          closed_at: assessment.closed_at,
          status: 'graded',
          earned_points: res.earnedPoints,
          max_points: maxPts,
          percentage: pct,
          submission_id: sub.id,
          grading_revision_id: res.revisionId,
          graded_at: res.gradedAt,
        });
      } else {
        const latest = resolvedSubs[0];
        counts.pending += 1;
        rows.push({
          assessment_id: assessmentId,
          assignment_id: assignment.id,
          title: assessment.title,
          subject_ref: assessment.subject_ref,
          subject_name: subject?.name ?? null,
          due_at: assessment.due_at,
          closed_at: assessment.closed_at,
          status: 'pending',
          earned_points: null,
          max_points: assignment.max_points,
          percentage: null,
          submission_id: latest.sub.id,
          grading_revision_id: latest.res.revisionId,
          graded_at: null,
        });
      }
      continue;
    }

    if (dataset.paper_attempts?.some((attempt) => attempt.assignment_ref === assignment.id && !attempt.submission_ref)) {
      counts.pending += 1;
      rows.push({ assessment_id: assessmentId, assignment_id: assignment.id, title: assessment.title,
        subject_ref: assessment.subject_ref, subject_name: subject?.name ?? null,
        due_at: assessment.due_at, closed_at: assessment.closed_at, status: 'pending',
        earned_points: null, max_points: assignment.max_points, percentage: null,
        submission_id: null, grading_revision_id: null, graded_at: null });
      continue;
    }
    if (isPastDueOrClosed(assessment, nowMs)) {
      counts.missing += 1;
      possiblePoints += assignment.max_points;
      rows.push({
        assessment_id: assessmentId,
        assignment_id: assignment.id,
        title: assessment.title,
        subject_ref: assessment.subject_ref,
        subject_name: subject?.name ?? null,
        due_at: assessment.due_at,
        closed_at: assessment.closed_at,
        status: 'missing',
        earned_points: 0,
        max_points: assignment.max_points,
        percentage: 0,
        submission_id: null,
        grading_revision_id: null,
        graded_at: null,
      });
    } else {
      counts.open += 1;
      rows.push({
        assessment_id: assessmentId,
        assignment_id: assignment.id,
        title: assessment.title,
        subject_ref: assessment.subject_ref,
        subject_name: subject?.name ?? null,
        due_at: assessment.due_at,
        closed_at: assessment.closed_at,
        status: 'open',
        earned_points: null,
        max_points: assignment.max_points,
        percentage: null,
        submission_id: null,
        grading_revision_id: null,
        graded_at: null,
      });
    }
  }

  rows.sort((a, b) => (a.due_at ?? a.title).localeCompare(b.due_at ?? b.title));

  return {
    student_id: student.id,
    student_code: student.student_code,
    name: student.name,
    average_percentage: possiblePoints > 0 ? (earnedPoints / possiblePoints) * 100 : null,
    earned_points: earnedPoints,
    possible_points: possiblePoints,
    counts,
    exams: rows,
  };
}

export interface QuestionDifficultyRow {
  questionId: string;
  correctCount: number;
  totalCount: number;
  difficultyPct: number;
  topDistractor: string | null;
  topDistractorPct: number | null;
}

export interface ConceptMasteryRow {
  concept: string;
  matchedCount: number;
  totalCount: number;
  masteryPct: number;
}

export interface CohortRow {
  student: Student;
  status: ProgressExamStatus;
  earnedPoints: number | null;
  maxPoints: number;
  percentage: number | null;
  submissionId: string | null;
  latencyMs: number | null;
}

export interface ClassAnalyticsSummary {
  assessment: Assessment | null;
  countedCount: number;
  pendingCount: number;
  missingCount: number;
  openCount: number;
  unassignedCount: number;
  meanPct: number | null;
  medianPct: number | null;
  passRatePct: number | null;
  minPct: number | null;
  maxPct: number | null;
  stdDevPct: number | null;
  gradeBands: { band: string; count: number }[];
  questionDifficulty: QuestionDifficultyRow[];
  conceptMastery: ConceptMasteryRow[];
  cohort: CohortRow[];
}

export function letterGrade(pct: number | null): string {
  if (pct === null) return '—';
  if (pct >= 90) return 'A';
  if (pct >= 80) return 'B';
  if (pct >= 70) return 'C';
  if (pct >= 60) return 'D';
  return 'F';
}

export function computeClassAnalytics(
  assessmentId: string,
  dataset: DashboardDataset,
  nowMs: number = Date.now(),
): ClassAnalyticsSummary {
  const assessment = dataset.assessments.find((a) => a.id === assessmentId) ?? null;
  const studentMap = new Map(dataset.students.map((s) => [s.id, s]));
  const examIds = new Set(
    dataset.exams.filter((e) => e.assessment_ref === assessmentId).map((e) => e.id),
  );
  if (assessment?.points_exam_id) examIds.add(assessment.points_exam_id);

  const cohort: CohortRow[] = [];
  const countedScores: number[] = [];
  const countedSubmissionIds = new Set<string>();
  let pendingCount = 0;
  let missingCount = 0;
  let openCount = 0;

  const assignments = dataset.exam_assignments.filter(
    (a) => a.assessment_ref === assessmentId && !a.withdrawn_at,
  );
  const subById = new Map(dataset.submissions.map((s) => [s.id, s]));

  for (const assign of assignments) {
    const student = studentMap.get(assign.student_ref);
    if (!student) continue;
    const progress = computeStudentProgress(student, dataset, { nowMs });
    const row = progress.exams.find((e) => e.assessment_id === assessmentId);
    if (!row) continue;

    const sub = row.submission_id ? subById.get(row.submission_id) : undefined;
    const timings = (sub?.report_json?.timings as Record<string, unknown> | undefined) ?? sub?.report_json;
    const latencyMs = typeof timings?.total_ms === 'number' ? timings.total_ms : null;

    cohort.push({
      student,
      status: row.status,
      earnedPoints: row.earned_points,
      maxPoints: row.max_points,
      percentage: row.percentage,
      submissionId: row.submission_id,
      latencyMs,
    });

    if (row.status === 'graded' && row.percentage !== null) {
      countedScores.push(row.percentage);
      if (row.submission_id) countedSubmissionIds.add(row.submission_id);
    } else if (row.status === 'missing') {
      countedScores.push(0);
      missingCount += 1;
    } else if (row.status === 'pending') {
      pendingCount += 1;
    } else if (row.status === 'open') {
      openCount += 1;
    }
  }

  const unassignedCount = dataset.submissions.filter(
    (s) => examIds.has(s.exam_id) && s.identity_status === 'unassigned',
  ).length;

  const n = countedScores.length;
  const sorted = [...countedScores].sort((a, b) => a - b);
  const meanPct = n > 0 ? countedScores.reduce((a, b) => a + b, 0) / n : null;
  const medianPct =
    n > 0
      ? n % 2 === 1
        ? sorted[(n - 1) / 2]
        : (sorted[n / 2 - 1] + sorted[n / 2]) / 2
      : null;
  const passRatePct =
    n > 0 ? (countedScores.filter((s) => s >= 60).length / n) * 100 : null;
  const minPct = n > 0 ? sorted[0] : null;
  const maxPct = n > 0 ? sorted[n - 1] : null;
  const stdDevPct =
    n > 0 && meanPct !== null
      ? Math.sqrt(countedScores.reduce((acc, s) => acc + (s - meanPct) ** 2, 0) / n)
      : null;

  const bands = [
    { band: 'A (90-100)', count: 0 },
    { band: 'B (80-89)', count: 0 },
    { band: 'C (70-79)', count: 0 },
    { band: 'D (60-69)', count: 0 },
    { band: 'F (<60)', count: 0 },
  ];
  for (const s of countedScores) {
    if (s >= 90) bands[0].count += 1;
    else if (s >= 80) bands[1].count += 1;
    else if (s >= 70) bands[2].count += 1;
    else if (s >= 60) bands[3].count += 1;
    else bands[4].count += 1;
  }

  // Question difficulty & distractors across counted submissions
  const qStats = new Map<
    string,
    { correct: number; total: number; distractors: Map<string, number> }
  >();
  const conceptStats = new Map<string, { matched: number; total: number }>();

  for (const ans of dataset.submission_answers) {
    if (!countedSubmissionIds.has(ans.submission_id)) continue;
    const entry = qStats.get(ans.question_id) ?? {
      correct: 0,
      total: 0,
      distractors: new Map(),
    };
    entry.total += 1;
    const isCorrect =
      ans.status === 'correct' || (ans.max_points > 0 && ans.awarded_points >= ans.max_points);
    if (isCorrect) {
      entry.correct += 1;
    } else {
      const chosen =
        (ans.result_json?.selected_option as string | undefined) ??
        (ans.result_json?.detected_choice as string | undefined) ??
        null;
      if (chosen) {
        entry.distractors.set(chosen, (entry.distractors.get(chosen) ?? 0) + 1);
      }
    }
    qStats.set(ans.question_id, entry);

    const matched = ans.result_json?.matched_concepts;
    const missing = ans.result_json?.missing_concepts;
    if (Array.isArray(matched)) {
      for (const c of matched) {
        if (typeof c !== 'string') continue;
        const cs = conceptStats.get(c) ?? { matched: 0, total: 0 };
        cs.matched += 1;
        cs.total += 1;
        conceptStats.set(c, cs);
      }
    }
    if (Array.isArray(missing)) {
      for (const c of missing) {
        if (typeof c !== 'string') continue;
        const cs = conceptStats.get(c) ?? { matched: 0, total: 0 };
        cs.total += 1;
        conceptStats.set(c, cs);
      }
    }
  }

  const questionDifficulty: QuestionDifficultyRow[] = Array.from(qStats.entries())
    .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
    .map(([questionId, st]) => {
      let topDistractor: string | null = null;
      let topCount = 0;
      for (const [opt, cnt] of st.distractors.entries()) {
        if (cnt > topCount) {
          topCount = cnt;
          topDistractor = opt;
        }
      }
      return {
        questionId,
        correctCount: st.correct,
        totalCount: st.total,
        difficultyPct: st.total > 0 ? (st.correct / st.total) * 100 : 0,
        topDistractor,
        topDistractorPct: st.total > 0 && topCount > 0 ? (topCount / st.total) * 100 : null,
      };
    });

  const conceptMastery: ConceptMasteryRow[] = Array.from(conceptStats.entries()).map(
    ([concept, st]) => ({
      concept,
      matchedCount: st.matched,
      totalCount: st.total,
      masteryPct: st.total > 0 ? (st.matched / st.total) * 100 : 0,
    }),
  );

  return {
    assessment,
    countedCount: n,
    pendingCount,
    missingCount,
    openCount,
    unassignedCount,
    meanPct,
    medianPct,
    passRatePct,
    minPct,
    maxPct,
    stdDevPct,
    gradeBands: bands,
    questionDifficulty,
    conceptMastery,
    cohort,
  };
}

export interface CsvImportPreviewRow {
  rowNumber: number;
  student_code: string;
  name: string;
  email: string | null;
  action: 'create' | 'update' | 'error';
  existingId: string | null;
  error: string | null;
}

export function parseRosterCsvPreview(
  csvText: string,
  existingStudents: Student[],
): CsvImportPreviewRow[] {
  const lines = csvText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (lines.length === 0) return [];

  const header = lines[0].split(',').map((h) => h.trim().toLowerCase());
  const idIdx = header.indexOf('student_id') !== -1 ? header.indexOf('student_id') : header.indexOf('student_code');
  const nameIdx = header.indexOf('name');
  const emailIdx = header.indexOf('email');

  if (idIdx === -1 || nameIdx === -1) {
    return [
      {
        rowNumber: 1,
        student_code: '',
        name: '',
        email: null,
        action: 'error',
        existingId: null,
        error: 'CSV header must contain student_id and name columns',
      },
    ];
  }

  const byCode = new Map(existingStudents.map((s) => [s.student_code.trim(), s]));
  const seenCodes = new Set<string>();
  const rows: CsvImportPreviewRow[] = [];

  for (let i = 1; i < lines.length; i += 1) {
    const cols = lines[i].split(',').map((c) => c.trim());
    const studentCode = cols[idIdx] ?? '';
    const name = cols[nameIdx] ?? '';
    const rawEmail = emailIdx !== -1 ? (cols[emailIdx] ?? '') : '';

    if (!studentCode || !name) {
      rows.push({
        rowNumber: i + 1,
        student_code: studentCode,
        name,
        email: rawEmail || null,
        action: 'error',
        existingId: null,
        error: 'Missing required student_id or name',
      });
      continue;
    }
    if (seenCodes.has(studentCode)) {
      rows.push({
        rowNumber: i + 1,
        student_code: studentCode,
        name,
        email: rawEmail || null,
        action: 'error',
        existingId: null,
        error: `Duplicate student_id "${studentCode}" in CSV`,
      });
      continue;
    }
    seenCodes.add(studentCode);

    const existing = byCode.get(studentCode);
    if (existing) {
      rows.push({
        rowNumber: i + 1,
        student_code: studentCode,
        name,
        email: rawEmail ? rawEmail : existing.email,
        action: 'update',
        existingId: existing.id,
        error: null,
      });
    } else {
      rows.push({
        rowNumber: i + 1,
        student_code: studentCode,
        name,
        email: rawEmail || null,
        action: 'create',
        existingId: null,
        error: null,
      });
    }
  }

  return rows;
}
