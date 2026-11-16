import { useMemo, useState } from 'react';
import { BookOpen, Lock, Printer, RefreshCw, Save, Users } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input, Select, Textarea } from '@/components/ui/input';
import { supabase } from '@/lib/supabase';
import { formatDateTime, newUuidHex } from '@/lib/utils';
import type { DashboardDataset, EndpointSettings } from '@/types/domain';

interface ExamsPageProps {
  dataset: DashboardDataset;
  endpoints: EndpointSettings;
  onRefresh: () => Promise<void>;
}

export function ExamsPage({ dataset, endpoints, onRefresh }: ExamsPageProps) {
  const [selectedAssessmentId, setSelectedAssessmentId] = useState<string>(
    () => dataset.assessments[0]?.id ?? '',
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  // Create Assessment form
  const [newTitle, setNewTitle] = useState('');
  const [newSubjectId, setNewSubjectId] = useState(() => dataset.subjects[0]?.id ?? '');
  const [newDueAt, setNewDueAt] = useState('');

  // Objective Key Builder (Q1..Q5 MCQ + Q6..Q10 T/F)
  const [mcqKeys, setMcqKeys] = useState<Record<string, string>>({
    Q1: 'B',
    Q2: 'C',
    Q3: 'A',
    Q4: 'D',
    Q5: 'B',
  });
  const [tfKeys, setTfKeys] = useState<Record<string, string>>({
    Q6: 'T',
    Q7: 'F',
    Q8: 'T',
    Q9: 'T',
    Q10: 'F',
  });

  // Essay Rubric Builder
  const [essayModelAnswer, setEssayModelAnswer] = useState(
    'Cellular respiration converts glucose and oxygen into ATP, carbon dioxide, and water through glycolysis, the Krebs cycle, and oxidative phosphorylation.',
  );
  const [essayKeywords, setEssayKeywords] = useState('glucose, ATP, glycolysis, Krebs cycle, oxygen');
  const [semWeightPct, setSemWeightPct] = useState(60);
  const [feedbackTemplate, setFeedbackTemplate] = useState(
    'Include all metabolic stages and energy carrier outputs for full credit.',
  );

  // Cohort assignment
  const [assignClassId, setAssignClassId] = useState(() => dataset.classes[0]?.id ?? '');
  const [assignMaxPoints, setAssignMaxPoints] = useState('10');

  const activeAssessment = useMemo(
    () =>
      dataset.assessments.find((a) => a.id === selectedAssessmentId) ??
      dataset.assessments[0] ??
      null,
    [dataset.assessments, selectedAssessmentId],
  );

  const examVersions = useMemo(
    () =>
      activeAssessment
        ? dataset.exams
            .filter((e) => e.assessment_ref === activeAssessment.id)
            .sort((a, b) => b.version_number - a.version_number)
        : [],
    [activeAssessment, dataset.exams],
  );

  const latestExam = examVersions[0] ?? null;

  const handleCreateAssessment = async () => {
    if (!supabase || !newTitle.trim()) return;
    setBusy(true);
    setMessage(null);
    try {
      const now = new Date().toISOString();
      const assessmentId = newUuidHex();
      const examId = newUuidHex();

      await supabase.from('assessments').insert({
        id: assessmentId,
        title: newTitle.trim(),
        subject_ref: newSubjectId || null,
        due_at: newDueAt ? new Date(newDueAt).toISOString() : null,
        closed_at: null,
        archived: false,
        created_at: now,
        updated_at: now,
        revision: 1,
        points_exam_id: null,
      });

      const answerKey = {
        ...mcqKeys,
        ...tfKeys,
        essay_rubric: {
          model_answer: essayModelAnswer,
          keywords: essayKeywords
            .split(',')
            .map((k) => k.trim())
            .filter(Boolean),
          semantic_weight: semWeightPct / 100,
          keyword_weight: (100 - semWeightPct) / 100,
          feedback_template: feedbackTemplate,
        },
      };

      await supabase.from('exams').insert({
        id: examId,
        title: newTitle.trim(),
        template_id: 'stem-a4-v1',
        template_json: { page_width: 1654, page_height: 2339 },
        answer_key_json: answerKey,
        created_at: now,
        assessment_ref: assessmentId,
        version_number: 1,
        active_questions_json: Object.keys({ ...mcqKeys, ...tfKeys }),
      });

      await supabase
        .from('assessments')
        .update({ points_exam_id: examId, updated_at: now, revision: 2 })
        .eq('id', assessmentId);

      setSelectedAssessmentId(assessmentId);
      setNewTitle('');
      setMessage('Created logical assessment + Exam Version 1.');
      await onRefresh();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Failed to create assessment');
    } finally {
      setBusy(false);
    }
  };

  const handleAssignClass = async () => {
    if (!supabase || !activeAssessment || !assignClassId) return;
    setBusy(true);
    setMessage(null);
    try {
      const now = new Date().toISOString();
      const maxPts = Math.max(1, Number(assignMaxPoints) || 10);
      const enrolledStudentIds = dataset.enrollments
        .filter((e) => e.class_ref === assignClassId && !e.left_at)
        .map((e) => e.student_ref);

      let created = 0;
      for (const sid of enrolledStudentIds) {
        const exists = dataset.exam_assignments.some(
          (a) => a.assessment_ref === activeAssessment.id && a.student_ref === sid,
        );
        if (exists) continue;
        const assignId = newUuidHex();
        await supabase.from('exam_assignments').insert({
          id: assignId,
          assessment_ref: activeAssessment.id,
          student_ref: sid,
          assigned_at: now,
          max_points: maxPts,
          withdrawn_at: null,
          withdrawal_reason: null,
          origin: 'class',
          revision: 1,
        });
        await supabase.from('exam_assignment_classes').insert({
          assignment_ref: assignId,
          class_ref: assignClassId,
        });
        created += 1;
      }
      setMessage(`Assigned ${created} new student(s) from selected class.`);
      await onRefresh();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Assignment failed');
    } finally {
      setBusy(false);
    }
  };

  const handleCloseAssessment = async () => {
    if (!supabase || !activeAssessment) return;
    setBusy(true);
    try {
      const now = new Date().toISOString();
      await supabase
        .from('assessments')
        .update({
          closed_at: activeAssessment.closed_at ? null : now,
          updated_at: now,
          revision: activeAssessment.revision + 1,
        })
        .eq('id', activeAssessment.id);
      await onRefresh();
    } finally {
      setBusy(false);
    }
  };

  const handleSaveNewVersionAndRegrade = async () => {
    if (!supabase || !activeAssessment) return;
    setBusy(true);
    setMessage(null);
    try {
      const now = new Date().toISOString();
      const nextVer = (latestExam?.version_number ?? 0) + 1;
      const newExamId = newUuidHex();
      const answerKey = {
        ...mcqKeys,
        ...tfKeys,
        essay_rubric: {
          model_answer: essayModelAnswer,
          keywords: essayKeywords
            .split(',')
            .map((k) => k.trim())
            .filter(Boolean),
          semantic_weight: semWeightPct / 100,
          keyword_weight: (100 - semWeightPct) / 100,
          feedback_template: feedbackTemplate,
        },
      };

      await supabase.from('exams').insert({
        id: newExamId,
        title: `${activeAssessment.title} (v${nextVer})`,
        template_id: latestExam?.template_id ?? 'stem-a4-v1',
        template_json: latestExam?.template_json ?? { page_width: 1654, page_height: 2339 },
        answer_key_json: answerKey,
        created_at: now,
        assessment_ref: activeAssessment.id,
        version_number: nextVer,
        active_questions_json: Object.keys({ ...mcqKeys, ...tfKeys }),
      });

      let regraded = 0;
      if (endpoints.backendUrl) {
        const examIds = new Set(examVersions.map((e) => e.id));
        const subs = dataset.submissions.filter((s) => examIds.has(s.exam_id));
        const base = endpoints.backendUrl.replace(/\/+$/, '');
        for (const sub of subs) {
          const res = await fetch(`${base}/regrade/${sub.id}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ exam_id: newExamId, answer_key: answerKey }),
          }).catch(() => null);
          if (res?.ok) regraded += 1;
        }
      }

      setMessage(
        endpoints.backendUrl
          ? `Saved Exam v${nextVer} and triggered Heavy AI regrade for ${regraded} submission(s).`
          : `Saved immutable Exam v${nextVer}. Connect Heavy AI Backend URL to run automated essay regrading.`,
      );
      await onRefresh();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Save & Re-grade failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Printable exam papers</CardTitle>
          <CardDescription>
            Prepare real questions, download personalized multi-page A4 PDFs, and grade bubble
            answers on your scanner. Every page includes student and exam identification.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {endpoints.edgeUrl ? (
            <a className="font-medium text-indigo-700 underline" href={`${endpoints.edgeUrl.replace(/\/+$/, '')}/exam-papers`} target="_blank" rel="noreferrer">
              Open exam preparation &amp; PDF downloads
            </a>
          ) : (
            <p className="text-sm text-slate-600">Set the Edge URL in dashboard settings to prepare exam papers.</p>
          )}
          <p className="mt-2 text-xs text-slate-500">
            Opens your scanner workspace. This browser must be able to reach the configured
            scanner; preparation uses its saved exams and roster. Completed grades can sync when
            cloud synchronization is configured on the scanner.
          </p>
        </CardContent>
      </Card>
      {message && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2 text-xs text-indigo-800">
          {message}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Assessment list + New Assessment */}
        <div className="space-y-6 lg:col-span-4 no-print">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <BookOpen className="h-4 w-4 text-indigo-600" /> Logical Assessments
              </CardTitle>
              <CardDescription>Select an assessment to edit keys, rubrics, or cohorts</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {dataset.assessments.map((a) => (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => setSelectedAssessmentId(a.id)}
                  className={`w-full rounded-lg border p-3 text-left transition-colors cursor-pointer ${
                    activeAssessment?.id === a.id
                      ? 'border-indigo-500 bg-indigo-50/50'
                      : 'border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  <div className="font-medium text-sm text-slate-900">{a.title}</div>
                  <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
                    <span>Due: {a.due_at ? formatDateTime(a.due_at) : 'No due date'}</span>
                    {a.closed_at && <Badge variant="danger">Closed</Badge>}
                  </div>
                </button>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Create New Assessment</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Input
                placeholder="Assessment title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
              />
              <Select value={newSubjectId} onChange={(e) => setNewSubjectId(e.target.value)}>
                <option value="">No subject</option>
                {dataset.subjects.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
              <Input
                type="datetime-local"
                value={newDueAt}
                onChange={(e) => setNewDueAt(e.target.value)}
              />
              <Button className="w-full" onClick={() => void handleCreateAssessment()} disabled={busy}>
                <Save className="h-4 w-4" /> Create Assessment
              </Button>
            </CardContent>
          </Card>
        </div>

        {/* Right: Key, Rubric & Cohort Assignment */}
        <div className="space-y-6 lg:col-span-8">
          {activeAssessment && (
            <>
              <Card className="no-print">
                <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
                  <div>
                    <CardTitle>{activeAssessment.title}</CardTitle>
                    <CardDescription>
                      Versions: {examVersions.length} · Assigned students:{' '}
                      {
                        dataset.exam_assignments.filter(
                          (a) => a.assessment_ref === activeAssessment.id && !a.withdrawn_at,
                        ).length
                      }
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => void handleCloseAssessment()}>
                      <Lock className="h-3.5 w-3.5" />
                      {activeAssessment.closed_at ? 'Reopen' : 'Close Exam'}
                    </Button>
                    <Button variant="outline" size="sm" disabled={!endpoints.edgeUrl} onClick={() => window.open(`${endpoints.edgeUrl.replace(/\/+$/, '')}/exam-papers`, '_blank', 'noopener,noreferrer')}>
                      <Printer className="h-3.5 w-3.5" /> Prepare Exam PDF
                    </Button>
                    <Button size="sm" onClick={() => void handleSaveNewVersionAndRegrade()} disabled={busy}>
                      <RefreshCw className="h-3.5 w-3.5" /> Save &amp; Re-Grade All
                    </Button>
                  </div>
                </CardHeader>
                <CardContent className="space-y-6">
                  {/* Cohort Assignment */}
                  <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                    <Users className="h-4 w-4 text-slate-500" />
                    <div className="w-48">
                      <Select value={assignClassId} onChange={(e) => setAssignClassId(e.target.value)}>
                        {dataset.classes.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))}
                      </Select>
                    </div>
                    <div className="w-28">
                      <Input
                        type="number"
                        min={1}
                        value={assignMaxPoints}
                        onChange={(e) => setAssignMaxPoints(e.target.value)}
                        placeholder="Max pts"
                      />
                    </div>
                    <Button size="sm" variant="secondary" onClick={() => void handleAssignClass()}>
                      Assign Class Cohort
                    </Button>
                  </div>

                  {/* Objective Answer Key Builder */}
                  <div className="space-y-3">
                    <h4 className="text-sm font-semibold text-slate-900">
                      Objective Answer Key Builder (MCQ &amp; True/False)
                    </h4>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {Object.entries(mcqKeys).map(([q, ans]) => (
                        <div
                          key={q}
                          className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2"
                        >
                          <span className="font-mono text-xs font-semibold">{q}</span>
                          <div className="flex gap-1">
                            {['A', 'B', 'C', 'D'].map((opt) => (
                              <button
                                key={opt}
                                type="button"
                                onClick={() => setMcqKeys((prev) => ({ ...prev, [q]: opt }))}
                                className={`h-7 w-7 rounded text-xs font-semibold cursor-pointer ${
                                  ans === opt
                                    ? 'bg-indigo-600 text-white'
                                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                                }`}
                              >
                                {opt}
                              </button>
                            ))}
                          </div>
                        </div>
                      ))}
                      {Object.entries(tfKeys).map(([q, ans]) => (
                        <div
                          key={q}
                          className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2"
                        >
                          <span className="font-mono text-xs font-semibold">{q}</span>
                          <div className="flex gap-1">
                            {['T', 'F'].map((opt) => (
                              <button
                                key={opt}
                                type="button"
                                onClick={() => setTfKeys((prev) => ({ ...prev, [q]: opt }))}
                                className={`h-7 w-10 rounded text-xs font-semibold cursor-pointer ${
                                  ans === opt
                                    ? 'bg-indigo-600 text-white'
                                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                                }`}
                              >
                                {opt}
                              </button>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Essay Rubric Builder */}
                  <div className="space-y-3">
                    <h4 className="text-sm font-semibold text-slate-900">
                      Short-Answer &amp; Essay Rubric Builder
                    </h4>
                    <div>
                      <label className="text-xs font-medium text-slate-600">
                        Model Reference Answer (T_ref)
                      </label>
                      <Textarea
                        value={essayModelAnswer}
                        onChange={(e) => setEssayModelAnswer(e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="text-xs font-medium text-slate-600">
                        Required Concept Keywords (RapidFuzz ≥85% matching, comma-separated)
                      </label>
                      <Input
                        value={essayKeywords}
                        onChange={(e) => setEssayKeywords(e.target.value)}
                      />
                    </div>
                    <div>
                      <div className="flex justify-between text-xs font-medium text-slate-600">
                        <span>Semantic Weight (DeBERTa): {semWeightPct}%</span>
                        <span>Keyword Weight (RapidFuzz): {100 - semWeightPct}%</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={semWeightPct}
                        onChange={(e) => setSemWeightPct(Number(e.target.value))}
                        className="w-full accent-indigo-600"
                      />
                    </div>
                    <div>
                      <label className="text-xs font-medium text-slate-600">Feedback Template</label>
                      <Input
                        value={feedbackTemplate}
                        onChange={(e) => setFeedbackTemplate(e.target.value)}
                      />
                    </div>
                  </div>
                </CardContent>
              </Card>

            </>
          )}
        </div>
      </div>
    </div>
  );
}
