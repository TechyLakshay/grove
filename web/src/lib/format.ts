// Turning server times into short, friendly words. All pure functions, easy to test.

const MINUTE_MS = 60_000;
const HOUR_MINUTES = 60;
const DAY_MS = 24 * 60 * MINUTE_MS;
const MORNING_ENDS = 12;
const AFTERNOON_ENDS = 17;
const LOCALE = 'en-GB';

/** "11:00" in the browser's time zone. */
export function formatClock(iso: string): string {
  return new Date(iso).toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
}

/** "Tuesday, 15 December". */
export function formatLongDate(date: Date): string {
  return date.toLocaleDateString(LOCALE, { weekday: 'long', day: 'numeric', month: 'long' });
}

/** "15 Dec". */
export function formatShortDate(iso: string): string {
  return new Date(iso).toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' });
}

/** The local calendar day as YYYY-MM-DD, to compare with a to-do's due_on. */
export function localDayKey(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

/** "Today, 12:45", "Yesterday, 18:40", "Tomorrow, 08:00" or "13 Dec, 21:12". */
export function formatWhen(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  const dayDifference = Math.round(
    (startOfDay(date).getTime() - startOfDay(now).getTime()) / DAY_MS,
  );
  const dayWords: Record<number, string> = { [-1]: 'Yesterday', 0: 'Today', 1: 'Tomorrow' };
  const day = dayWords[dayDifference] ?? formatShortDate(iso);
  return `${day}, ${formatClock(iso)}`;
}

/** "in 1 h 48 min", "in 5 min", "2 min ago", "3 h ago". */
export function formatRelative(iso: string, now: Date = new Date()): string {
  const minutes = Math.round((new Date(iso).getTime() - now.getTime()) / MINUTE_MS);
  const size = Math.abs(minutes);
  if (size < 1) return 'now';
  const hours = Math.floor(size / HOUR_MINUTES);
  const rest = size % HOUR_MINUTES;
  let span = `${size} min`;
  if (hours > 0) span = rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
  return minutes > 0 ? `in ${span}` : `${span} ago`;
}

/** "Good morning", "Good afternoon" or "Good evening". */
export function greeting(now: Date): string {
  const hour = now.getHours();
  if (hour < MORNING_ENDS) return 'Good morning';
  if (hour < AFTERNOON_ENDS) return 'Good afternoon';
  return 'Good evening';
}

/** "1 to-do" / "3 to-dos". */
export function plural(count: number, word: string, pluralWord = `${word}s`): string {
  return `${count} ${count === 1 ? word : pluralWord}`;
}

/** First letter upper case: "tomorrow 5 PM" becomes "Tomorrow 5 PM". */
export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "gmail_send_email" becomes "Gmail send email". */
export function readableName(name: string): string {
  return capitalize(name.replace(/[_.-]+/g, ' ').trim());
}

/** The first line of a longer text, for one-line lists. */
export function firstLine(text: string): string {
  return text.split('\n').find((line) => line.trim() !== '') ?? text;
}

function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}
