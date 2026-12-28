// How many to-dos were finished lately. Pure functions, easy to test.
import type { Todo } from '../api/types';
import { localDayKey } from './format';

const WEEK_DAYS = 7;

/** Finished to-dos for each of the last 7 days, oldest first; the last number is today. */
export function donePerDay(closed: Todo[], now: Date): number[] {
  const finishedDays = closed
    .filter((todo) => todo.status === 'done' && todo.closed_at !== null)
    .map((todo) => localDayKey(new Date(todo.closed_at as string)));
  return Array.from({ length: WEEK_DAYS }, (_, index) => {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    day.setDate(day.getDate() - (WEEK_DAYS - 1 - index));
    return finishedDays.filter((key) => key === localDayKey(day)).length;
  });
}

/** The share of to-dos that are finished, from 0 to 100; 0 when there are none. */
export function donePercent(done: number, open: number): number {
  const all = done + open;
  return all === 0 ? 0 : Math.round((done / all) * 100);
}
