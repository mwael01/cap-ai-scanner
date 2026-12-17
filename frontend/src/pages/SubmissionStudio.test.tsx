import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { EMPTY_DATASET } from '@/lib/supabase';
import type { DashboardDataset } from '@/types/domain';
import { SubmissionStudio } from './SubmissionStudio';

const db = vi.hoisted(() => ({
  insert: vi.fn().mockResolvedValue({ error: null }),
  update: vi.fn().mockReturnThis(),
  eq: vi.fn().mockReturnThis(),
  select: vi.fn().mockReturnThis(),
  single: vi.fn().mockResolvedValue({ error: null }),
}));
vi.mock('@/lib/supabase', async (original) => ({
  ...(await original<typeof import('@/lib/supabase')>()),
  supabase: { from: () => db },
}));

it('requires a reason and saves corrected marks as a separate final revision', async () => {
  const draft = {
    id: 'draft', submission_ref: 'scan', exam_id: 'paper', source: 'automated',
    revision_number: 2, earned_points: 1.25, max_points: 4, finalized_at: '2026-12-17T00:00:03Z',
    answers_json: [{ question_id: 'q1', awarded_points: 1.25, max_points: 4,
      ocr_text: 'sample answer', ocr_confidence: 0.9, feedback: 'Review this' }],
  };
  const dataset = {
    ...EMPTY_DATASET, grading_revisions: [draft],
    submissions: [{ id: 'scan', exam_id: 'paper', revision: 3, grading_status: 'final',
      active_grading_revision_ref: 'draft', created_at: '2026-12-17T00:00:00Z' }],
  } as unknown as DashboardDataset;
  const refresh = vi.fn().mockResolvedValue(undefined);
  render(<SubmissionStudio dataset={dataset} endpoints={{edgeUrl:'',backendUrl:''}}
    selectedSubmissionId="scan" onSelectSubmissionId={vi.fn()} onRefresh={refresh} />);
  expect(screen.getByText('AI grade')).toBeInTheDocument();
  expect(screen.queryByText(/awaiting approval/i)).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:'Correct Score'}));
  const save = screen.getByRole('button', {name:'Save Revision'});
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByPlaceholderText(/Erasure/), {target:{value:'Checked original'}});
  const score = screen.getByRole('spinbutton');
  fireEvent.change(score, {target:{value:'5'}});
  expect(save).toBeDisabled();
  fireEvent.change(score, {target:{value:'2.75'}});
  fireEvent.click(save);
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  expect(db.insert).toHaveBeenCalledWith(expect.objectContaining({
    revision_number: 3, source: 'teacher', earned_points: 2.75, finalized_at: expect.any(String),
    answers_json: [expect.objectContaining({awarded_points:2.75,ocr_text:'sample answer'})],
  }));
  expect(db.eq).toHaveBeenCalledWith('revision',3);
  expect(db.update).toHaveBeenCalledWith(expect.objectContaining({grading_status:'final',revision:4}));
  expect(draft.answers_json[0].awarded_points).toBe(1.25);
});
