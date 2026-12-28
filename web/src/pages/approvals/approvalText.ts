import type { ActionCard } from '../../api/types';

// Words in an action's title that tell us what "Approve & ..." should say.
const VERBS: [RegExp, string][] = [
  [/^Let trigger #/, 'allow this'],
  [/\bmerge/i, 'merge'],
  [/\b(send|reply|forward)/i, 'send'],
  [/\b(delete|trash|remove|cancel)/i, 'delete'],
  [/\b(create|open)/i, 'create'],
  [/\b(add|book|schedule|new)/i, 'add'],
  [/\b(save|edit|update|change|move|rename|append)/i, 'save'],
  [/\b(buy|pay|order|purchase)/i, 'buy'],
];

/** The word after "Approve &", guessed from what the action does. */
export function actionVerb(text: string): string {
  const match = VERBS.find(([pattern]) => pattern.test(text.replace(/_/g, ' ')));
  return match ? match[1] : 'continue';
}

/** The one line that tells similar actions apart, e.g. "priya@example.com · Demo". */
export function cardNote(card: ActionCard): string {
  if (card.text !== null) return card.text.split('\n')[0];
  return card.fields
    .filter((field) => !field.is_long)
    .slice(0, 2)
    .map((field) => field.value)
    .join(' · ');
}
