# Grove web app

The browser front end for Grove, the self-hosted personal AI agent. It is a React + Vite +
TypeScript single-page app that talks only to Grove's own API (`grove/api/`) on the same origin:
chat with streaming replies, approvals, to-dos, schedules, activity, memories, connectors and
settings.

## Run it

```bash
cd web
npm install
npm run dev        # http://localhost:5173
```

Start Grove's server first (`uv run grove` in the repo root). In development Vite forwards
`/api` to `http://127.0.0.1:8000`, so the browser sees one origin. Set a password once with
`uv run grove-web-password`.

```bash
npm run build      # type-checks, then writes the static site to web/dist
npm run lint       # ESLint
npm run typecheck  # TypeScript only
npm test           # Vitest
npm run format     # Prettier
```

## Layout

- `src/api/` – the API types, the one `fetch` client, and the Server-Sent Events reader.
- `src/app/` – routes, the signed-in shell (icon rail + side panel), theme and shared data.
- `src/components/` – the mascot, safe Markdown, chips, loading and error states.
- `src/pages/<page>/` – one folder per page.
- `src/styles/theme.css` – every colour as a CSS variable, light and dark.

## Safety

- Messages, emails, documents and tool summaries are untrusted. They are shown as text, or as
  Markdown with raw HTML switched off. Markdown images are never loaded (only their alt text is
  shown), and links open in a new tab with `rel="noopener noreferrer"`.
- No `dangerouslySetInnerHTML`, `innerHTML`, `eval` or `rehype-raw` (ESLint blocks them).
- No secrets in the front end. The session lives only in an HttpOnly cookie that JavaScript
  never sees. `localStorage` holds the light/dark theme and nothing else.
- Every changing request (POST, PUT, DELETE) sends the `X-Grove-Request: 1` header, which the
  server checks against cross-site request forgery.
- No inline scripts and no requests to other origins: fonts are bundled from
  `@fontsource`, and there are no CDNs or analytics. This fits the server's strict
  Content-Security-Policy (`script-src 'self'`).

## Credits

The look takes ideas from [OpenDots](https://github.com/CopilotKit/OpenDots) (MIT licence, see
`LICENSE.opendots`), with Grove's own name, orb, mascots and colours.
