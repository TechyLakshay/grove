# Grove

Grove is your personal AI assistant. It runs on your own computer, remembers your life, and helps you stay organised by tracking your tasks, reminders, calendar, and connected apps.

## What it does

- Manages your to-dos and reminders
- Reads and writes to your Google Calendar
- Sends and reads Gmail
- Interacts with GitHub (issues, commits, PRs)
- Runs headless browser automation (Obscura)
- Remembers your habits, goals, and preferences

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/TechyLakshay/grove.git
cd grove
```

### 2. Install dependencies

```bash
npm install
```

### 3. Configure environment

Copy `.env.example` to `.env` and fill in your values:

```env
GOOGLE_CLIENT_ID=your-google-client-id
GOOGLE_CLIENT_SECRET=your-google-client-secret
GITHUB_TOKEN=your-github-personal-access-token
GROVE_SECRET=your-session-secret
```

### 4. Connect your apps easily 

- **Google**: Authorise Calendar and Gmail access via OAuth.
- **GitHub**: Add a personal access token with repo access.

### 5. Run Grove

```bash
npm start
```

Grove will start on your local machine and begin managing your calendar, to-dos, and connected services.

## License

MIT
