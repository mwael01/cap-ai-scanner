import { expect, it } from 'vitest';
import { mountPaperEditor } from './paper-editor';

it('round trips imported questions, choices, answers and layout settings', () => {
  const host = document.createElement('div');
  const read = mountPaperEditor(host);
  const paper = {
    title: 'Cells', questions_per_page: 2,
    questions: [
      { kind: 'mcq', prompt: 'Select one', choices: ['A', 'B', 'C', 'D'], points: 2, answer: 'C' },
      { kind: 'true_false', prompt: 'Check the statement', choices: ['Yes', 'No'], points: 1, answer: 'F' },
    ],
    total_grade: 25,
    written_questions: [{ kind: 'essay', prompt: 'Explain', points: 3, model_answer:'A complete explanation' }],
  };
  host.querySelector<HTMLTextAreaElement>('[aria-label="Paper definition"]')!.value = JSON.stringify(paper);
  host.querySelector<HTMLButtonElement>('[data-apply]')!.click();
  expect(read()).toEqual(paper);
  host.querySelector<HTMLButtonElement>('fieldset [data-remove]')!.click();
  expect(read().questions).toEqual(paper.questions.slice(1));
});

it('does not silently save a blank paper or discard pending JSON changes', () => {
  const host = document.createElement('div');
  const read = mountPaperEditor(host);
  expect(read).toThrow('objective question');
  const raw = host.querySelector<HTMLTextAreaElement>('[aria-label="Paper definition"]')!;
  raw.value = '{';
  raw.dispatchEvent(new Event('input', { bubbles: true }));
  expect(read).toThrow('Apply your JSON');
});
