import { Calculator, Globe, ListChecks, Plug, Sparkles, type LucideIcon } from 'lucide-react';
import { appLogo } from './appLogos';

// Apps without a logo of their own: the first pattern found in the name decides the icon.
const APP_ICONS: [RegExp, LucideIcon][] = [
  [/browser|web/i, Globe],
  [/to-?do/i, ListChecks],
  [/calculator/i, Calculator],
  [/^grove|schedule/i, Sparkles],
];

/** The small square icon of an app: its own logo when Grove has it. */
export function AppIcon({ app }: { app: string }) {
  const Icon = APP_ICONS.find(([pattern]) => pattern.test(app))?.[1] ?? Plug;
  return (
    <span className="app-icon" aria-hidden="true">
      {appLogo(app) ?? <Icon size={16} strokeWidth={1.7} />}
    </span>
  );
}
