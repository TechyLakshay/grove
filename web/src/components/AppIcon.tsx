import {
  Calendar,
  FileText,
  GitPullRequest,
  Globe,
  ListChecks,
  Mail,
  MessageSquare,
  Sparkles,
  type LucideIcon,
} from 'lucide-react';

// The first pattern found in an app's name decides its icon.
const APP_ICONS: [RegExp, LucideIcon][] = [
  [/mail/i, Mail],
  [/calendar/i, Calendar],
  [/doc|drive/i, FileText],
  [/github/i, GitPullRequest],
  [/slack/i, MessageSquare],
  [/browser|web/i, Globe],
  [/to-?do/i, ListChecks],
];

/** The small square icon of an app, e.g. an envelope for Gmail. */
export function AppIcon({ app }: { app: string }) {
  const Icon = APP_ICONS.find(([pattern]) => pattern.test(app))?.[1] ?? Sparkles;
  return (
    <span className="app-icon" aria-hidden="true">
      <Icon size={16} strokeWidth={1.7} />
    </span>
  );
}
