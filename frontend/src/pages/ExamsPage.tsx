import { useMemo, useState } from 'react';
import { Lock, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Select } from '@/components/ui/input';
import { supabase } from '@/lib/supabase';
import { PaperWorkspace } from '@/components/PaperWorkspace';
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

  const [assignClassId, setAssignClassId] = useState('');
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

  const handleAssignClass = async () => {
    if (!supabase || !activeAssessment || !assignClassId) return;
    setBusy(true);
    setMessage(null);
    try {
      const now = new Date().toISOString();
      const maxPts = latestExam?.active_questions_json.reduce<number>(
        (total, question) => total + Number((question as { max_points?: number }).max_points),
        0,
      );
      if (!maxPts || !Number.isFinite(maxPts)) throw new Error('Select an assessment with valid saved questions.');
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
        }).throwOnError();
        await supabase.from('exam_assignment_classes').insert({
          assignment_ref: assignId,
          class_ref: assignClassId,
        }).throwOnError();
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
        .eq('id', activeAssessment.id).eq('revision', activeAssessment.revision).select('id').single().throwOnError();
      await onRefresh();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not update assessment');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <PaperWorkspace dataset={dataset} onRefresh={onRefresh} />
      {endpoints.edgeUrl && <a href={`${endpoints.edgeUrl.replace(/\/+$/, '')}/exam-papers`}>Open direct scanner workspace</a>}
      <Card>
        <CardHeader><CardTitle>Assessment assignments</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <Select aria-label="Assessment" value={activeAssessment?.id ?? ''} onChange={(e) => setSelectedAssessmentId(e.target.value)}>
            {dataset.assessments.map((a) => <option key={a.id} value={a.id}>{a.title}</option>)}
          </Select>
          {activeAssessment && <>
            <p>{activeAssessment.due_at ? `Due ${formatDateTime(activeAssessment.due_at)}` : 'No due date'}</p>
            <div className="flex flex-wrap gap-2">
              <Select aria-label="Class" value={assignClassId} onChange={(e) => setAssignClassId(e.target.value)}>
                <option value="">Choose a class</option>
                {dataset.classes.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </Select>
              <Button disabled={busy || !assignClassId} onClick={() => void handleAssignClass()}><Users /> Assign class</Button>
              <Button disabled={busy} variant="outline" onClick={() => void handleCloseAssessment()}><Lock /> {activeAssessment.closed_at ? 'Reopen' : 'Close exam'}</Button>
            </div>
          </>}
          {message && <p role="status">{message}</p>}
        </CardContent>
      </Card>
    </div>
  );
}
