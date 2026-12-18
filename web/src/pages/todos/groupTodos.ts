import type { Todo } from '../../api/types';

export type TodoGroupName = 'overdue' | 'today' | 'upcoming' | 'no date';

export type TodoGroup = { name: TodoGroupName; todos: Todo[] };

const GROUP_ORDER: TodoGroupName[] = ['overdue', 'today', 'upcoming', 'no date'];

/** Which group one open to-do belongs in, given today's date as YYYY-MM-DD. */
export function groupOf(todo: Todo, todayKey: string): TodoGroupName {
  if (todo.overdue) return 'overdue';
  if (todo.due_on === null) return 'no date';
  if (todo.due_on < todayKey) return 'overdue';
  if (todo.due_on === todayKey) return 'today';
  return 'upcoming';
}

/** Splits open to-dos into overdue / today / upcoming / no date, leaving out empty groups. */
export function groupTodos(todos: Todo[], todayKey: string): TodoGroup[] {
  const groups = GROUP_ORDER.map((name) => ({
    name,
    todos: todos.filter((todo) => groupOf(todo, todayKey) === name),
  }));
  for (const group of groups) {
    // Soonest first inside a group; YYYY-MM-DD strings sort like dates.
    group.todos.sort((a, b) => (a.due_on ?? '').localeCompare(b.due_on ?? ''));
  }
  return groups.filter((group) => group.todos.length > 0);
}
