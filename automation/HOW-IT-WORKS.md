# How the kiosk events update themselves

This guide is for parish staff. No programming is needed.

## What happens on its own

- **Every morning around 6:15 a.m.**, a "bulletin bot" on GitHub checks DiscoverMass for this week's bulletin:
  https://discovermass.com/church/our-lady-of-guadalupe-helotes-tx/
- **When there is a new bulletin**, the bot reads it one page at a time with a free AI service (OpenRouter's free models). If some pages can't be read because the free models are busy, it publishes what it found and tries the whole bulletin again the next morning. It adds new events, updates changed ones, writes the Spanish versions, cuts out the flyer pictures, and copies the links from the QR codes.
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

**The bot reads the next bulletin over your changes.** If the bulletin still describes the event, the bot will update it again from the bulletin. Weekly events (like Thursday Adoration) are removed if no bulletin has mentioned them for 5 weeks.

## Accounts and costs

| What | Where | Account |
|---|---|---|
| Website and bot | github.com/commsolg/olg-kiosk | comms@olghelotes.org |
| AI key (free) | openrouter.ai | signed in with the commsolg GitHub account |

- **Everything is free.** GitHub runs the bot at no cost. The AI uses OpenRouter's free models: no card, no phone. The free limit is 50 AI requests a day, and the bot uses about 2 a week.
- The key is saved on GitHub under **Settings → Secrets and variables → Actions → `OPENROUTER_API_KEY`**. To replace it: go to openrouter.ai, sign in with GitHub as commsolg, open **Keys**, create a new key, and paste it there.
- Free models come and go. The bot has a list of free picture-reading models and automatically tries the next one if a model fails. If `automation/last-run.md` says none of them worked for several days, a helper can update the list at the top of `call_openrouter` in `automation/update_events.py` with current free vision models from https://openrouter.ai/models?max_price=0, or set the `AI_MODEL` variable (Settings → Secrets and variables → Actions → **Variables**) to a comma-separated list.
- Other AI services also work: a `GEMINI_API_KEY` secret (free from aistudio.google.com/apikey) or an `ANTHROPIC_API_KEY` secret (paid Claude, usually the best results). Only keep one AI secret at a time.

## If the bot ever has to be turned off

Actions tab → **Bulletin bot** → "…" menu → **Disable workflow**. Then update events by hand as described above. GitHub also pauses scheduled bots in a repository with no changes for 60 days; if that happens, click **Enable workflow** on the same page.

## For a technical helper

- Bot: `automation/update_events.py` (Python). Workflow: `.github/workflows/bulletin-bot.yml`. Run report: `automation/last-run.md`.
- Past-event hiding and kiosk refresh: `automation/events_runtime.js`, which the bot copies to the end of `events.js`.
- Last bulletin read: `automation/state.json`. Delete its contents (leave `{}`) to make the bot read the current bulletin again.
- Test without the AI or the internet:
  `python automation/update_events.py --pdf bulletin.pdf --bulletin-date 2026-12-13 --fake-response answer.json`
