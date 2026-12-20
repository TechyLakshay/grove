import { describe, expect, it } from 'vitest';
import type { Todo } from '../../api/types';
import { groupTodos } from './groupTodos';

function todo(id: number, dueOn: string | null, overdue = false): Todo {
  return {
    id,
    title: `To-do ${id}`,
    notes: null,
    status: 'open',
    due_label: dueOn,
    due_on: dueOn,
    overdue,
    created_at: '2026-12-01T09:00:00+00:00',
    closed_at: null,
  };
}

describe('groupTodos', () => {
  it('splits to-dos into overdue, today, upcoming and no date', () => {
    const groups = groupTodos(
      [
        todo(1, null),
        todo(2, '2026-12-20'),
        todo(3, '2026-12-15'),
        todo(4, '2026-12-13'),
        todo(5, '2026-12-15', true),
      ],
      '2026-12-15',
    );
    expect(groups.map((group) => [group.name, group.todos.map((item) => item.id)])).toEqual([
      ['overdue', [4, 5]],
      ['today', [3]],
      ['upcoming', [2]],
      ['no date', [1]],
    ]);
  });

  it('leaves out empty groups', () => {
    expect(groupTodos([todo(1, null)], '2026-12-15').map((group) => group.name)).toEqual([
      'no date',
    ]);
  });
});
