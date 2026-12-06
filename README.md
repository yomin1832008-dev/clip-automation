# Moment Heist: clip pipeline

Finds moments in approved streamer clips, edits them into 9:16 reels with a hook
and word-by-word captions, posts them to Instagram **@momentheist.clips**, and tells
you when to submit each one on Content Rewards. Runs free on GitHub Actions.

## What you do
| When | What |
|---|---|
| New campaign you like | **Issues → New issue → New campaign**, fill the form, comment `approve` |
| A `📮 Submit now` email arrives | Submit the post link on the campaign page **within 30 minutes**, close the issue |
| A `⚠️ Pipeline needs attention` email arrives | Open the log link; usually a dead source or an expired token |
| Payouts | Inside Content Rewards, always yours |

Posts only happen inside `posting_window` (default 13:00–01:00 Pakistan time) so you are
awake for the 30-minute submit rule. Submissions stay manual on purpose: Content Rewards
terms ban bots on the platform, and one ban would also hit your other accounts there.

## Style (from research on clip pages)
- Captions: Bangers font (free SIL licence, closest to the MrBeast caption look), white with a
  thick black outline, current word yellow with a pop-in. Hook line in yellow for the first 2.5 s.
- Cover: the payoff frame with the hook in big yellow text, so the grid looks consistent.
- Caption text: hook, a quote from the clip, one comment prompt, credit, 3–5 hashtags.
- Music: a trending track picked through Instagram's Audio API (licensed for API posts),
  mixed at 12% under the stream audio. Turn off per campaign with `music: false`.
- Timing: 19:00–01:30 Pakistan time (US morning to afternoon, UK afternoon to evening).
- No fake location tags: they do not change who sees the reel and can look like audience gaming.

## Commands (comment on any issue)
`/pause` · `/resume` · `/mode auto` · `/mode dry_run` · `/stop <campaign>` · `/start <campaign>` · `/status`

## Modes
- `dry_run` (default): each clip arrives as a `🎬 Dry-run clip` issue with a video link. Nothing is posted.
- `auto`: clips are posted for real. Switch only after checking 5–10 dry-run clips.

## How a clip is made
1. Sources come only from the campaign file: a Twitch channel's top clips of the last 7 days, or a given video link.
2. The loudest moment (smoothed over 2 s) is placed around second 11; length 12–45 s.
3. Whisper transcribes it for captions; a rotating hook shows for the first 2.5 s.
4. Caption = hook + quote + credit + the campaign's required tags + 3 default tags.
5. Every clip is checked against its campaign before posting: live, approved source, length, required tags, never posted before.

## Files
- `config.yaml`: mode, limits, posting window, hooks
- `campaigns/*.yaml`: one file per joined campaign (`_example.yaml` shows the fields)
- `state/state.json`: stock, posts, used moments (written by the bot)
- `STATS.md`: views and estimated earnings per campaign, refreshed 4× a day
- `pipeline/`: the code · `.github/workflows/`: hourly, stats, commands

## Secrets
`IG_ACCESS_TOKEN`, `IG_USER_ID` (required). `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` are optional and unused for now.
