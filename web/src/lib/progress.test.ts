import { expect, it } from 'vitest';
import type { Todo } from '../api/types';
import { donePercent, donePerDay } from './progress';

function closedTodo(status: Todo['status'], closedAt: Date): Todo {
  const closed_at = closedAt.toISOString();
  return { id: 1, title: 'Test', notes: null, status, due_label: null, due_on: null, overdue: false, created_at: closed_at, closed_at }; // prettier-ignore
}

it('counts finished to-dos per day, without dropped or older ones', () => {
  const now = new Date(2026, 11, 28, 18);
  const counts = donePerDay(
    [
      closedTodo('done', new Date(2026, 11, 28, 9)),
      closedTodo('done', new Date(2026, 11, 28, 10)),
      closedTodo('dropped', new Date(2026, 11, 28, 11)),
      closedTodo('done', new Date(2026, 11, 22, 9)),
      closedTodo('done', new Date(2026, 11, 21, 9)),
    ],
    now,
  );
  expect(counts).toEqual([1, 0, 0, 0, 0, 0, 2]);
});

it('gives the finished share, and 0 when there is nothing', () => {
  expect(donePercent(3, 1)).toBe(75);
  expect(donePercent(0, 0)).toBe(0);
});
