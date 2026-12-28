// Turns the server's connectors into the apps the owner knows: one Google login is three apps.
import type { Connector } from '../../api/types';
import { readableName } from '../../lib/format';

/** One thing to do before an app works; a command gets a copy button. */
export type SetupStep = { text: string; command?: string };

export type ConnectedApp = {
  name: string;
  about: string;
  state: Connector['state'];
  reads: string[];
  asks: string[];
  setup: SetupStep[];
};

type KnownApp = { connector: string; name: string; toolPrefix: string; about: string };

const KNOWN_APPS: KnownApp[] = [
  {
    connector: 'google',
    name: 'Gmail',
    toolPrefix: 'gmail_',
    about: 'Read, draft and send mail',
  },
  {
    connector: 'google',
    name: 'Google Calendar',
    toolPrefix: 'calendar_',
    about: 'See and change your events',
  },
  {
    connector: 'google',
    name: 'Google Docs',
    toolPrefix: 'docs_',
    about: 'Read and write documents',
  },
  {
    connector: 'github',
    name: 'GitHub',
    toolPrefix: '',
    about: 'Repos, issues and pull requests',
  },
  { connector: 'notion', name: 'Notion', toolPrefix: '', about: 'Your pages and databases' },
  { connector: 'slack', name: 'Slack', toolPrefix: '', about: 'Read, search and send messages' },
  {
    connector: 'calculator',
    name: 'Calculator',
    toolPrefix: '',
    about: 'Exact maths: percentages, totals, bills',
  },
];

const RESTART: SetupStep = { text: 'Restart Grove and the worker.' };

/** The step that switches a connector on in the config file. */
function switchOn(connector: string): SetupStep {
  return { text: `In config/connectors.yaml, set "enabled: true" under ${connector}.` };
}

// How to connect, per connector. Keys are typed into .env on the computer, never into this page.
const SETUP: Record<string, SetupStep[]> = {
  google: [
    { text: 'First time only: get your Google key file (docs/google-setup.md shows how).' },
    { text: 'Sign in to Google in the Grove folder:', command: 'uv run grove-google-login' },
    switchOn('google'),
    RESTART,
  ],
  github: [
    { text: 'Create a GitHub access token (docs/remote-connectors.md shows how).' },
    { text: 'Put it in the .env file as GITHUB_TOKEN.' },
    switchOn('github'),
    RESTART,
  ],
  notion: [
    { text: 'Sign in to Notion in the Grove folder:', command: 'uv run grove-connect notion' },
    switchOn('notion'),
    RESTART,
  ],
  slack: [
    { text: 'Create your Slack app and get its token (docs/slack-setup.md shows how).' },
    { text: 'Put it in the .env file as SLACK_USER_TOKEN.' },
    switchOn('slack'),
    RESTART,
  ],
};

/** Every app Grove can use; a connector Grove does not know yet is shown as one app. */
export function appsFrom(connectors: Connector[]): ConnectedApp[] {
  const apps = connectors.flatMap((connector) => {
    const known = KNOWN_APPS.filter((app) => app.connector === connector.name);
    const fallback: KnownApp = {
      connector: connector.name,
      name: readableName(connector.name),
      toolPrefix: '',
      about: connector.description,
    };
    return (known.length > 0 ? known : [fallback]).map((app) => toConnectedApp(app, connector));
  });
  // The owner's own apps come first; the calculator is only a helper.
  return apps.sort((a, b) => Number(a.name === 'Calculator') - Number(b.name === 'Calculator'));
}

function toConnectedApp(app: KnownApp, connector: Connector): ConnectedApp {
  const tools = connector.tools.filter((tool) => tool.name.startsWith(app.toolPrefix));
  const names = (readOnly: boolean) =>
    tools
      .filter((tool) => tool.read_only === readOnly)
      .map((tool) => readableName(tool.name.slice(app.toolPrefix.length)));
  return {
    name: app.name,
    about: app.about,
    state: connector.state,
    reads: names(true),
    asks: names(false),
    setup: SETUP[connector.name] ?? [switchOn(connector.name), RESTART],
  };
}
