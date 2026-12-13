# Connect Google to Grove

This connects **your Google Calendar** to Grove: it reads your events freely, and adds,
moves or cancels events on your main calendar only after you tap ✅ in Telegram. It takes about 10 minutes and
you only do it once. Gmail, Drive and Sheets will use the same project later; you will just
log in again to allow them.

Grove never sees your Google password: you log in on Google's own page, and Google gives
Grove a token. The token is saved encrypted in `grove_data/connectors/`, which is never
committed. You can remove Grove's access any time at
<https://myaccount.google.com/permissions>.

> Google moves buttons around now and then. If a name below differs slightly, look for the
> closest match; the steps stay the same.

---

## 1. Create a Google Cloud project (free)

1. Open <https://console.cloud.google.com/> and sign in with the Google account whose
   calendar Grove should read.
2. Top bar → project picker → **New project**. Name it `Grove`, then **Create**, and make
   sure it is selected.

## 2. Turn on the Calendar API

1. Menu → **APIs & Services** → **Library**.
2. Search **Google Calendar API** → open it → **Enable**.

## 3. Set up the login screen (Google Auth Platform)

1. Menu → **Google Auth Platform** (older consoles: **APIs & Services → OAuth consent
   screen**) → **Get started**.
2. **App information:** app name `Grove`, support email = your email.
3. **Audience:** choose **External**.
4. **Contact information:** your email. Agree to the policy → **Create**.
5. Open **Audience** → under **Test users** → **Add users** → add your own Gmail address.

## 4. Create the OAuth client and download it

1. **Google Auth Platform** → **Clients** → **Create client**.
2. Application type: **Desktop app**. Name: `Grove`. → **Create**.
3. Click **Download JSON** (on the client's page if the pop-up closed).
4. Save that file as:

   ```
   grove_data/connectors/google_client_secret.json
   ```

   (Create the `connectors` folder if it does not exist. Never commit this file:
   `grove_data/` is git-ignored.)

## 5. Log in once

```powershell
uv run grove-google-login
```

- The first time, it prints a line like `CONNECTOR_SECRET_KEY=...`. Paste that line into your
  `.env` file and run the command again. (This key encrypts the token. If you lose it, just
  log in again.)
- A Google page opens in your browser. Choose your account. You may see **"Google hasn't
  verified this app"**: that is normal for your own personal app. Click **Continue**.
- Allow both permissions: **see your calendars** and **view and edit events on all your
  calendars**. (Grove still asks you ✅/❌ before every change.)
- The terminal says **Google is connected**.

## 6. Switch the connector on

In `config/connectors.yaml`, set `enabled: true` under `google`, then restart:

```powershell
uv run grove
uv run grove-worker
```

The log shows `connector_connected connector=google`. Ask Grove on Telegram:

- "What's on my calendar tomorrow?"
- "Am I free on Friday at 5 PM?"
- "When is my dentist appointment?"

---

## Already connected before calendar changes were added?

If you logged in when Grove could only read the calendar, Grove replies that it may only read
it so far. Run `uv run grove-google-login` once more and allow the new "edit events"
permission; then restart `uv run grove` and `uv run grove-worker`.

## The 7-day login limit (and how to remove it)

While the app's **Publishing status** is **Testing**, Google ends the login after **7 days**.
Grove then replies that the Google login has expired, and you run `uv run grove-google-login`
again.

To stop that: **Google Auth Platform → Audience → Publish app → Confirm**. For your own
personal use no review is needed; you will just keep seeing the "hasn't verified this app"
screen when logging in. (Only you can log in: it is your project.)

## Running Grove on a server

The login opens a browser, so do step 5 on your PC. Then copy
`grove_data/connectors/google_token.enc` to the same place on the server, and put the same
`CONNECTOR_SECRET_KEY` in the server's `.env`.

## Something went wrong?

| Grove says | Fix |
|---|---|
| "Google is not connected yet" | Do step 5. |
| "The Google login has expired or was removed" | Run `uv run grove-google-login` again (see the 7-day limit above). |
| "CONNECTOR_SECRET_KEY is not set" / log shows `connector_failed` for google | Add the key to `.env` (step 5) and restart Grove. |
| "Google Calendar said no: …" | Check the Calendar API is enabled (step 2) for the selected project. |
| Login page says "access blocked" / "not a test user" | Add your Gmail address under Audience → Test users (step 3.5). |
