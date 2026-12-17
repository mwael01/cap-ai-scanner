import { useMemo, useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Archive,
  Download,
  FileSpreadsheet,
  Plus,
  Printer,
  Search,
  UserPlus,
  Users,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input, Select, Textarea } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { exportStudentProgressCsv } from '@/lib/csv';
import { computeStudentProgress, parseRosterCsvPreview } from '@/lib/progress';
import { supabase } from '@/lib/supabase';
import { formatDateTime, formatPct, newUuidHex } from '@/lib/utils';
import type { DashboardDataset, Student } from '@/types/domain';

interface StudentsPageProps {
  dataset: DashboardDataset;
  lastSyncedAt: string;
  selectedStudentId: string | null;
  onSelectStudentId: (id: string | null) => void;
  onRefresh: () => Promise<void>;
  onSelectSubmission: (submissionId: string) => void;
}

async function saveStudentVersion(payload: Record<string, unknown>, expectedRevision?: number) {
  if (!supabase) throw new Error('Supabase is not configured');
  if (expectedRevision === undefined) {
    await supabase.from('students').insert(payload).throwOnError();
  } else {
    const { error } = await supabase.from('students').update(payload).eq('id', String(payload.id))
      .eq('revision', expectedRevision).select('id').single();
    if (error) throw new Error('Student changed elsewhere. Refresh and review the latest record before saving.');
  }
}

