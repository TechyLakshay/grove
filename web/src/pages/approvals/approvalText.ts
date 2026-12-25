// Words in a tool name or summary that tell us what "Approve & ..." should say.
const VERBS: [RegExp, string][] = [
  [/^Let trigger #/, 'allow this'],
  [/\b(send|reply|forward)/i, 'send'],
  [/\b(delete|trash|remove|cancel)/i, 'delete'],
  [/\b(add|create|book|schedule|new)/i, 'add'],
  [/\b(edit|update|change|move|rename|append)/i, 'save'],
  [/\b(buy|pay|order|purchase)/i, 'buy'],
];

/** The word after "Approve &", guessed from what the action does. */
export function actionVerb(text: string): string {
  const match = VERBS.find(([pattern]) => pattern.test(text.replace(/_/g, ' ')));
  return match ? match[1] : 'continue';
}
