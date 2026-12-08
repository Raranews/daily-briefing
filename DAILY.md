# Daily Briefing: morning update steps

Work in this folder (`~/Documents/daily-briefing`). Do these steps in order.

## 1. Fetch today's material
```bash
python3 update.py fetch
```
This saves headlines and the YouTube videos to `data/fetched.json`, and prints
which videos still need a summary. Only full-length videos (at least 15
minutes) are used, so short clips, Shorts and upcoming streams are left out.
- Every channel: each full-length video that aired in the last 24 hours
  (marked "New" on the site). If a channel has fewer than 3, it is topped up
  with its most recent older full-length episodes, shown with their date, so
  every channel shows at least 3. All of them are marked `[FROM TRANSCRIPT, 5 paragraphs]` in the
  list (see 2a).

If it reports that a channel has fewer videos than expected, mention that in
the final report.

## 2a. Videos marked FROM TRANSCRIPT (all seven YouTube channels)
For each of these, read the transcript in the built-in browser
(the `mcp__Claude_Browser__*` tools):
1. Open `https://www.youtube.com/watch?v=VIDEO_ID` (with `preview_start` for
   the first one, then `navigate` in the same tab). Use one tab, in the
   foreground, one video at a time: background tabs don't load YouTube's page
   fully and the transcript button is missing.
2. Run this with the javascript tool. It pauses the video, opens the
   "Show transcript" panel and returns the transcript text:
   ```js
   const sleep = ms => new Promise(r => setTimeout(r, ms));
   await sleep(4000);
   const vid = document.querySelector('video'); if (vid) vid.pause();
   const exp = document.querySelector('#description-inline-expander #expand, tp-yt-paper-button#expand'); if (exp) exp.click();
   await sleep(1500);
   const btn = [...document.querySelectorAll('button')].find(b => /Show transcript/i.test(b.innerText || b.getAttribute('aria-label') || ''));
   if (btn) btn.click();
   let segs = [];
   for (let i = 0; i < 20 && segs.length === 0; i++) { await sleep(700); segs = [...document.querySelectorAll('transcript-segment-view-model span')]; }
   segs.map(e => e.textContent.trim()).filter(Boolean).join(' ').replace(/\[(music|applause)\]/gi,'').replace(/\s+/g,' ')
   ```
3. Write a **five-paragraph** summary that reads like a newspaper article:
   - Paragraph 1 is the lede: who spoke, when, and their main argument.
   - Paragraphs 2–5 each cover one main topic of the conversation, in order
     of importance, with the guest's key claims attributed to them.
   - Skip the show's opening monologue, advertisements and sign-off.
   - The transcript is auto-generated, so names are often misspelled
     ("Npalitano", "Mir Shammer"). Use the correct spellings.
4. Save it with `"headline"` set to the video's original YouTube title,
   exactly as in `data/fetched.json`, and `"basis": "transcript"`.

If the browser isn't available or the transcript won't load, write the summary
from the description as in step 2, set `"basis": "description"`, and say so in
the final report.

## 2. Write summaries for the other new videos
For each video it lists, add an entry to `data/summaries.json`, keyed by the
video id:

```json
"VIDEO_ID": {
  "headline": "A clear, neutral headline (max ~90 characters)",
  "summary": "Paragraph one.\n\nParagraph two.\n\nParagraph three.",
  "basis": "description"
}
```

Sources you may use, from best to weakest:
1. The video's transcript, if one is saved in `data/transcripts/VIDEO_ID.txt`.
   If you used it, set `"basis": "transcript"`.
2. The video's own title and description in `data/fetched.json`.
3. The channel's own official companion page for the same episode (for
   example its Substack post or podcast listing), found with a web search.

Rules:
- Neutral tone. Report what the speakers say or claim ("X argues that…",
  "according to the guest…"). Don't endorse or rebut them.
- Write 3–5 paragraphs when the sources contain enough detail. When they
  don't (for example a description that only repeats the title), write a
  shorter summary and say plainly that little detail was available.
  **Never invent content** that isn't in the sources.
- Don't copy long passages. Keep any quote under 15 words.
- Keep entries for older videos; never delete them.

## 3. Rebuild the page
```bash
python3 update.py build
```
It should print `index.html updated.` with no missing summaries.

## 4. Publish
If this folder is a Git repository with a remote:
```bash
git add -A && git commit -m "Daily update $(date +%F)" && git push
```

## 5. Report
In 3–4 lines, say what was updated, any errors from step 1, and anything
that needs the owner's attention.