export function StudentsPage({
  dataset,
  lastSyncedAt,
  selectedStudentId,
  onSelectStudentId,
  onRefresh,
  onSelectSubmission,
}: StudentsPageProps) {
  const [search, setSearch] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [classFilter, setClassFilter] = useState('');
  const [subjectFilter, setSubjectFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Add/Edit Student dialog
  const [studentModalOpen, setStudentModalOpen] = useState(false);
  const [editingStudent, setEditingStudent] = useState<Student | null>(null);
  const [formCode, setFormCode] = useState('');
  const [formName, setFormName] = useState('');
  const [formEmail, setFormEmail] = useState('');
  const [formClassId, setFormClassId] = useState('');

  // CSV Import dialog
  const [csvModalOpen, setCsvModalOpen] = useState(false);
  const [csvText, setCsvText] = useState('student_id,name,email\n0099,Nadia Hassan,nadia@school.edu');
  const [csvTargetClassId, setCsvTargetClassId] = useState('');

  // New Class / Subject inline
  const [newClassName, setNewClassName] = useState('');
  const [newClassCode, setNewClassCode] = useState('');
  const [newSubjectName, setNewSubjectName] = useState('');
  const [newSubjectCode, setNewSubjectCode] = useState('');

  const activeEnrollments = useMemo(
    () => dataset.enrollments.filter((e) => !e.left_at),
    [dataset.enrollments],
  );
  const classMap = useMemo(() => new Map(dataset.classes.map((c) => [c.id, c])), [dataset.classes]);

  const studentClassesMap = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const enr of activeEnrollments) {
      const cls = classMap.get(enr.class_ref);
      if (!cls) continue;
      const list = map.get(enr.student_ref) ?? [];
      list.push(cls.name);
      map.set(enr.student_ref, list);
    }
    return map;
  }, [activeEnrollments, classMap]);

  const filteredStudents = useMemo(() => {
    const q = search.trim().toLowerCase();
    return dataset.students.filter((s) => {
      if (!showArchived && s.archived) return false;
      if (classFilter) {
        const enrolled = activeEnrollments.some(
          (e) => e.student_ref === s.id && e.class_ref === classFilter,
        );
        if (!enrolled) return false;
      }
      if (!q) return true;
      return (
        s.student_code.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        (s.email ?? '').toLowerCase().includes(q)
      );
    });
  }, [activeEnrollments, classFilter, dataset.students, search, showArchived]);

  const selectedStudent = useMemo(
    () =>
      dataset.students.find((s) => s.id === selectedStudentId) ??
      filteredStudents[0] ??
      null,
    [dataset.students, filteredStudents, selectedStudentId],
  );

  const selectedProgress = useMemo(
    () =>
      selectedStudent
        ? computeStudentProgress(selectedStudent, dataset, {
            subjectRef: subjectFilter || null,
          })
        : null,
    [dataset, selectedStudent, subjectFilter],
  );

  const csvPreview = useMemo(
    () => parseRosterCsvPreview(csvText, dataset.students),
    [csvText, dataset.students],
  );

  const openAddStudent = () => {
    setEditingStudent(null);
    setFormCode('');
    setFormName('');
    setFormEmail('');
    setFormClassId(dataset.classes[0]?.id ?? '');
    setStudentModalOpen(true);
  };

  const openEditStudent = (s: Student) => {
    setEditingStudent(s);
    setFormCode(s.student_code);
    setFormName(s.name);
    setFormEmail(s.email ?? '');
    setFormClassId('');
    setStudentModalOpen(true);
  };

  const handleSaveStudent = async () => {
    if (!supabase || !formCode.trim() || !formName.trim()) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const now = new Date().toISOString();
      const id = editingStudent ? editingStudent.id : newUuidHex();
      const payload = {
        id,
        student_code: formCode.trim(),
        name: formName.trim(),
        email: formEmail.trim() || null,
        archived: editingStudent ? editingStudent.archived : false,
        created_at: editingStudent ? editingStudent.created_at : now,
        updated_at: now,
        revision: editingStudent ? editingStudent.revision + 1 : 1,
      };
      await saveStudentVersion(payload, editingStudent?.revision);

      if (!editingStudent && formClassId) {
        await supabase.from('enrollments').insert({
          id: newUuidHex(),
          student_ref: id,
          class_ref: formClassId,
          joined_at: now,
          left_at: null,
          revision: 1,
        }).throwOnError();
      }
      setStudentModalOpen(false);
      onSelectStudentId(id);
      setStatusMsg(editingStudent ? 'Student updated.' : 'Student created.');
      await onRefresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : 'Failed to save student');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleArchive = async (s: Student) => {
    if (!supabase) return;
    setBusy(true);
    try {
      const { error } = await supabase
        .from('students')
        .update({
          archived: !s.archived,
          updated_at: new Date().toISOString(),
          revision: s.revision + 1,
        })
        .eq('id', s.id).eq('revision', s.revision).select('id').single();
      if (error) throw error;
      await onRefresh();
    } catch (err) { setStatusMsg(err instanceof Error ? err.message : 'Archive update failed'); } finally {
      setBusy(false);
    }
  };

  const handleCommitCsv = async () => {
    if (!supabase) return;
    const validRows = csvPreview.filter((r) => r.action !== 'error');
    if (validRows.length === 0) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const now = new Date().toISOString();
      const existingById = new Map(dataset.students.map((s) => [s.id, s]));
      for (const r of validRows) {
        const prev = r.existingId ? existingById.get(r.existingId) : undefined;
        const id = prev ? prev.id : newUuidHex();
        await saveStudentVersion({
          id,
          student_code: r.student_code,
          name: r.name,
          email: r.email,
          archived: prev ? prev.archived : false,
          created_at: prev ? prev.created_at : now,
          updated_at: now,
          revision: prev ? prev.revision + 1 : 1,
        }, prev?.revision);

        if (csvTargetClassId) {
          const alreadyEnrolled = activeEnrollments.some(
            (e) => e.student_ref === id && e.class_ref === csvTargetClassId,
          );
          if (!alreadyEnrolled) {
            await supabase.from('enrollments').insert({
              id: newUuidHex(),
              student_ref: id,
              class_ref: csvTargetClassId,
              joined_at: now,
              left_at: null,
              revision: 1,
            }).throwOnError();
          }
        }
      }
      setCsvModalOpen(false);
      setStatusMsg(`Imported ${validRows.length} student row(s).`);
      await onRefresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : 'CSV import failed');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateClass = async () => {
    if (!supabase || !newClassCode.trim() || !newClassName.trim()) return;
    setBusy(true);
    try {
      const now = new Date().toISOString();
      const { error } = await supabase.from('classes').insert({
        id: newUuidHex(),
        code: newClassCode.trim(),
        name: newClassName.trim(),
        academic_year: '2026-2027',
        archived: false,
        created_at: now,
        updated_at: now,
        revision: 1,
      });
      if (error) throw error;
      setNewClassCode('');
      setNewClassName('');
      await onRefresh();
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSubject = async () => {
    if (!supabase || !newSubjectCode.trim() || !newSubjectName.trim()) return;
    setBusy(true);
    try {
      const now = new Date().toISOString();
      const { error } = await supabase.from('subjects').insert({
        id: newUuidHex(),
        code: newSubjectCode.trim(),
        name: newSubjectName.trim(),
        academic_year: '2026-2027',
        archived: false,
        created_at: now,
        updated_at: now,
        revision: 1,
      });
      if (error) throw error;
      setNewSubjectCode('');
      setNewSubjectName('');
      await onRefresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {statusMsg && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2 text-xs text-indigo-800">
          {statusMsg}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Roster & Groups */}
        <div className="space-y-6 lg:col-span-5 no-print">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2">
                  <Users className="h-4 w-4 text-indigo-600" /> Student Roster (
                  {filteredStudents.length})
                </CardTitle>
                <div className="flex gap-1.5">
                  <Button size="sm" variant="outline" onClick={() => setCsvModalOpen(true)}>
                    <FileSpreadsheet className="h-3.5 w-3.5" /> CSV Import
                  </Button>
                  <Button size="sm" onClick={openAddStudent}>
                    <UserPlus className="h-3.5 w-3.5" /> Add
                  </Button>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2 pt-2">
                <div className="relative">
                  <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
                  <Input
                    placeholder="Search ID/name..."
                    className="pl-8"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
                <Select value={classFilter} onChange={(e) => setClassFilter(e.target.value)}>
                  <option value="">All Classes</option>
                  {dataset.classes.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>
              <label className="flex items-center gap-2 pt-1 text-xs text-slate-600 cursor-pointer">
                <input
                  type="checkbox"
                  checked={showArchived}
                  onChange={(e) => setShowArchived(e.target.checked)}
                />
                Show archived students
              </label>
            </CardHeader>
            <CardContent className="max-h-[420px] overflow-y-auto space-y-2">
              {filteredStudents.map((s) => {
                const isSelected = selectedStudent?.id === s.id;
                const groups = studentClassesMap.get(s.id) ?? [];
                return (
                  <div
                    key={s.id}
                    onClick={() => onSelectStudentId(s.id)}
                    className={`flex items-center justify-between rounded-lg border p-3 transition-colors cursor-pointer ${
                      isSelected
                        ? 'border-indigo-500 bg-indigo-50/50'
                        : 'border-slate-200 hover:bg-slate-50'
                    }`}
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs text-slate-500">{s.student_code}</span>
                        <span className="font-medium text-sm text-slate-900">{s.name}</span>
                        {s.archived && <Badge variant="outline">Archived</Badge>}
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {groups.map((g) => (
                          <Badge key={g} variant="info">
                            {g}
                          </Badge>
                        ))}
                        {s.email && <span className="text-xs text-slate-400">{s.email}</span>}
                      </div>
                    </div>
                    <div className="flex gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          openEditStudent(s);
                        }}
                      >
                        Edit
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleArchive(s);
                        }}
                        title={s.archived ? 'Restore' : 'Archive'}
                      >
                        <Archive className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                );
              })}
            </CardContent>
          </Card>

          {/* Classes & Subjects Quick Manager */}
          <details className="rounded-xl border border-slate-200 bg-white p-5">
            <summary className="cursor-pointer text-sm font-semibold">
              Manage classes ({dataset.classes.length}) and subjects ({dataset.subjects.length})
            </summary>
            <div className="mt-4 space-y-4">
              <div className="grid sm:grid-cols-2 gap-2">
                <Input
                  placeholder="Class code (e.g. 12C)"
                  value={newClassCode}
                  onChange={(e) => setNewClassCode(e.target.value)}
                />
                <Input
                  placeholder="Class name"
                  value={newClassName}
                  onChange={(e) => setNewClassName(e.target.value)}
                />
                <Button className="sm:col-span-2" size="sm" onClick={() => void handleCreateClass()} disabled={busy}>
                  <Plus className="h-3.5 w-3.5" /> Add Class
                </Button>
              </div>
              <div className="grid sm:grid-cols-2 gap-2">
                <Input
                  placeholder="Subject code (CHEM)"
                  value={newSubjectCode}
                  onChange={(e) => setNewSubjectCode(e.target.value)}
                />
                <Input
                  placeholder="Subject name"
                  value={newSubjectName}
                  onChange={(e) => setNewSubjectName(e.target.value)}
                />
                <Button className="sm:col-span-2" size="sm" onClick={() => void handleCreateSubject()} disabled={busy}>
                  <Plus className="h-3.5 w-3.5" /> Add Subject
                </Button>
              </div>
            </div>
          </details>
        </div>

        {/* Right: Individual Student Profile & Progress */}
        <div className="space-y-6 lg:col-span-7">
          {!selectedStudent || !selectedProgress ? (
            <Card>
              <CardContent className="py-12 text-center text-sm text-slate-400">
                Select a student to inspect cross-exam progress and report exports.
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardHeader className="flex flex-wrap flex-row items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <Badge variant="outline" className="font-mono">
                      ID {selectedStudent.student_code}
                    </Badge>
                    <CardTitle className="text-xl">{selectedStudent.name}</CardTitle>
                  </div>
                  <CardDescription className="mt-1">
                    UUID: <span className="font-mono">{selectedStudent.id}</span> ·{' '}
                    {selectedStudent.email ?? 'No email'} · Synced {formatDateTime(lastSyncedAt)}
                  </CardDescription>
                </div>
                <div className="flex flex-wrap items-center gap-2 no-print">
                  <div className="w-40">
                    <Select
                      aria-label="Filter by subject"
                      value={subjectFilter}
                      onChange={(e) => setSubjectFilter(e.target.value)}
                    >
                      <option value="">All Subjects</option>
                      {dataset.subjects.map((sub) => (
                        <option key={sub.id} value={sub.id}>
                          {sub.name}
                        </option>
                      ))}
                    </Select>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => exportStudentProgressCsv(selectedProgress, lastSyncedAt)}
                  >
                    <Download className="h-4 w-4" /> CSV
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => window.print()}>
                    <Printer className="h-4 w-4" /> Print PDF
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-6">
                {/* Summary Strip */}
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="text-xs text-slate-500">Weighted Average</div>
                    <div className="text-xl font-bold text-indigo-600">
                      {formatPct(selectedProgress.average_percentage)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="text-xs text-slate-500">Points</div>
                    <div className="text-lg font-semibold">
                      {selectedProgress.earned_points.toFixed(1)} /{' '}
                      {selectedProgress.possible_points.toFixed(1)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="text-xs text-slate-500">Graded</div>
                    <div className="text-lg font-semibold text-emerald-600">
                      {selectedProgress.counts.graded}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="text-xs text-slate-500">Pending</div>
                    <div className="text-lg font-semibold text-amber-600">
                      {selectedProgress.counts.pending}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="text-xs text-slate-500">Missing (0)</div>
                    <div className="text-lg font-semibold text-rose-600">
                      {selectedProgress.counts.missing}
                    </div>
                  </div>
                </div>

                {/* Trend Chart */}
                {selectedProgress.exams.some((e) => e.percentage !== null) && (
                  <div className="h-52">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart
                        data={selectedProgress.exams
                          .filter((e) => e.percentage !== null)
                          .map((e) => ({
                            name: e.title.slice(0, 18),
                            pct: Number(e.percentage!.toFixed(1)),
                          }))}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                        <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Line
                          type="monotone"
                          dataKey="pct"
                          stroke="#4f46e5"
                          strokeWidth={2.5}
                          dot={{ r: 4 }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                )}

                {/* Exam History Table */}
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Assessment</TableHead>
                      <TableHead>Subject</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Points</TableHead>
                      <TableHead>%</TableHead>
                      <TableHead className="no-print">Inspect</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {selectedProgress.exams.map((ex) => (
                      <TableRow key={ex.assignment_id}>
                        <TableCell className="font-medium">{ex.title}</TableCell>
                        <TableCell className="text-xs text-slate-500">
                          {ex.subject_name ?? '—'}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant={
                              ex.status === 'graded'
                                ? 'success'
                                : ex.status === 'pending'
                                  ? 'warning'
                                  : ex.status === 'missing'
                                    ? 'danger'
                                    : 'outline'
                            }
                          >
                            {ex.status}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          {ex.earned_points !== null
                            ? `${ex.earned_points.toFixed(1)} / ${ex.max_points.toFixed(1)}`
                            : `— / ${ex.max_points.toFixed(1)}`}
                        </TableCell>
                        <TableCell>{formatPct(ex.percentage)}</TableCell>
                        <TableCell className="no-print">
                          {ex.submission_id ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => onSelectSubmission(ex.submission_id!)}
                            >
                              Open
                            </Button>
                          ) : (
                            <span className="text-xs text-slate-400">—</span>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      {/* Add / Edit Student Dialog */}
      <Dialog open={studentModalOpen} onOpenChange={setStudentModalOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editingStudent ? 'Edit Student' : 'Add Student'}</DialogTitle>
            <DialogDescription>
              School ID and name are required; stable internal UUID is preserved across edits.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div>
              <label className="text-xs font-medium text-slate-700">School / Teacher ID *</label>
              <Input
                value={formCode}
                onChange={(e) => setFormCode(e.target.value)}
                placeholder="e.g. 0011"
              />
            </div>
            <div>
              <label className="text-xs font-medium text-slate-700">Full Name *</label>
              <Input
                value={formName}
                onChange={(e) => setFormName(e.target.value)}
                placeholder="e.g. Amina Khalid"
              />
            </div>
            <div>
              <label className="text-xs font-medium text-slate-700">Email (optional)</label>
              <Input
                value={formEmail}
                onChange={(e) => setFormEmail(e.target.value)}
                placeholder="amina@school.edu"
              />
            </div>
            {!editingStudent && dataset.classes.length > 0 && (
              <div>
                <label className="text-xs font-medium text-slate-700">Initial Class</label>
                <Select value={formClassId} onChange={(e) => setFormClassId(e.target.value)}>
                  <option value="">None</option>
                  {dataset.classes.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setStudentModalOpen(false)}>
                Cancel
              </Button>
              <Button onClick={() => void handleSaveStudent()} disabled={busy}>
                Save Student
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* CSV Import Preview Dialog */}
      <Dialog open={csvModalOpen} onOpenChange={setCsvModalOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>CSV Roster Import (Preview &amp; Commit)</DialogTitle>
            <DialogDescription>
              Matches updates strictly by student_id. Leading-zero IDs and existing emails on blank
              cells are preserved.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <Select value={csvTargetClassId} onChange={(e) => setCsvTargetClassId(e.target.value)}>
              <option value="">No target class enrollment</option>
              {dataset.classes.map((c) => (
                <option key={c.id} value={c.id}>
                  Enroll imported students in: {c.name}
                </option>
              ))}
            </Select>
            <Textarea
              rows={5}
              value={csvText}
              onChange={(e) => setCsvText(e.target.value)}
              className="font-mono text-xs"
            />
            <div className="max-h-48 overflow-y-auto rounded-lg border border-slate-200">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Row</TableHead>
                    <TableHead>student_id</TableHead>
                    <TableHead>name</TableHead>
                    <TableHead>email</TableHead>
                    <TableHead>Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {csvPreview.map((r) => (
                    <TableRow key={`${r.rowNumber}-${r.student_code}`}>
                      <TableCell>{r.rowNumber}</TableCell>
                      <TableCell className="font-mono text-xs">{r.student_code}</TableCell>
                      <TableCell>{r.name}</TableCell>
                      <TableCell className="text-xs">{r.email ?? '—'}</TableCell>
                      <TableCell>
                        <Badge
                          variant={
                            r.action === 'create'
                              ? 'success'
                              : r.action === 'update'
                                ? 'info'
                                : 'danger'
                          }
                        >
                          {r.error ? r.error : r.action}
                        </Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setCsvModalOpen(false)}>
                Cancel
              </Button>
              <Button
                onClick={() => void handleCommitCsv()}
                disabled={busy || csvPreview.filter((r) => r.action !== 'error').length === 0}
              >
                Commit Valid Rows ({csvPreview.filter((r) => r.action !== 'error').length})
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
