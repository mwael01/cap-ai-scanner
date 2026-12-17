import { useEffect, useMemo, useState } from 'react';
import { requestScanner } from '@/lib/scanner';
import { useDropzone } from 'react-dropzone';
import { TransformComponent, TransformWrapper } from 'react-zoom-pan-pinch';
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Link2,
  Pencil,
  Upload,
  ZoomIn,
  ZoomOut,
  RotateCcw,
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
import { resolveSubmissionScore } from '@/lib/progress';
import { getStoragePublicUrl, supabase } from '@/lib/supabase';
import { formatDateTime, newUuidHex } from '@/lib/utils';
import type { SubmissionAnswer, DashboardDataset, EndpointSettings, GradingRevision } from '@/types/domain';

interface SubmissionStudioProps {
  dataset: DashboardDataset;
  endpoints: EndpointSettings;
  selectedSubmissionId: string | null;
  onSelectSubmissionId: (id: string) => void;
  onRefresh: () => Promise<void>;
}

export function SubmissionStudio({
  dataset,
  selectedSubmissionId,
  onSelectSubmissionId,
  onRefresh,
}: SubmissionStudioProps) {
  const [selectedPage, setSelectedPage] = useState(1);
  const [imageMode, setImageMode] = useState<'annotated' | 'warped' | 'raw'>('annotated');
  const [uploadedFile, setUploadedFile] = useState<File | null>(null);
  const [captureExamId, setCaptureExamId] = useState('');
  const [uploadedPreviewUrl, setUploadedPreviewUrl] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [activeQuestionId, setActiveQuestionId] = useState<string | null>(null);

  // Unassigned link state
  const [linkStudentId, setLinkStudentId] = useState('');
  const [linkReason, setLinkReason] = useState('Teacher matched handwritten name on sheet');

  // Teacher correction dialog
  const [corrOpen, setCorrOpen] = useState(false);
  const [corrPoints, setCorrPoints] = useState('');
  const [corrReason, setCorrReason] = useState('');
  const [corrFeedback, setCorrFeedback] = useState('');
  const [reviewBase, setReviewBase] = useState('');
  const [marks, setMarks] = useState<Record<string, string>>({});

  const activeSub = useMemo(
    () =>
      dataset.submissions.find((s) => s.id === selectedSubmissionId) ??
      dataset.submissions[0] ??
      null,
    [dataset.submissions, selectedSubmissionId],
  );

  const unassignedSubs = useMemo(
    () => dataset.submissions.filter((s) => s.identity_status === 'unassigned'),
    [dataset.submissions],
  );

  const studentMap = useMemo(() => new Map(dataset.students.map((s) => [s.id, s])), [dataset.students]);
  const examMap = useMemo(() => new Map(dataset.exams.map((e) => [e.id, e])), [dataset.exams]);
  const revisionById = useMemo(
    () => new Map(dataset.grading_revisions.map((r) => [r.id, r])),
    [dataset.grading_revisions],
  );
  const revisionsBySub = useMemo(() => {
    const map = new Map<string, GradingRevision[]>();
    for (const r of dataset.grading_revisions) {
      const list = map.get(r.submission_ref) ?? [];
      list.push(r);
      map.set(r.submission_ref, list);
    }
    return map;
  }, [dataset.grading_revisions]);

  const resolvedScore = useMemo(
    () => (activeSub ? resolveSubmissionScore(activeSub, revisionById, revisionsBySub) : null),
    [activeSub, revisionById, revisionsBySub],
  );

  const subImages = useMemo(
    () =>
      activeSub ? dataset.submission_images.filter((i) => i.submission_id === activeSub.id) : [],
    [activeSub, dataset.submission_images],
  );

  const originalAnswers = useMemo(
    () =>
      activeSub
        ? dataset.submission_answers
            .filter((a) => a.submission_id === activeSub.id)
            .sort((a, b) => a.question_id.localeCompare(b.question_id, undefined, { numeric: true }))
        : [],
    [activeSub, dataset.submission_answers],
  );

  const activeRevision = activeSub?.active_grading_revision_ref ? revisionById.get(activeSub.active_grading_revision_ref) : undefined;
  const activeAnswers = Array.isArray(activeRevision?.answers_json)
    ? activeRevision.answers_json as (Partial<SubmissionAnswer> & Record<string, unknown>)[] : [];
  const written = activeAnswers.filter(a => typeof a.ocr_text === 'string');
  const hasWritten = written.length > 0;

  const aiGrade = hasWritten && activeRevision?.source === 'automated';
  const refining = aiGrade && activeRevision?.reason === 'AI grade · Checking handwriting';
  const stale = reviewBase !== [activeSub?.id, activeSub?.revision, activeRevision?.id].join('/');
  const invalidMarks = hasWritten && activeAnswers.some(a => {
    const value = marks[String(a.question_id)];
    return !value?.trim() || !Number.isFinite(Number(value)) ||
      Number(value) < 0 || Number(value) > Number(a.max_points);
  });
  const subAnswers = originalAnswers.map<SubmissionAnswer>((original) => {
    const answer = activeAnswers.find((item) => item?.question_id === original.question_id);
    if (!answer) return original;
    return {
      ...original,
      status: answer.status ?? 'reviewed',
      awarded_points: answer.awarded_points ?? original.awarded_points,
      max_points: answer.max_points ?? original.max_points,
      result_json: { ...original.result_json, ...answer },
    };
  });

  const subRevisions = useMemo(
    () =>
      activeSub
        ? [...(revisionsBySub.get(activeSub.id) ?? [])].sort(
            (a, b) => b.revision_number - a.revision_number,
          )
        : [],
    [activeSub, revisionsBySub],
  );

  const imagePages = Array.from(new Set(subImages.map((image) => image.name.match(/^page(\d+)_/)?.[1]).filter(Boolean).map(Number))).sort((a, b) => a - b);
  const currentPage = imagePages.includes(selectedPage) ? selectedPage : imagePages[0] || 1;
  useEffect(() => setSelectedPage(1), [activeSub?.id]);

  const activeImageUrl = useMemo(() => {
    if (uploadedPreviewUrl) return uploadedPreviewUrl;
    const match =
      subImages.find((img) => img.name === `page${currentPage}_${imageMode}`) ??
      subImages.find((img) => img.name === imageMode) ??
      subImages.find((img) => img.name === 'annotated') ??
      subImages[0];
    return match ? getStoragePublicUrl(match.storage_path) : null;
  }, [imageMode, subImages, uploadedPreviewUrl, currentPage]);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: { 'image/jpeg': ['.jpg', '.jpeg'] },
    maxFiles: 1,
    onDrop: (files) => {
      const file = files[0];
      if (!file) return;
      const url = URL.createObjectURL(file);
      setUploadedPreviewUrl(url);
      setUploadedFile(file);
      setStatusMsg(
        `Loaded ${file.name}. Choose its saved exam, then click Grade uploaded JPEG.`,
      );
    },
  });

  useEffect(() => () => { if (uploadedPreviewUrl) URL.revokeObjectURL(uploadedPreviewUrl); }, [uploadedPreviewUrl]);
  const scannableExams = dataset.exams.filter((exam) => exam.template_id !== 'stem-a4-v1' &&
    (exam.template_id !== 'a4-packet-v1' || !dataset.exams.some((other) =>
      other.template_id === exam.template_id && other.assessment_ref === exam.assessment_ref &&
      other.version_number > exam.version_number)));
  const chosenExam = scannableExams.find((exam) => exam.id === captureExamId)?.id
    || scannableExams.find((exam) => exam.id === activeSub?.exam_id)?.id
    || scannableExams[0]?.id || '';
  const handleScanFromPi = async (upload = false) => {
    if (!chosenExam) { setStatusMsg('Choose an exam before scanning.'); return; }
    setBusy(true); setStatusMsg('Waiting for the scanner…');
    try {
      const result = await requestScanner(upload ? 'upload_scan' : 'capture', { exam_id: chosenExam }, upload ? uploadedFile! : undefined);
      const paper = result.paper_status as { complete: boolean; missing_pages: number[] } | undefined;
      const grade = result.grading as { objective_score: number; objective_max_score: number; crops?: { status: string }[] } | undefined;
      setStatusMsg([
        result.cloud_synced ? 'Scan saved and synchronized.' : 'Scan saved on the Pi. Synchronization is queued.',
        paper && !paper.complete && `Waiting for pages ${paper.missing_pages.join(', ')}.`,
        !!grade?.objective_max_score && `Objective score ${grade.objective_score}/${grade.objective_max_score}.`,
        grade?.crops?.some((crop) => crop.status === 'pending_heavy_ai') && 'Written responses saved for AI grading.',
      ].filter(Boolean).join(' '));
      if (typeof result.capture_id === 'string' && result.cloud_synced && paper?.complete !== false) onSelectSubmissionId(result.capture_id);
      setUploadedPreviewUrl(null); setUploadedFile(null);
      await onRefresh();
    } catch (err) { setStatusMsg(err instanceof Error ? err.message : 'Pi scan failed'); }
    finally { setBusy(false); }
  };

  const handleLinkStudent = async () => {
    if (!supabase || !activeSub || !linkStudentId) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const now = new Date().toISOString();
      const exam = examMap.get(activeSub.exam_id);
      const matchingAssign = exam?.assessment_ref
        ? dataset.exam_assignments.find(
            (a) => a.assessment_ref === exam.assessment_ref && a.student_ref === linkStudentId,
          )
        : undefined;

      const { error: linkError } = await supabase.from('student_link_events').insert({
        id: newUuidHex(),
        submission_ref: activeSub.id,
        previous_student_ref: activeSub.student_ref,
        student_ref: linkStudentId,
        method: 'manual_teacher',
        reason: linkReason.trim() || 'Linked via Online Teacher Dashboard',
        created_at: now,
      });

      if (linkError) throw linkError;
      const { error } = await supabase
        .from('submissions')
        .update({
          student_ref: linkStudentId,
          assignment_ref: matchingAssign?.id ?? activeSub.assignment_ref,
          identity_status: 'manual',
          revision: activeSub.revision + 1,
        })
        .eq('id', activeSub.id).eq('revision', activeSub.revision).select('id').single();
      if (error) throw error;

      setStatusMsg('Submission linked to student.');
      await onRefresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : 'Failed to link student');
    } finally {
      setBusy(false);
    }
  };

  const openCorrection = () => {
    if (!resolvedScore) return;
    setCorrPoints(String(resolvedScore.earnedPoints));
    setReviewBase([activeSub?.id, activeSub?.revision, activeRevision?.id].join('/'));
    setMarks(Object.fromEntries(activeAnswers.map(a => [String(a.question_id), String(a.awarded_points)])));
    setCorrReason('');
    setCorrFeedback('');
    setCorrOpen(true);
  };

  const handleSubmitCorrection = async () => {
    if (!supabase || !activeSub || !resolvedScore || !corrReason.trim() || stale || invalidMarks) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const now = new Date().toISOString();
      const nextRevNum =
        subRevisions.length > 0 ? Math.max(...subRevisions.map((r) => r.revision_number)) + 1 : 1;
      const newRevId = newUuidHex();
      const reviewed = hasWritten ? activeAnswers.map(a => ({
        ...a, awarded_points: Number(marks[String(a.question_id)]), needs_review: false, status: 'reviewed',
      })) : [];
      const earned = hasWritten ? reviewed.reduce((sum, a) => sum + a.awarded_points, 0)
        : Math.max(0, Math.min(resolvedScore.maxPoints, Number(corrPoints) || 0));

      const { error: revErr } = await supabase.from('grading_revisions').insert({
        id: newRevId,
        submission_ref: activeSub.id,
        exam_id: activeRevision?.exam_id ?? activeSub.exam_id,
        revision_number: nextRevNum,
        earned_points: earned,
        max_points: resolvedScore.maxPoints,
        answers_json: reviewed,
        feedback_json: { ...(hasWritten ? activeRevision?.feedback_json : {}), ...(corrFeedback.trim() ? { teacher_note: corrFeedback.trim() } : {}) },
        source: 'teacher',
        reason: corrReason.trim(),
        reviewer: 'Teacher Dashboard',
        created_at: now,
        finalized_at: now,
      });
      if (revErr) throw revErr;

      const { error: subErr } = await supabase
        .from('submissions')
        .update({
          active_grading_revision_ref: newRevId,
          grading_status: 'final',
          needs_review: false,
          revision: activeSub.revision + 1,
        })
        .eq('id', activeSub.id).eq('revision', activeSub.revision).select('id').single();
      if (subErr) throw subErr;

      setCorrOpen(false);
      setStatusMsg(`Recorded teacher grading revision #${nextRevNum}.`);
      await onRefresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : 'Failed to save correction');
    } finally {
      setBusy(false);
    }
  };

  const linkedStudent = activeSub?.student_ref ? studentMap.get(activeSub.student_ref) : null;
  const activeExam = activeSub ? examMap.get(activeSub.exam_id) : null;
  const timings = (activeSub?.report_json?.timings as Record<string, unknown> | undefined) ?? activeSub?.report_json ?? {};
  const quality = (activeSub?.report_json?.quality as Record<string, unknown> | undefined) ?? {};

  return (
    <div className="space-y-6">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="w-full sm:w-72">
            <Select
              aria-label="Select submission"
              value={activeSub?.id ?? ''}
              onChange={(e) => {
                setUploadedPreviewUrl(null);
                onSelectSubmissionId(e.target.value);
              }}
            >
              {dataset.submissions.map((s) => {
                const st = s.student_ref ? studentMap.get(s.student_ref) : null;
                return (
                  <option key={s.id} value={s.id}>
                    {st ? `${st.student_code} ${st.name}` : 'Unassigned'} —{' '}
                    {examMap.get(s.exam_id)?.title ?? s.exam_id.slice(0, 8)}
                  </option>
                );
              })}
            </Select>
          </div>
          {unassignedSubs.length > 0 && (
            <Badge variant="warning">
              <AlertTriangle className="h-3 w-3" /> {unassignedSubs.length} Unassigned in Queue
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Select aria-label="Exam to scan" className="w-52" value={chosenExam} onChange={(event) => setCaptureExamId(event.target.value)}><option value="">Choose an exam</option>{scannableExams.map((exam) => <option key={exam.id} value={exam.id}>{exam.title}</option>)}</Select>
          {uploadedFile && <Button size="sm" disabled={busy} onClick={() => void handleScanFromPi(true)}>Grade uploaded JPEG</Button>}
          <Button size="sm" onClick={() => void handleScanFromPi()} disabled={busy}>
            <Camera className="h-4 w-4" /> Scan page
          </Button>
          <div
            {...getRootProps()}
            className={`inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-xs font-medium cursor-pointer ${
              isDragActive
                ? 'border-indigo-500 bg-indigo-50 text-indigo-700'
                : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            <input {...getInputProps()} />
            <Upload className="h-3.5 w-3.5" /> Upload JPEG
          </div>
        </div>
      </div>

      {statusMsg && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2 text-xs text-indigo-800">
          {statusMsg}
        </div>
      )}

      {!activeSub ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-slate-400">
            Select an exam above, then scan a page or upload a JPEG.
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          {/* Left: Zoomable Sheet Viewer */}
          <Card className="lg:col-span-7">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
              <div className="flex gap-1">
                {(['annotated', 'warped', 'raw'] as const).map((mode) => (
                  <Button
                    key={mode}
                    size="sm"
                    variant={!uploadedPreviewUrl && imageMode === mode ? 'default' : 'outline'}
                    onClick={() => {
                      setUploadedPreviewUrl(null);
                      setImageMode(mode);
                    }}
                  >
                    {mode === 'annotated' ? 'Original scan overlay' : mode === 'warped' ? 'Warped A4' : 'Raw'}
                  </Button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                {imagePages.length > 1 && <Select aria-label="Submission page" className="w-28" value={currentPage} onChange={(event) => { setSelectedPage(Number(event.target.value)); setUploadedPreviewUrl(null); }}>{imagePages.map((page) => <option key={page} value={page}>Page {page}</option>)}</Select>}
                <span className="text-xs text-slate-500">{activeExam?.title}</span>
              </div>
            </CardHeader>
            <CardContent>
              {activeImageUrl ? (
                <div className="overflow-hidden rounded-lg border border-slate-200 bg-slate-950">
                  <TransformWrapper>
                    {({ zoomIn, zoomOut, resetTransform }) => (
                      <>
                        <div className="flex items-center justify-end gap-1 border-b border-slate-800 bg-slate-900 px-3 py-1.5">
                          <Button size="sm" variant="ghost" className="text-slate-200" onClick={() => zoomIn()}>
                            <ZoomIn className="h-3.5 w-3.5" />
                          </Button>
                          <Button size="sm" variant="ghost" className="text-slate-200" onClick={() => zoomOut()}>
                            <ZoomOut className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            className="text-slate-200"
                            onClick={() => resetTransform()}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                        <TransformComponent wrapperStyle={{ width: '100%', maxHeight: '620px' }}>
                          <img
                            src={activeImageUrl}
                            alt={`${imageMode} exam sheet`}
                            className="w-full object-contain"
                          />
                        </TransformComponent>
                      </>
                    )}
                  </TransformWrapper>
                </div>
              ) : (
                <div className="flex h-80 items-center justify-center rounded-lg border border-dashed border-slate-300 text-sm text-slate-400">
                  No image synced for this submission yet.
                </div>
              )}
            </CardContent>
          </Card>

          {/* Right: Telemetry, Identity Link, Score Card & Question Breakdown */}
          <div className="space-y-4 lg:col-span-5">
            {/* Telemetry Strip */}
            <div className="flex flex-wrap gap-2">
              <Badge variant="info">
                Latency:{' '}
                {typeof timings.total_ms === 'number' ? `${timings.total_ms.toFixed(0)} ms` : '—'}
              </Badge>
              <Badge variant="outline">
                Sharpness:{' '}
                {typeof quality.sharpness === 'number' ? quality.sharpness.toFixed(1) : '—'}
              </Badge>
              <Badge variant="outline">Mode: {activeSub.camera_mode}</Badge>
            </div>

            {/* Score & Identity Card */}
            <Card>
              <CardHeader className="flex flex-row items-start justify-between gap-2">
                <div>
                  <CardTitle>
                    {linkedStudent ? `${linkedStudent.name} (${linkedStudent.student_code})` : 'Unassigned Sheet'}
                  </CardTitle>
                  <CardDescription>
                    Identity: {activeSub.identity_status} · Grading: {activeSub.grading_status} ·{' '}
                    {formatDateTime(activeSub.created_at)}
                  </CardDescription>
                </div>
                <Button size="sm" variant="outline" onClick={openCorrection}>
                  <Pencil className="h-3.5 w-3.5" /> Correct Score
                </Button>
              </CardHeader>
              <CardContent className="space-y-4">
                {activeSub.grading_status === 'pending_heavy_ai' ? <p role="status">Grading written answers…</p> : resolvedScore && (
                  <div className="flex items-baseline justify-between rounded-lg bg-slate-50 p-3">
                    <span className="text-xs font-medium text-slate-500">{aiGrade ? 'AI grade' : 'Grade'}</span>
                    <span className="text-2xl font-bold text-indigo-600">
                      {resolvedScore.earnedPoints} / {resolvedScore.maxPoints}
                    </span>
                  </div>
                )}

                {refining && <p role="status" className="text-sm text-amber-800">Checking handwriting. The grade will update automatically if the score changes.</p>}
                {written.map(a => (
                  <section key={String(a.question_id)} className="space-y-2 rounded-lg border p-3 text-sm">
                    <strong>{a.question_id} · {a.awarded_points}/{a.max_points}</strong>
                    <p className="text-xs text-slate-500">OCR confidence {Math.round(Number(a.ocr_confidence) * 100)}%</p>
                    <p className="whitespace-pre-wrap break-words">{String(a.ocr_text || 'No text detected')}</p>
                    <p>{String(a.feedback ?? '')}</p>
                    <details><summary>Reference answer</summary>
                      {String((a.reference as {model_answer?: string})?.model_answer ?? '')}
                    </details>
                  </section>
                ))}
                {/* Link / Reassign Student */}
                <div className="space-y-2 rounded-lg border border-slate-200 p-3">
                  <div className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
                    <Link2 className="h-3.5 w-3.5" /> Link / Reassign Student
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <Select value={linkStudentId} onChange={(e) => setLinkStudentId(e.target.value)}>
                      <option value="">Choose student...</option>
                      {dataset.students
                        .filter((s) => !s.archived)
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.student_code} — {s.name}
                          </option>
                        ))}
                    </Select>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!linkStudentId || busy}
                      onClick={() => void handleLinkStudent()}
                    >
                      Link Sheet
                    </Button>
                  </div>
                  <Input
                    value={linkReason}
                    onChange={(e) => setLinkReason(e.target.value)}
                    placeholder="Reason for linking"
                    className="text-xs"
                  />
                </div>
              </CardContent>
            </Card>

            {/* Question Breakdown */}
            <Card>
              <CardHeader>
                <CardTitle>Question Breakdown ({subAnswers.length})</CardTitle>
              </CardHeader>
              <CardContent className="max-h-72 overflow-y-auto space-y-2">
                {subAnswers.map((ans) => {
                  const isCorrect =
                    ans.status === 'correct' ||
                    (ans.max_points > 0 && ans.awarded_points >= ans.max_points);
                  const isPartial = !isCorrect && ans.awarded_points > 0;
                  return (
                    <div
                      key={ans.question_id}
                      onClick={() => setActiveQuestionId(ans.question_id)}
                      className={`rounded-lg border p-2.5 text-xs cursor-pointer ${
                        activeQuestionId === ans.question_id
                          ? 'border-indigo-500 bg-indigo-50/40'
                          : 'border-slate-200'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold">{ans.question_id}</span>
                        <Badge
                          variant={isCorrect ? 'success' : isPartial ? 'warning' : 'danger'}
                        >
                          {ans.awarded_points}/{ans.max_points} pts ({ans.status})
                        </Badge>
                      </div>
                      {typeof ans.result_json?.feedback === 'string' && (
                        <p className="mt-1 text-slate-600">{ans.result_json.feedback}</p>
                      )}
                      {typeof ans.result_json?.transcription === 'string' && (
                        <p className="mt-1 text-slate-600">
                          OCR: &ldquo;{ans.result_json.transcription}&rdquo;
                        </p>
                      )}
                    </div>
                  );
                })}
              </CardContent>
            </Card>

            {/* Grading Revision History */}
            <Card>
              <CardHeader>
                <CardTitle>Grading Revision History ({subRevisions.length})</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {subRevisions.map((rev) => (
                  <div
                    key={rev.id}
                    className="flex items-center justify-between rounded border border-slate-200 p-2"
                  >
                    <div>
                      <div className="font-medium">
                        Rev #{rev.revision_number} ({rev.source})
                        {activeSub.active_grading_revision_ref === rev.id && (
                          <CheckCircle2 className="ml-1 inline h-3.5 w-3.5 text-emerald-600" />
                        )}
                      </div>
                      <div className="text-slate-500">{rev.reason ?? 'Automated grading'}</div>
                    </div>
                    <span className="font-semibold">
                      {rev.earned_points}/{rev.max_points}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>
          </div>
        </div>
      )}

      {/* Teacher Correction Dialog */}
      <Dialog open={corrOpen} onOpenChange={setCorrOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Correct score</DialogTitle>
            <DialogDescription>
              Appends a new grading revision while preserving the original automated result and
              audit history. Reason is required.
            </DialogDescription>
          </DialogHeader>
          <div className="max-h-[65vh] space-y-3 overflow-y-auto">
            {stale && <p role="alert">This submission changed. Close and reopen the correction.</p>}
            {hasWritten ? activeAnswers.map(a => (
              <label className="block text-sm" key={String(a.question_id)}>
                {a.question_id} · out of {a.max_points} {a.ocr_text ? '· ' + String(a.ocr_text) : ''}
                <Input type="number" step="any" min={0} max={a.max_points}
                  value={marks[String(a.question_id)] ?? ''}
                  onChange={e => setMarks({...marks, [String(a.question_id)]: e.target.value})} />
              </label>
            )) : <div>
              <label className="text-xs font-medium text-slate-700">
                Updated Earned Points (Max {resolvedScore?.maxPoints ?? 10})
              </label>
              <Input
                type="number"
                step="0.5"
                value={corrPoints}
                onChange={(e) => setCorrPoints(e.target.value)}
              />
            </div>}
            <div>
              <label className="text-xs font-medium text-slate-700">Correction reason *</label>
              <Input
                value={corrReason}
                onChange={(e) => setCorrReason(e.target.value)}
                placeholder="e.g. Erasure smudge misread as double mark on Q4"
              />
            </div>
            <div>
              <label className="text-xs font-medium text-slate-700">
                Feedback Note (optional)
              </label>
              <Textarea
                value={corrFeedback}
                onChange={(e) => setCorrFeedback(e.target.value)}
                placeholder="Constructive feedback for student scorecard"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setCorrOpen(false)}>
                Cancel
              </Button>
              <Button
                disabled={!corrReason.trim() || busy || invalidMarks || stale}
                onClick={() => void handleSubmitCorrection()}
              >
                Save Revision
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
