import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PaperWorkspace } from './PaperWorkspace';
import { readScannerStatus, requestScanner } from '@/lib/scanner';
import { EMPTY_DATASET } from '@/lib/supabase';

vi.mock('@/lib/scanner', () => ({
  readScannerStatus: vi.fn(),
  scannerIsOnline: (status: unknown) => Boolean(status),
  requestScanner: vi.fn(),
}));

vi.mock('@/lib/supabase', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/supabase')>()),
  supabase: null,
  getStoragePublicUrl: (path: string) => `https://storage.example/${path}`,
}));

it('exports a class in complete student packets and retains distinct downloads after refresh', async () => {
  const examId = 'a'.repeat(32);
  const students = Array.from({ length: 18 }, (_, index) => ({
    id: index.toString(16).padStart(32, '0'),
    student_code: String(index),
    name: `Test student ${index}`,
    email: null,
    archived: index === 17,
    created_at: '',
    updated_at: '',
    revision: 1,
  }));
  const exam = {
    id: examId,
    title: 'Hybrid assessment',
    template_id: 'a4-packet-v1',
    template_json: { page_count: 3 },
    answer_key_json: {},
    created_at: '',
    assessment_ref: 'assessment',
    version_number: 1,
    active_questions_json: [],
  };
  const dataset = { ...EMPTY_DATASET, exams: [exam], students };
  vi.mocked(readScannerStatus).mockResolvedValue({
    scanner_id: 'scanner',
    updated_at: new Date().toISOString(),
    camera_available: false,
    sync: { total_pending: 0, open_conflicts: 0, last_sync_at: null, last_error: null },
    paper_attempts: [],
  });
  vi.mocked(requestScanner)
    .mockResolvedValueOnce({ storage_path: `papers/${examId}/batch-one.pdf`, pages: 48 })
    .mockResolvedValueOnce({ storage_path: `papers/${examId}/batch-two.pdf`, pages: 3 });
  const onRefresh = vi.fn().mockResolvedValue(undefined);
  const { rerender } = render(<PaperWorkspace dataset={dataset} onRefresh={onRefresh} />);
  await screen.findByText('Scanner connected');
  fireEvent.click(screen.getByRole('button', { name: 'Select all students' }));
  expect(screen.getByText('17 selected · 51 pages across 2 PDFs')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Generate student PDFs' }));
  await screen.findByText('2 PDFs ready for 17 students. Download below.');

  expect(vi.mocked(requestScanner).mock.calls.map(([operation, payload]) => [operation, payload])).toEqual([
    ['export_pdf', { exam_id: examId, student_refs: students.slice(0, 16).map(({ id }) => id) }],
    ['export_pdf', { exam_id: examId, student_refs: [students[16].id] }],
  ]);
  rerender(<PaperWorkspace dataset={{ ...dataset, exams: [{ ...exam }] }} onRefresh={onRefresh} />);
  const links = screen.getAllByRole('link', { name: /Download PDF/ });
  expect(links).toHaveLength(2);
  expect(new Set(links.map((link) => link.getAttribute('href'))).size).toBe(2);

  const nextExam = { ...exam, id: 'b'.repeat(32), title: 'New hybrid assessment' };
  vi.mocked(requestScanner).mockResolvedValueOnce({ id: nextExam.id, cloud_synced: false });
  fireEvent.click(screen.getByText('Create exam'));
  fireEvent.change(screen.getByLabelText('Exam title'), { target: { value: 'New hybrid assessment' } });
  fireEvent.click(screen.getByText('+ True or false'));
  fireEvent.click(screen.getByText('+ Short answer'));
  fireEvent.click(screen.getByText('+ Essay'));
  fireEvent.change(screen.getByLabelText('Total grade'), {target:{value:'20'}});
  screen.getAllByLabelText('Model answer').forEach((input,i) => {
    fireEvent.change(input, {target:{value:'Reference '+i}});
  });
  screen.getAllByLabelText('Question').forEach((input, i) => {
    fireEvent.change(input, { target: { value: 'Question ' + i } });
  });
  fireEvent.change(screen.getByLabelText('Correct answer'), { target: { value: 'T' } });
  screen.getAllByText('+ Add criterion').forEach(button=>fireEvent.click(button));
  screen.getAllByLabelText('Expected idea').forEach((input,i)=>{
    fireEvent.change(input, {target:{value:'Expected '+i}});
  });
  fireEvent.change(screen.getAllByLabelText('Weight')[1],{target:{value:'2'}});
  fireEvent.click(screen.getByRole('button', { name: 'Save new exam' }));
  await screen.findByText('Paper saved on the Pi. It will appear here once synchronized.');
  expect(requestScanner).toHaveBeenLastCalledWith(
    'prepare_paper',
    expect.objectContaining({
      total_grade: 20,
      written_questions: [
        expect.objectContaining({ kind: 'short_answer', model_answer:'Reference 0',criteria:[{description:'Expected 0',weight:1}] }),
        expect.objectContaining({ kind: 'essay', model_answer:'Reference 1',criteria:[{description:'Expected 1',weight:2}] }),
      ],
    }),
    undefined,
    expect.any(Function),
  );
  expect(screen.getByLabelText('Saved paper')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Generate student PDFs' })).toBeDisabled();
  rerender(<PaperWorkspace dataset={{ ...dataset, exams: [nextExam, exam] }} onRefresh={onRefresh} />);
  expect(screen.getByLabelText('Saved paper')).toHaveValue(nextExam.id);
});
