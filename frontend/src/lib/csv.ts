import { letterGrade, type ClassAnalyticsSummary } from '@/lib/progress';
import type { StudentProgressSummary } from '@/types/domain';

function escapeCsvCell(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '';
  const str = String(value);
  if (str.includes(',') || str.includes('"') || str.includes('\n')) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export function downloadCsv(filename: string, rows: (string | number | null | undefined)[][]): void {
  const content = rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');
  const blob = new Blob([content], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export function exportClassAnalyticsCsv(
  analytics: ClassAnalyticsSummary,
  syncedAtIso: string,
): void {
  const title = analytics.assessment?.title ?? 'Assessment';
  const rows: (string | number | null | undefined)[][] = [
    ['# Report', title],
    ['# Synced At', syncedAtIso],
    ['# Scope', `Counted=${analytics.countedCount}, Pending=${analytics.pendingCount}, Missing=${analytics.missingCount}, Open=${analytics.openCount}`],
    ['student_id', 'name', 'status', 'earned_points', 'max_points', 'percentage', 'letter_grade', 'latency_ms'],
    ...analytics.cohort.map((row) => [
      row.student.student_code,
      row.student.name,
      row.status,
      row.earnedPoints,
      row.maxPoints,
      row.percentage !== null ? row.percentage.toFixed(2) : '',
      letterGrade(row.percentage),
      row.latencyMs !== null ? row.latencyMs.toFixed(1) : '',
    ]),
  ];
  downloadCsv(`class-report-${title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.csv`, rows);
}

export function exportStudentProgressCsv(
  progress: StudentProgressSummary,
  syncedAtIso: string,
): void {
  const rows: (string | number | null | undefined)[][] = [
    ['# Student', `${progress.name} (${progress.student_code})`],
    ['# Synced At', syncedAtIso],
    ['# Weighted Total', `${progress.earned_points}/${progress.possible_points} (${progress.average_percentage !== null ? progress.average_percentage.toFixed(2) + '%' : 'N/A'})`],
    ['student_id', 'name', 'exam', 'subject', 'status', 'earned_points', 'max_points', 'percentage'],
    ...progress.exams.map((ex) => [
      progress.student_code,
      progress.name,
      ex.title,
      ex.subject_name ?? '',
      ex.status,
      ex.earned_points,
      ex.max_points,
      ex.percentage !== null ? ex.percentage.toFixed(2) : '',
    ]),
  ];
  downloadCsv(`student-progress-${progress.student_code}.csv`, rows);
}
