"""find -> dedupe -> apply -> log, for every site and query in config/platforms.yaml.

    python -m agent.apply_loop --login          # once per site: log in by hand
    python -m agent.apply_loop --find-only      # only search and print
    python -m agent.apply_loop --url <url>      # one named job, for real
    python -m agent.apply_loop --dry-run        # fill but never click Submit
"""
import argparse
import asyncio
import random
import sqlite3
from datetime import datetime

import yaml

from . import common, form_filler, human_handoff, job_finder

DELAY = (10, 10)  # seconds between applications


def config() -> dict:
    return yaml.safe_load((common.CONFIG / "platforms.yaml").read_text(encoding="utf-8"))


def answers() -> dict:
    return yaml.safe_load((common.CONFIG / "answers.yaml").read_text(encoding="utf-8"))


def open_db() -> sqlite3.Connection:
    con = sqlite3.connect(common.DB)
    con.execute(
        """CREATE TABLE IF NOT EXISTS applied (
               job_id TEXT PRIMARY KEY, platform TEXT, title TEXT, company TEXT,
               url TEXT, date_applied TEXT, status TEXT, reason TEXT,
               tokens INTEGER DEFAULT 0, seconds REAL DEFAULT 0, cost_usd REAL)"""
    )
    have = {r[1] for r in con.execute("PRAGMA table_info(applied)")}
    for col, kind in (("tokens", "INTEGER DEFAULT 0"), ("seconds", "REAL DEFAULT 0"), ("cost_usd", "REAL")):
        if col not in have:  # table written by an older version
            con.execute(f"ALTER TABLE applied ADD COLUMN {col} {kind}")
    con.commit()
    return con


def seen(con: sqlite3.Connection, jid: str) -> bool:
    """Anything already logged counts, except a dry run - that one never submitted."""
    row = con.execute("SELECT status FROM applied WHERE job_id = ?", (jid,)).fetchone()
    return bool(row) and row[0] != "dry_run"


def log_result(con: sqlite3.Connection, job: dict, status: str, reason: str,
               tokens: int = 0, seconds: float = 0.0, cost: float | None = None) -> None:
    con.execute(
        "INSERT OR REPLACE INTO applied VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (common.job_id(job["url"]), job.get("platform", "manual"), job.get("title", ""), job.get("company", ""),
         job["url"], datetime.now().isoformat(timespec="seconds"), status, reason[:500], tokens,
         round(seconds, 1), cost),
    )
    con.commit()


def count_new(con: sqlite3.Connection, jobs: list[dict]) -> int:
    """How many of these jobs are not already logged - the only ones still worth applying to."""
    return sum(not seen(con, common.job_id(j["url"])) for j in jobs)


async def collect(args, con: sqlite3.Connection) -> list[dict]:
    if args.url:
        return [{"title": "(named by you)", "company": "", "url": args.url, "platform": "manual"}]

    cfg = config()
    sites = [p for p in cfg["platforms"] if not args.platform or p["name"].lower() == args.platform.lower()]
    if not sites:
        raise SystemExit(f"no platform named {args.platform!r} in config/platforms.yaml")

    jobs = []
    for site in sites:
        for query in cfg["queries"]:
            for place in cfg["locations"]:
                # --max is a budget on applications, so stop searching once we have that many new ones
                enough = (lambda found: count_new(con, found) >= args.max) if args.max else None
                jobs += await job_finder.find(site, query, place, headless=args.headless, enough=enough)
                if args.max and count_new(con, jobs) >= args.max:
                    return jobs
    return jobs


async def async_main(args) -> None:
    common.setup_logging()
    con = open_db()
    jobs = await collect(args, con)

    fresh, already, in_run = [], 0, set()
    for job in jobs:
        jid = common.job_id(job["url"])
        if jid in in_run:
            continue
        in_run.add(jid)
        if seen(con, jid):
            already += 1
            continue
        fresh.append(job)

    print(f"\n{len(jobs)} listings -> {len(fresh)} new, {already} already logged before.\n")
    if args.find_only:
        for job in fresh:
            print(f"  {job['platform']:<8} {job['company'][:28]:<28} {job['title'][:48]:<48} {job['url']}")
        print(f"\nNothing applied (--find-only). {len(fresh)} new in {common.DB} are not recorded yet.")
        return

    if args.max:
        fresh = fresh[: args.max]
    if not fresh:
        return

    cfg_answers = answers()
    blocked = []
    for i, job in enumerate(fresh, 1):
        if i > 1:
            pause = random.uniform(*DELAY)
            common.log.info("waiting %.0fs before the next job", pause)
            await asyncio.sleep(pause)
        common.log.info("[%d/%d] %s | %s", i, len(fresh), job.get("title"), job.get("company"))
        result, tokens, seconds, cost = await form_filler.apply(job, cfg_answers, dry_run=args.dry_run,
                                                                headless=args.headless)
        log_result(con, job, result.status, result.reason, tokens, seconds, cost)
        money = f"${cost:.4f}" if cost is not None else "unpriced"
        print(f"  {result.status:<11} {tokens:>7} tok {seconds:5.1f}s {money:>9}  {(job.get('title') or '')[:56]}")
        if result.status == "needs_human":
            blocked.append((job, result))
            human_handoff.note(job, result)

    rows = con.execute("SELECT status, COUNT(*) FROM applied GROUP BY status ORDER BY 2 DESC").fetchall()
    print("\nthis run: " + ", ".join(f"{s}={n}" for s, n in rows))
    human_handoff.review(blocked)
    con.close()
    await common.close()


async def login(args) -> None:
    """Open the browser on the login pages and keep it open until you press Enter."""
    common.setup_logging()
    sites = [p for p in config()["platforms"] if not args.platform or p["name"].lower() == args.platform.lower()]
    h, _ = await common.browser_ready(headless=False)
    for site in sites:
        if site.get("login"):
            h.new_tab(site.get("login_url") or site["search_url"].split("?")[0])
    print("\nLog in to each site in the window. The session is saved in data/chrome-profile.")
    try:
        input("Press Enter here when you are done. ")
    except (EOFError, KeyboardInterrupt):
        pass
    await common.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Search job sites, apply where possible, log everything.")
    p.add_argument("--login", action="store_true", help="open the sites so you can log in by hand, then save")
    p.add_argument("--find-only", action="store_true", help="search and list jobs, apply to nothing")
    p.add_argument("--url", help="apply to this one job URL")
    p.add_argument("--dry-run", action="store_true", help="fill the form but never click Submit")
    p.add_argument("--platform", help="only this site, e.g. Wuzzuf")
    p.add_argument("--max", type=int, help="stop after this many jobs")
    p.add_argument("--headless", action="store_true", help="hide the browser (you cannot help with captchas then)")
    args = p.parse_args()
    asyncio.run(login(args) if args.login else async_main(args))


if __name__ == "__main__":
    main()
