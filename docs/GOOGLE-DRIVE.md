# Add files from Google Drive

With a Google Cloud project set up, the documents panel shows **Add from
Google Drive** under the drop zone. The user picks files in Google's own
picker, and they are added to the shelf like any upload.

## How it works

Everything Google-side happens in the browser:

1. When the user reaches for the button, the page loads Google's sign-in
   library and picker. Nothing is fetched from Google before that.
2. Google asks the user, the first time, to let this app see **the files they
   pick** (the `drive.file` scope). That scope reaches no other file in their
   Drive, and Google classes it as non-sensitive.
3. The user picks files. Google Docs, Sheets and Slides are converted to Word,
   Excel and PowerPoint; other files download as they are. A file over the
   account's size limit is skipped before it is downloaded.
4. Each file goes to `/ingest/upload`, with the same quotas, type checks and
   shelves as a file dropped in by hand.

The server stores no Google credentials and never talks to Google. The browser
holds a token for about an hour, in memory only. The three settings below are
public by design: the browser receives them.

## Set it up

You need a Google account and about ten minutes, in the
[Google Cloud console](https://console.cloud.google.com/).

1. **Create a project**, or pick one. Its **project number** (on the
   dashboard, or IAM & Admin → Settings) is `GRAPHRAG_DRIVE_APP_ID`.
2. **Enable two APIs** (APIs & Services → Library): **Google Picker API** and
   **Google Drive API**.
3. **Set up the consent screen** (Google Auth platform):
   - *Branding*: the app name and support email users will see.
   - *Audience*: **External**. While the app is in *Testing*, only the test
     users you list can sign in; choose **Publish app** to open it to
     everyone.
   - *Data access*: add the scope `.../auth/drive.file`.
4. **Create the OAuth client** (Google Auth platform → Clients → Create
   client): type **Web application**. Under **Authorized JavaScript origins**
   add your site exactly, such as `https://www.example.com` (and
   `http://localhost:5173` for development). No redirect URI is needed. Its
   **client ID** is `GRAPHRAG_DRIVE_CLIENT_ID`.
5. **Create an API key** (APIs & Services → Credentials → Create credentials →
   API key), then restrict it:
   - *API restrictions*: **Google Picker API** only.
   - *Website restrictions*: your site, such as `https://www.example.com/*`,
     **and `https://docs.google.com/*`**. Without the second one the picker
     says "The API developer key is invalid".

   The key is `GRAPHRAG_DRIVE_API_KEY`.
6. **Put the three in the server's `.env`**, each alone on its line:

   ```bash
   GRAPHRAG_DRIVE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
   GRAPHRAG_DRIVE_API_KEY=AIza...
   GRAPHRAG_DRIVE_APP_ID=1234567890
   ```

   Then restart the API (`docker compose up -d api`). Set all three, or the
   button stays hidden.

Because `drive.file` is non-sensitive, publishing the app needs only Google's
basic checks: no security assessment.

## Check it

- `GET /api/ingest/drive-picker`, signed in, answers 200 with the three values
  and `max_file_mb`. A 404 means at least one setting is missing.
- **"The API developer key is invalid"**: the key's website restrictions lack
  your site or `https://docs.google.com/*`, or the Picker API isn't enabled.
- **A Google error page about the origin** (`origin_mismatch`): the OAuth
  client's JavaScript origins must match the address bar exactly, with no
  trailing slash or path.
- **"Access blocked: app has not completed verification"**: the app is still
  in Testing and the user isn't a test user. Add them, or publish the app.
- **Nothing happens on click**: the browser blocked the sign-in window. The
  panel says so; allow pop-ups for the site.

## Limits

- Google converts files of up to 10 MB of exported content. A bigger Doc,
  Sheet or Slides file must be downloaded from Drive and uploaded instead.
- Google formats other than Docs, Sheets and Slides (Forms, Drawings, Sites)
  can't be added.
- The picker lists only the file types this app reads.

## References

- [Google Picker API overview](https://developers.google.com/workspace/drive/picker/guides/overview)
- [Picker for web apps](https://developers.google.com/workspace/drive/picker/guides/web-picker)
- [Choose Drive API scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
- [Download and export files](https://developers.google.com/workspace/drive/api/guides/manage-downloads)
