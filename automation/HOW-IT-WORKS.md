# How the kiosk events update themselves

This guide is for parish staff. No programming is needed.

## What happens on its own

- **Every morning around 6:15 a.m.**, a "bulletin bot" on GitHub checks DiscoverMass for this week's bulletin:
  https://discovermass.com/church/our-lady-of-guadalupe-helotes-tx/
- **When there is a new bulletin**, the bot reads it one page at a time with a free AI service (Cloudflare Workers AI, with OpenRouter's free models as a backup). If some pages can't be read because the free models are busy, it publishes what it found and tries the whole bulletin again the next morning. It adds new events, updates changed ones, writes the Spanish versions, cuts out the flyer pictures, and copies the links from the QR codes.
- **Past events disappear on their own** at the time they end. This happens in the web page itself, so it keeps working even if the bot stops.
- The **kiosk screen refreshes itself** when an event ends and every morning at 7:45, after the bot has run. It only does this when nobody has touched the screen for 2 minutes and the internet is working.
- Both the kiosk homepage and the Events page (https://commsolg.github.io/olg-kiosk/events/) use the same list, `events.js`.

## Where to look

- **See what the bot did:** open `automation/last-run.md` in the repository. The bot rewrites it after every run with the events it added, updated and removed, or the problem it hit. (The same summary is on the Actions tab → **Bulletin bot** → a run.)
- **If something goes wrong**, GitHub emails the account that owns the repository (comms@olghelotes.org). Nothing on the kiosk breaks: it keeps showing the current events.

## Common tasks

**Run the bot right now** (for example, the bulletin came out late):
Actions tab → **Bulletin bot** → **Run workflow** → **Run workflow**.
To read the same bulletin again after fixing something, tick "Read the current bulletin again".

**Fix a typo or remove an event by hand:**
1. Open `events.js` in the repository and click the pencil icon (Edit).
2. English is at the top (`window.OLG_EVENTS`), Spanish is below (`window.OLG_EVENT_ES`).
3. Change the text between the quotes. Keep the quotes and commas exactly as they are.
4. To remove an event, delete it from both lists, from its `{` to its `},`.
5. Click **Commit changes**. The site updates in about a minute.

**Add an event by hand:** copy an existing event in both lists, change the text, and upload its flyer picture to the repository (Add file → Upload files). Put the picture's file name in `"image"`. Set `"endsAt"` to when it should disappear, for example `"2026-12-20T22:00:00-06:00"` (use `-06:00` from November to March and `-05:00` from March to November). For a weekly event with no end, use `"endsAt": null` and `"recurring": true`.

**Use your own photo for an event:** upload a JPG, PNG or WEBP to the `photos` folder, named with a word or two from the event's title (for example `posada.jpg` for "Christmas Posada"). The bot uses it on the kiosk and Events page from its next run. Delete the photo to go back to the bulletin picture.

**Pictures the bot makes:** if the bulletin has a flyer or a photo for an event, the bot uses that. If an event is only text, it makes a simple green parish title card with the event's name and date, in English and Spanish.

**Hide an event for good:** add it to `automation/hidden-events.json` (its id and title, like the entries already there) and remove it from `events.js`. The bot will never add it back, even if the bulletin keeps mentioning it. Hide lists that ChatGPT writes into `events.js` are copied into that file automatically.

**The bot reads the next bulletin over your changes.** If the bulletin still describes the event, the bot will update it again from the bulletin. Weekly events (like Thursday Adoration) are removed if no bulletin has mentioned them for 5 weeks.

## Accounts and costs

| What | Where | Account |
|---|---|---|
| Website and bot | github.com/commsolg/olg-kiosk | comms@olghelotes.org |
| AI (free, main) | dash.cloudflare.com → AI → Workers AI | comms@olghelotes.org |
| AI (free, backup) | openrouter.ai | comms@olghelotes.org or the commsolg GitHub sign-in |

- **Everything is free.** GitHub runs the bot at no cost. Cloudflare's free plan includes 10,000 AI "neurons" a day; one bulletin uses about 3,000–5,000. OpenRouter's free models are the backup if Cloudflare fails. Neither account has a card on it.
- The keys are saved on GitHub under **Settings → Secrets and variables → Actions**: `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` and `OPENROUTER_API_KEY`.
- To replace the Cloudflare token: sign in at dash.cloudflare.com → **AI** → **Workers AI** → **Use REST API** → **Create a Workers AI API Token**, then paste it into the `CLOUDFLARE_API_TOKEN` secret. The Account ID is on that same page.
- To replace the OpenRouter key: openrouter.ai → **Keys** → **Create Key**, then paste it into `OPENROUTER_API_KEY`.
- AI models come and go. If `automation/last-run.md` says no model worked for several days, a helper can update the model lists near the top of `call_cloudflare` / `call_openrouter` in `automation/update_events.py`.
- Other AI services also work: a `GEMINI_API_KEY` secret (free from aistudio.google.com/apikey) or an `ANTHROPIC_API_KEY` secret (paid Claude). The bot tries Cloudflare, then Gemini, then OpenRouter, then Claude.

## If the bot ever has to be turned off

Actions tab → **Bulletin bot** → "…" menu → **Disable workflow**. Then update events by hand as described above. GitHub also pauses scheduled bots in a repository with no changes for 60 days; if that happens, click **Enable workflow** on the same page.

## For a technical helper

- Bot: `automation/update_events.py` (Python). Workflow: `.github/workflows/bulletin-bot.yml`. Run report: `automation/last-run.md`.
- Past-event hiding and kiosk refresh: `automation/events_runtime.js`, which the bot copies to the end of `events.js`.
- Last bulletin read: `automation/state.json`. Delete its contents (leave `{}`) to make the bot read the current bulletin again.
- Test without the AI or the internet:
  `python automation/update_events.py --pdf bulletin.pdf --bulletin-date 2026-12-13 --fake-response answer.json`

## Which AI it uses

The bot uses the first AI key it finds among these GitHub secrets: `GEMINI_API_KEY` (Google Gemini, free, from aistudio.google.com/apikey signed in as comms@olghelotes.org; AI Studio is turned on for the Communications group in the parish Google Admin console), then `OPENROUTER_API_KEY` (free backup). With Gemini it reads the whole bulletin in one go, in about a minute.
