# job-agent

Finds job postings on job sites, applies to the ones you have not applied to yet, and stops and
asks you when it hits a login wall, a captcha, or a question your answers file does not cover.
It never invents an answer. Every outcome is logged.

The browsing is done by [browser-use](https://github.com/browser-use/browser-use): a model reads
the page and decides what to click, so a site you add tomorrow works without writing selectors
for it. The model runs on your DeepSeek key.

## Setup

```bash
cd ~/Projects/job-agent
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

Needs Chrome or Chromium installed. It is found automatically, or set `CHROME_PATH` in `.env`.
The agent does not let browser-use launch the browser: it starts Chrome plainly on port 9222 with
its own profile (`data/chrome-profile`) and attaches over CDP. A browser that browser-use launches
carries automation flags, and Cloudflare's "verify you are human" and Google sign-in both refuse it.

Fill in three files:

| file | what |
|---|---|
| `.env` | `DEEPSEEK_API_KEY=...` (copy `.env.example`). `DEEPSEEK_MODEL` defaults to `deepseek-flash`. |
| `config/answers.yaml` | your details and the answers you allow. Anything not here is "unknown" and the job is handed to you. |
| `config/platforms.yaml` | the sites to search and the job titles to search for. |

Put your CV at `data/cv.pdf`. It is uploaded only when a form asks for one.

## Run

```bash
source .venv/bin/activate

python -m agent.apply_loop --login              # once per site: log in by hand, session is saved
python -m agent.apply_loop --find-only          # search only, prints what it found, applies to nothing
python -m agent.apply_loop --dry-run --max 3    # fill three forms, never click Submit
python -m agent.apply_loop --max 3              # three real applications
python -m agent.apply_loop --url https://wuzzuf.net/jobs/p/12345  # one job you name
```

Flags: `--platform Wuzzuf` to do one site, `--max N` to stop early. `--headless` is accepted and
ignored: the Chrome window is always visible, which is what gets past Cloudflare's human check.

## What happens to a job

1. The finder searches each site for each title and location, and reads every result page —
   or stops early once `--max` new jobs are in hand and nothing else to search is needed.
2. Anything already in `data/applied.db` is skipped. That is the dedupe, keyed on the job URL
   with tracking junk stripped.
3. The filler opens the job. If the posting is closed, the row says `closed`. If it can be
   applied to, it fills the form from `config/answers.yaml`, uploads `data/cv.pdf` if asked, and
   clicks Submit **once**.
4. A login wall, a captcha, or a required field with no answer in `answers.yaml` stops that job:
   status `needs_human`, a line in `logs/handoff.log`, and one list at the end of the run telling
   you which ones to finish by hand. It never guesses and never retries.
5. Every job gets a row: `job_id, platform, title, company, url, date_applied, status, reason` and a
   screenshot in `logs/screens/`.
6. 30-90 random seconds between jobs.

Statuses: `applied`, `closed`, `needs_human`, `failed`, `dry_run`. Anything with a row is skipped
on later runs, **except `dry_run`** (it never submitted) — and `needs_human`, which is also
skipped on purpose: an unclear submit must never be sent twice. Retry those by hand, or delete
their rows.

## Adding a site

Add a block to `config/platforms.yaml`:

```yaml
  - name: Tanqeeb
    search_url: "https://www.tanqeeb.com/jobs?q={query}&l={location}"
    login_url: "https://www.tanqeeb.com/login"
    login: true
    notes: "anything you noticed about the site, the model reads this"
```

That is all. No code, no selectors. If the search URL does not land on a results list, the model
uses the site's own search box. If the site needs an account, run `--login` once.

## Know the limits

- One model call per action means real money per job, and a slow run: minutes per application.
  `deepseek-flash` is the cheap one; `deepseek-v4-pro` in `.env` is better at awkward forms.
- Custom dropdowns built from `div`s sometimes defeat it. Those come back as `needs_human`.
- Indeed pushes a sign-in / smart-apply wall; expect it to hand off rather than apply.
- Automated applying can be against a site's terms and can get an account flagged. `--max` is
  there for a reason.
- LinkedIn is deliberately absent: their terms ban automation and they detect it.

## Files

```
agent/common.py        env, model, the one browser, job ids
agent/job_finder.py    one site + one query -> every listing on every page
agent/form_filler.py   one job -> filled, submitted once, or handed to you
agent/human_handoff.py the console list and logs/handoff.log
agent/apply_loop.py    find -> dedupe -> apply -> log, plus the CLI
tests/test_core.py     plain asserts: dedupe, ids, answers. python tests/test_core.py
```
