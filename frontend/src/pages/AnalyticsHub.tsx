import { useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Download, Printer, Search, Users } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input, Select } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { exportClassAnalyticsCsv } from '@/lib/csv';
import { computeClassAnalytics, letterGrade } from '@/lib/progress';
import { formatPct } from '@/lib/utils';
import type { DashboardDataset } from '@/types/domain';

interface AnalyticsHubProps {
  onOpenExams: () => void;
  loading: boolean;
  dataset: DashboardDataset;
  lastSyncedAt: string;
  onSelectStudent: (studentId: string) => void;
  onSelectSubmission: (submissionId: string) => void;
}

export function AnalyticsHub({
  onOpenExams,
  loading,
  dataset,
  lastSyncedAt,
  onSelectStudent,
  onSelectSubmission,
}: AnalyticsHubProps) {
  const [selectedAssessmentId, setSelectedAssessmentId] = useState<string>(
    () => dataset.assessments[0]?.id ?? '',
  );
  const [search, setSearch] = useState('');

  const activeAssessmentId =
    selectedAssessmentId && dataset.assessments.some((a) => a.id === selectedAssessmentId)
      ? selectedAssessmentId
      : (dataset.assessments[0]?.id ?? '');

  const analytics = useMemo(
    () =>
      activeAssessmentId
        ? computeClassAnalytics(activeAssessmentId, dataset)
        : computeClassAnalytics('', dataset),
    [activeAssessmentId, dataset],
  );

  const filteredCohort = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return analytics.cohort;
    return analytics.cohort.filter(
      (c) =>
        c.student.student_code.toLowerCase().includes(q) ||
        c.student.name.toLowerCase().includes(q),
    );
  }, [analytics.cohort, search]);

  if (!analytics.assessment) {
    return (
      <Card className="p-8 text-center">
        <CardTitle>{loading ? 'Loading assessments…' : 'No assessments yet'}</CardTitle>
        {!loading && <>
          <p className="my-4 text-sm text-slate-600">Prepare an exam and assign students to start tracking results.</p>
          <Button onClick={onOpenExams}>Open exams</Button>
        </>}
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="w-full sm:w-72">
            <Select
              aria-label="Select Assessment"
              value={activeAssessmentId}
              onChange={(e) => setSelectedAssessmentId(e.target.value)}
            >
              {dataset.assessments.length === 0 ? (
                <option value="">No assessments yet</option>
              ) : (
                dataset.assessments.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.title}
                  </option>
                ))
              )}
            </Select>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <Badge variant="success">Counted: {analytics.countedCount}</Badge>
            <Badge variant="warning">Pending: {analytics.pendingCount}</Badge>
            <Badge variant="danger">Missing: {analytics.missingCount}</Badge>
            <Badge variant="outline">Open: {analytics.openCount}</Badge>
            {analytics.unassignedCount > 0 && (
              <Badge variant="info">Unassigned Scans: {analytics.unassignedCount}</Badge>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2 no-print">
          <Button
            variant="outline"
            size="sm"
            onClick={() => exportClassAnalyticsCsv(analytics, lastSyncedAt)}
            disabled={!analytics.assessment}
          >
            <Download className="h-4 w-4" /> Export CSV
          </Button>
          <Button variant="outline" size="sm" onClick={() => window.print()}>
            <Printer className="h-4 w-4" /> Print report
          </Button>
        </div>
      </div>

      {analytics.countedCount === 0 ? (
        <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-600">
          Charts will appear when scores count toward this assessment.
        </p>
      ) : <>
      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
        <Card>
          <CardHeader className="pb-1">
            <CardDescription>Average</CardDescription>
            <CardTitle className="text-2xl">{formatPct(analytics.meanPct)}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1">
            <CardDescription>Median Score</CardDescription>
            <CardTitle className="text-2xl">{formatPct(analytics.medianPct)}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1">
            <CardDescription>Pass Rate (≥60%)</CardDescription>
            <CardTitle className="text-2xl">{formatPct(analytics.passRatePct)}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1">
            <CardDescription>High / Low</CardDescription>
            <CardTitle className="text-xl">
              {formatPct(analytics.maxPct)} / {formatPct(analytics.minPct)}
            </CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1">
            <CardDescription>Standard deviation</CardDescription>
            <CardTitle className="text-2xl">
              {analytics.stdDevPct !== null ? analytics.stdDevPct.toFixed(1) : '—'}
            </CardTitle>
          </CardHeader>
        </Card>
      </div>

      {/* Charts */}
      <div className={analytics.questionDifficulty.length ? "grid gap-6 lg:grid-cols-2" : "grid"}>
        <Card>
          <CardHeader>
            <CardTitle>Score Distribution</CardTitle>
            <CardDescription>
              Latest final scores, weighted by points. Overdue missing work counts as zero.
            </CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={analytics.gradeBands}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="band" tick={{ fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" fill="#4f46e5" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        {analytics.questionDifficulty.length > 0 && <Card>
          <CardHeader>
            <CardTitle>Correct answers by question</CardTitle>
            <CardDescription>
              Green ≥75% · Amber 40–74% · Red below 40%
            </CardDescription>
          </CardHeader>
          <CardContent className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={analytics.questionDifficulty}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="questionId" tick={{ fontSize: 11 }} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                  <Tooltip
                    formatter={(val: number) => `${val.toFixed(1)}%`}
                  />
                  <Bar dataKey="difficultyPct" radius={[4, 4, 0, 0]}>
                    {analytics.questionDifficulty.map((entry) => {
                      const fill =
                        entry.difficultyPct >= 75
                          ? '#10b981'
                          : entry.difficultyPct >= 40
                            ? '#f59e0b'
                            : '#ef4444';
                      return <Cell key={entry.questionId} fill={fill} />;
                    })}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
          </CardContent>
        </Card>}
      </div>

      </>}

      {/* Rubric Concept Mastery */}
      {analytics.conceptMastery.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Rubric Concept Mastery</CardTitle>
            <CardDescription>
              Concepts demonstrated in graded written answers.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            {analytics.conceptMastery.map((c) => (
              <div key={c.concept} className="space-y-1">
                <div className="flex justify-between text-xs font-medium">
                  <span className="text-slate-700">{c.concept}</span>
                  <span className="text-slate-500">
                    {c.matchedCount}/{c.totalCount} ({c.masteryPct.toFixed(0)}%)
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={
                      c.masteryPct >= 75
                        ? 'h-full bg-emerald-500'
                        : c.masteryPct >= 45
                          ? 'h-full bg-amber-500'
                          : 'h-full bg-rose-500'
                    }
                    style={{ width: `${c.masteryPct}%` }}
                  />
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Cohort Roster Table */}
      <Card>
        <CardHeader className="flex flex-col gap-3 space-y-0 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Users className="h-4 w-4 text-indigo-600" /> Student scores
            </CardTitle>
            <CardDescription>
              Select a name for progress or open a scan to review answers.
            </CardDescription>
          </div>
          <div className="relative w-full sm:w-64 no-print">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
            <Input
              aria-label="Search students" placeholder="Search by name or ID"
              className="pl-8"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Student ID</TableHead>
                <TableHead>Name</TableHead>
                <TableHead>Score</TableHead>
                <TableHead>Percentage</TableHead>
                <TableHead>Grade</TableHead>
                <TableHead>Grading time</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="no-print">Action</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filteredCohort.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} className="text-center text-slate-400 py-8">
                    {search ? 'No matching students.' : 'No students assigned to this assessment.'}
                  </TableCell>
                </TableRow>
              ) : (
                filteredCohort.map((row) => (
                  <TableRow key={row.student.id}>
                    <TableCell className="font-mono text-xs">{row.student.student_code}</TableCell>
                    <TableCell>
                      <button
                        type="button"
                        className="font-medium text-indigo-600 hover:underline cursor-pointer"
                        onClick={() => onSelectStudent(row.student.id)}
                      >
                        {row.student.name}
                      </button>
                    </TableCell>
                    <TableCell>
                      {row.earnedPoints !== null
                        ? `${row.earnedPoints.toFixed(1)} / ${row.maxPoints.toFixed(1)}`
                        : `— / ${row.maxPoints.toFixed(1)}`}
                    </TableCell>
                    <TableCell>{formatPct(row.percentage)}</TableCell>
                    <TableCell className="font-semibold">{letterGrade(row.percentage)}</TableCell>
                    <TableCell className="text-xs text-slate-500">
                      {row.latencyMs !== null ? `${row.latencyMs.toFixed(0)} ms` : '—'}
                    </TableCell>
                    <TableCell>
                      <Badge
                        variant={
                          row.status === 'graded'
                            ? 'success'
                            : row.status === 'pending'
                              ? 'warning'
                              : row.status === 'missing'
                                ? 'danger'
                                : 'outline'
                        }
                      >
                        {row.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="no-print">
                      {row.submissionId ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => onSelectSubmission(row.submissionId!)}
                        >
                          View Scan
                        </Button>
                      ) : (
                        <span className="text-xs text-slate-400">No scan</span>
                      )}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
