"""Plain asserts, no framework: python tests/test_core.py"""
import argparse
import asyncio
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import common, form_filler  # noqa: E402
from agent.apply_loop import log_result, open_db, seen  # noqa: E402

# same posting, different tracking junk -> same id
a = common.job_id("https://www.wuzzuf.net/jobs/p/12345-ai-engineer/?utm_source=x&trk=abc")
b = common.job_id("http://wuzzuf.net/jobs/p/12345-ai-engineer")
assert a == b, (a, b)
assert len(a) == 16

# different postings -> different ids
assert common.job_id("https://wuzzuf.net/jobs/p/1-a") != common.job_id("https://wuzzuf.net/jobs/p/2-b")

# indeed keeps its identity param
assert common.job_id("https://eg.indeed.com/viewjob?jk=abc") != common.job_id("https://eg.indeed.com/viewjob?jk=xyz")

# answers: nested 'about' questions are flattened, plain keys readable
block = "\n".join(form_filler.answers_block({"notice_period": "14 days", "about": {"Tell us about you": "engineer"}}))
assert "notice period: 14 days" in block and "Tell us about you: engineer" in block, block

# dedupe: anything logged is skipped, except a dry run which never submitted
con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE applied (job_id TEXT PRIMARY KEY, platform TEXT, title TEXT, company TEXT,"
            " url TEXT, date_applied TEXT, status TEXT, reason TEXT)")
job = {"url": "https://wuzzuf.net/jobs/p/9-x", "title": "t", "company": "c", "platform": "Wuzzuf"}
assert not seen(con, common.job_id(job["url"]))
log_result(con, job, "needs_human", "captcha")
assert seen(con, common.job_id(job["url"])), "an unclear job must never be retried"
log_result(con, job, "dry_run", "filled only")
assert not seen(con, common.job_id(job["url"])), "a dry run must not block the real one"

# unknown agent status is treated as needs_human, never as applied
res = form_filler.ApplyResult(status="submitted", reason="ok")
assert (res.status if res.status in form_filler.OK else "needs_human") == "needs_human"

# --max is a budget on applications: searching must stop as soon as it is met, not after every search
from agent import apply_loop  # noqa: E402

calls = []


async def fake_find(site, query, place, headless=True, enough=None):
    calls.append((site["name"], query))
    out = [{"url": f"https://x.test/j/{len(calls)}/{i}", "title": "t", "company": "c", "platform": site["name"]}
           for i in range(15)]
    return out


apply_loop.job_finder.find = fake_find
_cfg = apply_loop.config()
searches = len(_cfg["platforms"]) * len(_cfg["queries"]) * len(_cfg["locations"])

con2 = sqlite3.connect(":memory:")
con2.execute("CREATE TABLE applied (job_id TEXT PRIMARY KEY, platform TEXT, title TEXT, company TEXT,"
             " url TEXT, date_applied TEXT, status TEXT, reason TEXT)")
args = argparse.Namespace(url=None, platform=None, headless=True, max=3)
asyncio.run(apply_loop.collect(args, con2))
assert len(calls) == 1, f"--max 3 should stop after the first search, made {len(calls)}"

args.max = None
calls.clear()
asyncio.run(apply_loop.collect(args, con2))
assert len(calls) == searches, (len(calls), searches)

# every job that search returns is already applied -> it must keep searching for a fresh one
args.max = 3
calls.clear()
for i in range(15):
    log_result(con2, {"url": f"https://x.test/j/1/{i}", "platform": "Wuzzuf"}, "applied", "done")
asyncio.run(apply_loop.collect(args, con2))
assert len(calls) == 2, f"should move on to the next search, made {len(calls)}"

print("ok - all checks passed")
