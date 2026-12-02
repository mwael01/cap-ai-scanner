import { useEffect, useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { getStoragePublicUrl, supabase } from '@/lib/supabase';
import {
  readScannerStatus,
  requestScanner,
  scannerIsOnline,
  type ScannerStatus,
} from '@/lib/scanner';
import type { DashboardDataset } from '@/types/domain';

const EXAMPLE = JSON.stringify(
  {
    title: 'Physics practice',
    subject: 'Physics',
    class_name: 'Grade 12',
    date: '',
    questions_per_page: 4,
    questions: [
      {
        prompt: 'What is the SI unit of force?',
        choices: ['Newton', 'Joule', 'Watt', 'Pascal'],
        answer: 'A',
        points: 1,
      },
      {
        prompt: 'Acceleration is the rate of change of velocity.',
        kind: 'true_false',
        answer: 'T',
        points: 1,
      },
    ],
    written_questions: [
      {
        kind: 'short_answer',
        prompt: 'A 2 kg object accelerates at 3 m/s². Calculate the net force and show your work.',
        points: 4,
      },
      {
        kind: 'essay',
        prompt: 'Explain how mass and net force affect acceleration. Use an example to support your answer.',
        points: 5,
      },
    ],
  },
  null,
  2,
);

type SavedPdf = { path: string; pages?: number; students?: number };

export function PaperWorkspace({
  dataset,
  onRefresh,
}: {
  dataset: DashboardDataset;
  onRefresh: () => Promise<void>;
}) {
  const [status, setStatus] = useState<ScannerStatus | null>(null);
  const [statusError, setStatusError] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [definition, setDefinition] = useState(EXAMPLE);
  const [examId, setExamId] = useState<string | null>(null);
  const [students, setStudents] = useState<string[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [listedPdfs, setListedPdfs] = useState<SavedPdf[]>([]);
  const [generatedPdfs, setGeneratedPdfs] = useState<SavedPdf[]>([]);
  const [message, setMessage] = useState('');
  const [lastJob, setLastJob] = useState('');
  const [conflicts, setConflicts] = useState<
    {
      id: string;
      table_name: string;
      conflict_type: string;
      local_data: Record<string, unknown>;
      remote_data: Record<string, unknown>;
    }[]
  >([]);
  const [scanResult, setScanResult] = useState<Record<string, unknown> | null>(null);
  const resultPaper = scanResult?.paper_status as
    | {
        complete?: boolean;
        received_pages?: number[];
        page_count?: number;
        missing_pages?: number[];
      }
    | undefined;
  const resultGrade = scanResult?.grading as
    | { objective_score?: number; objective_max_score?: number; needs_review?: boolean; crops?: { status: string }[] }
    | undefined;
  const pendingWritten = resultGrade?.crops?.filter((crop) => crop.status === 'pending_heavy_ai').length ?? 0;
  const resultStudent = dataset.students.find((student) => student.id === scanResult?.student_ref);
  const [keyDraft, setKeyDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [subject, setSubject] = useState('');
  const [dueAt, setDueAt] = useState('');
  const papers = dataset.exams.filter((exam) => exam.template_id === 'a4-packet-v1');
  const currentPapers = papers.filter((exam) => !papers.some(
    (other) => other.assessment_ref === exam.assessment_ref && other.version_number > exam.version_number,
  ));
  const online = scannerIsOnline(status);
  useEffect(() => {
    let alive = true;
    async function refresh() {
      try {
        const next = await readScannerStatus();
        if (alive) {
          setStatus(next);
          setStatusError(false);
        }
      } catch {
        if (alive) {
          setStatus(null);
          setStatusError(true);
        }
      }
    }
    void refresh();
    const timer = setInterval(() => void refresh(), 10_000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  const selectedExam = examId === null
    ? currentPapers[0]?.id ?? ''
    : papers.find((exam) => exam.id === examId)?.id ?? '';
  const currentPaper = currentPapers.find((exam) => exam.id === selectedExam);
  const historical = Boolean(selectedExam && !currentPaper);
  const activeStudents = dataset.students.filter((student) => !student.archived);
  const selectedRefs = new Set(students);
  const selectedStudents = activeStudents.filter((student) => selectedRefs.has(student.id));
  const pageCount = Number(currentPaper?.template_json.page_count ?? 1);
  const studentsPerBatch = Math.floor(50 / pageCount);
  const batchCount = Math.ceil(selectedStudents.length / studentsPerBatch);
  const generatedPaths = new Set(generatedPdfs.map((pdf) => pdf.path));
  const savedPdfs = [
    ...generatedPdfs,
    ...listedPdfs.filter((pdf) => !generatedPaths.has(pdf.path)),
  ].filter((pdf) => pdf.path.startsWith(`papers/${selectedExam}/`));
  const questions = (currentPaper?.template_json.questions || []) as { id: string; prompt: string; options: { label: string; text: string }[] }[];
  const answerKey = { ...currentPaper?.answer_key_json, ...keyDraft };
  useEffect(() => {
    let alive = true;
    if (!selectedExam || !supabase) return;
    async function load() {
      const { data, error: listError } = await supabase!.storage
        .from(import.meta.env.VITE_SUPABASE_BUCKET || 'exam-scans')
        .list(`papers/${selectedExam}`, {
          limit: 100,
          sortBy: { column: 'created_at', order: 'desc' },
        });
      if (!alive) return;
      if (listError) {
        setError(listError.message);
        return;
      }
      setListedPdfs((data || [])
        .filter((item) => item.name.endsWith('.pdf'))
        .map((item) => ({ path: `papers/${selectedExam}/${item.name}` })));
    }
    void load();
    return () => {
      alive = false;
    };
  }, [selectedExam]);
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setMessage('Waiting for the scanner…');
    setError(null);
    try {
      await work();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scanner request failed');
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>Personalized exam papers</CardTitle>
          <Badge variant={online ? 'success' : 'warning'}>
            {online ? 'Pi connected through cloud relay' : 'Pi offline / status stale'}
          </Badge>
        </div>
        <CardDescription>
          Prepare multi-page exams, download student PDFs, and submit JPEG scans. The Pi processes
          requests through Supabase; no local address is required.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {status && (
          <p className="text-xs text-slate-600">
            {status.camera_available === false
              ? 'Camera unavailable; PDF preparation and JPEG uploads still work. '
              : ''}
            {status.sync.total_pending} items waiting for sync · {status.sync.open_conflicts}{' '}
            conflicts · Updated {new Date(status.updated_at).toLocaleString()}
          </p>
        )}
        {status?.sync.last_error && (
          <p className="text-sm text-rose-700">Sync: {status.sync.last_error}</p>
        )}
        {!!status?.sync.open_conflicts && (
          <div className="space-y-2 rounded border border-amber-200 p-3">
            <Button
              variant="outline"
              disabled={busy || !online}
              onClick={() =>
                void action(async () => {
                  const result = await requestScanner<{ items: typeof conflicts }>(
                    'sync_conflicts',
                    {},
                    undefined,
                    setLastJob,
                  );
                  setConflicts(result.items);
                  setMessage('Review both versions before choosing.');
                })
              }
            >
              Review synchronization conflicts
            </Button>
            {conflicts.map((conflict) => (
              <div key={conflict.id} className="space-y-2 border-t pt-2 text-xs">
                <p>
                  {conflict.table_name} · {conflict.conflict_type}
                </p>
                <div className="grid gap-2 md:grid-cols-2">
                  <pre className="max-h-40 overflow-auto">
                    Pi: {JSON.stringify(conflict.local_data, null, 2)}
                  </pre>
                  <pre className="max-h-40 overflow-auto">
                    Cloud: {JSON.stringify(conflict.remote_data, null, 2)}
                  </pre>
                </div>
                {conflict.conflict_type === 'grading_revision_collision' ? (
                  <p>
                    Resolve the grading_revisions conflict below; both decisions will be retained.
                  </p>
                ) : conflict.conflict_type === 'duplicate_student_code' ||
                  (conflict.conflict_type === 'duplicate_key' &&
                    conflict.table_name !== 'grading_revisions') ? (
                  <p>
                    Different records use the same unique ID/code. Review their IDs and correct the
                    duplicate before synchronizing.
                  </p>
                ) : (
                  <div className="flex gap-2">
                    {(['local', 'remote'] as const).map((choice) => (
                      <Button
                        key={choice}
                        size="sm"
                        disabled={busy}
                        onClick={() =>
                          void action(async () => {
                            await requestScanner(
                              'resolve_conflict',
                              { conflict_id: conflict.id, choice },
                              undefined,
                              setLastJob,
                            );
                            setConflicts((previous) =>
                              previous.filter((entry) => entry.id !== conflict.id),
                            );
                            setMessage('Conflict resolved; both histories are retained.');
                          })
                        }
                      >
                        Use {choice === 'local' ? 'Pi' : 'cloud'} version
                      </Button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        {error && (
          <p role="alert" className="text-sm text-rose-700">
            {error}
          </p>
        )}
        {statusError && (
          <p className="text-sm text-slate-600">Scanner status is unavailable. Saved PDFs remain accessible.</p>
        )}
        <details>
          <summary className="cursor-pointer text-sm font-medium">
            Prepare a new paper from questions
          </summary>
          <p className="my-2 text-xs text-slate-600">
            Edit the sample definition or import a JSON file. Use four choices for MCQ, or kind
            “true_false”. Up to four objective questions fit on each page. Add optional
            “written_questions” with kind “short_answer” or “essay” for lined response pages.
          </p>
          <Input
            aria-label="Import paper definition"
            type="file"
            accept=".json,application/json"
            onChange={async (event) => {
              const selected = event.target.files?.[0];
              if (!selected) return;
              setError(null);
              try {
                if (selected.size > 1024 * 1024) throw new Error('Exam definitions must be under 1 MiB.');
                setDefinition(JSON.stringify(JSON.parse(await selected.text()), null, 2));
              } catch (err) {
                setError(err instanceof Error ? err.message : 'Could not load exam definition');
              }
            }}
          />
          <Textarea
            aria-label="Paper definition"
            className="my-2 min-h-64 font-mono text-xs"
            value={definition}
            onChange={(event) => setDefinition(event.target.value)}
          />
          <Button
            disabled={busy || !online}
            onClick={() =>
              void action(async () => {
                const paper = await requestScanner<{ id: string; cloud_synced: boolean }>(
                  'prepare_paper',
                  { ...JSON.parse(definition), subject_ref: subject || null,
                    due_at: dueAt ? new Date(dueAt).toISOString() : null },
                  undefined,
                  setLastJob,
                );
                setExamId(paper.id);
                setKeyDraft({});
                setReason('');
                setScanResult(null);
                setMessage(paper.cloud_synced
                  ? 'Paper saved. Select students below to generate their PDFs.'
                  : 'Paper saved on the Pi. It will appear here once synchronized.');
              })
            }
          >
            Prepare paper
          </Button>
          <Select aria-label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)}>
            <option value="">No subject</option>
            {dataset.subjects.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
          <Input aria-label="Due date" type="datetime-local" value={dueAt} onChange={(e) => setDueAt(e.target.value)} />
        </details>
        {currentPaper && (
          <details>
            <summary>Correct answer key</summary>
            {questions.map((q) => <label className="block" key={q.id}>
              {q.prompt}
              <Select value={String(answerKey[q.id] ?? '')} onChange={(e) => setKeyDraft({ ...keyDraft, [q.id]: e.target.value })}>
                {q.options.map((o) => <option key={o.label} value={o.label}>{o.label} · {o.text}</option>)}
              </Select>
            </label>)}
            <Input aria-label="Correction reason" placeholder="Reason for correction" value={reason} onChange={(e) => setReason(e.target.value)} />
            <Button disabled={busy || !online || !reason.trim() || !Object.keys(keyDraft).length} onClick={() => void action(async () => {
              const result = await requestScanner<{ exam: { id: string }; regraded: number; review_required: number; skipped: number; cloud_synced: boolean }>(
                'change_paper_key', { exam_id: selectedExam, answer_key: answerKey, reason }, undefined, setLastJob,
              );
              setExamId(result.exam.id);
              setKeyDraft({});
              setReason('');
              setMessage(`Regraded ${result.regraded}. Needs review ${result.review_required}. Skipped ${result.skipped}. ${result.cloud_synced ? 'Synchronized.' : 'Saved on Pi. Sync pending.'} Download a fresh PDF.`);
            })}>Save corrected key and regrade</Button>
          </details>
        )}
        <div className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-sm">
            Saved paper
            <Select
              aria-label="Saved paper"
              disabled={busy}
              value={selectedExam}
              onChange={(event) => {
                setExamId(event.target.value);
                setKeyDraft({});
                setReason('');
                setScanResult(null);
              }}
            >
              <option value="">Choose a paper</option>
              {papers.map((exam) => (
                <option key={exam.id} value={exam.id}>
                  {exam.title} · v{exam.version_number}{currentPapers.includes(exam) ? '' : ' (history)'}
                </option>
              ))}
            </Select>
          </label>
          <label className="space-y-1 text-sm">
            Students for personalized PDFs
            <select
              aria-label="Students for PDF"
              disabled={busy}
              multiple
              className="min-h-28 w-full rounded border border-slate-200 p-2 text-sm"
              value={students}
              onChange={(event) =>
                setStudents(Array.from(event.target.selectedOptions, (option) => option.value))
              }
            >
              {activeStudents.map((student) => (
                  <option key={student.id} value={student.id}>
                    {student.student_code} · {student.name}
                  </option>
                ))}
            </select>
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Button type="button" size="sm" variant="outline" disabled={busy || !activeStudents.length}
            onClick={() => setStudents(activeStudents.map((student) => student.id))}>
            Select all students
          </Button>
          <Button type="button" size="sm" variant="outline" disabled={busy || !students.length}
            onClick={() => setStudents([])}>
            Clear selection
          </Button>
          <span>
            {selectedStudents.length} selected
            {currentPaper && batchCount > 0 && (
              <> · {pageCount * selectedStudents.length} pages across {batchCount} {batchCount === 1 ? 'PDF' : 'PDFs'}</>
            )}
          </span>
        </div>
        <Button
          disabled={busy || !online || !currentPaper || !selectedStudents.length || studentsPerBatch < 1}
          onClick={() =>
            void action(async () => {
              for (let start = 0; start < selectedStudents.length; start += studentsPerBatch) {
                const batch = selectedStudents.slice(start, start + studentsPerBatch);
                const batchNumber = start / studentsPerBatch + 1;
                setMessage(`Generating PDF ${batchNumber} of ${batchCount}. ${start} students ready to download.`);
                const result = await requestScanner<{ storage_path: string; pages: number }>(
                  'export_pdf',
                  { exam_id: selectedExam, student_refs: batch.map((student) => student.id) },
                  undefined,
                  setLastJob,
                );
                setGeneratedPdfs((previous) => [
                  ...previous.filter((item) => item.path !== result.storage_path),
                  { path: result.storage_path, pages: result.pages, students: batch.length },
                ]);
              }
              setMessage(`${batchCount} ${batchCount === 1 ? 'PDF' : 'PDFs'} ready for ${selectedStudents.length} students. Download below.`);
            })
          }
        >
          Generate student PDFs
        </Button>
        <div className="space-y-1 text-sm">
          <p className="font-medium">Saved PDF downloads {savedPdfs.length ? `(${savedPdfs.length})` : ''}</p>
          {savedPdfs.length === 0 && (
            <p className="text-xs text-slate-500">
              PDFs appear here after upload, and remain available while the scanner is offline.
            </p>
          )}
          {savedPdfs.map((pdf) => {
            const exportId = pdf.path.split('/').pop()!.slice(0, 12);
            return (
              <a
                key={pdf.path}
                className="block text-indigo-700 underline"
                href={`${getStoragePublicUrl(pdf.path)}?download=exam-${selectedExam.slice(0, 8)}-${exportId}.pdf`}
              >
                Download PDF · {exportId}
                {pdf.students && (
                  <> · {pdf.students} {pdf.students === 1 ? 'student' : 'students'} · {pdf.pages} {pdf.pages === 1 ? 'page' : 'pages'}</>
                )}
              </a>
            );
          })}
        </div>
        <div className="border-t border-slate-200 pt-3 space-y-2">
          <label className="text-sm">
            Upload a completed exam JPEG
            <Input
              aria-label="Exam JPEG"
              type="file"
              accept="image/jpeg,.jpg,.jpeg"
              onChange={(event) => setFile(event.target.files?.[0] || null)}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={busy || !online || historical || !selectedExam || !file}
              onClick={() =>
                void action(async () => {
                  const result = await requestScanner(
                    'upload_scan',
                    { exam_id: selectedExam },
                    file!,
                    setLastJob,
                  );
                  setScanResult(result);
                  setMessage(
                    result.cloud_synced
                      ? 'Scan saved and synchronized.'
                      : 'Scan saved on the Pi; cloud synchronization is queued.',
                  );
                })
              }
            >
              Upload and grade locally on Pi
            </Button>
            <Button
              variant="outline"
              disabled={busy || !online || historical || !selectedExam || status?.camera_available === false}
              onClick={() =>
                void action(async () => {
                  const result = await requestScanner(
                    'capture',
                    { exam_id: selectedExam },
                    undefined,
                    setLastJob,
                  );
                  setScanResult(result);
                  setMessage('Camera scan processed.');
                })
              }
            >
              Capture paper on Pi
            </Button>
            <Button
              variant="outline"
              disabled={busy || !online}
              onClick={() =>
                void action(async () => {
                  await requestScanner('sync', {}, undefined, setLastJob);
                  setMessage('Synchronization completed.');
                })
              }
            >
              Sync now
            </Button>
          </div>
        </div>
        {message && (
          <p role="status" className="text-sm text-indigo-800">
            {message}
          </p>
        )}
        {lastJob && (
          <p className="text-xs text-slate-500">
            Request: {lastJob}. If interrupted, check the saved paper and submission lists before
            submitting again.
          </p>
        )}
        {scanResult && (
          <div className="space-y-1 rounded border border-indigo-200 bg-indigo-50 p-3 text-sm">
            <p className="font-medium">
              {resultStudent
                ? `${resultStudent.student_code} · ${resultStudent.name}`
                : 'Student identification needs review'}
            </p>
            {resultPaper && (
              <p>
                {resultPaper.complete ? 'All pages received' : 'Pending pages'}:{' '}
                {resultPaper.received_pages?.join(', ')} of {resultPaper.page_count}.
                {!resultPaper.complete && ` Missing: ${resultPaper.missing_pages?.join(', ')}`}
              </p>
            )}
            {!!resultGrade?.objective_max_score && (
              <p>
                {resultPaper && !resultPaper.complete ? 'Page objective score' : 'Objective score'}:{' '}
                {resultGrade.objective_score} / {resultGrade.objective_max_score}
              </p>
            )}
            {!!pendingWritten && <p>Written responses saved for AI grading ({pendingWritten}).</p>}
            {resultGrade?.needs_review && <p>Teacher review required for uncertain marks.</p>}
            <p>
              {scanResult.cloud_synced
                ? 'Saved on Pi and synchronized to cloud.'
                : 'Saved on Pi; cloud upload queued.'}
            </p>
          </div>
        )}
        {!!status?.paper_attempts.length && (
          <div className="space-y-1 text-sm">
            <p className="font-medium">Page collection on scanner</p>
            {status.paper_attempts
              .filter((attempt) => attempt.exam_id === selectedExam || (attempt.superseded && !attempt.submission_ref))
              .map((attempt) => (
                <p key={attempt.id}>
                  {attempt.student_code} · {attempt.name}: {attempt.received_pages.length}/
                  {attempt.page_count} pages ·{' '}
                  {attempt.submission_ref ? 'Complete' : attempt.superseded ? 'Fresh copy required' : 'Pending pages'}{' '}
                  {Object.entries(attempt.page_images || {}).map(([page, path]) => (
                    <a
                      className="ml-2 text-indigo-700 underline"
                      key={page}
                      href={getStoragePublicUrl(path) || undefined}
                      target="_blank"
                      rel="noreferrer"
                    >
                      View page {page}
                    </a>
                  ))}
                </p>
              ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
