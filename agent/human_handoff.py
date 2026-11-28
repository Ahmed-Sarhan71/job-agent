"""When the agent gets blocked, it stops and tells a human. It never guesses or retries."""
from datetime import datetime

from . import common

BANNER = "-" * 72


def note(job: dict, result) -> None:
    """Record one blocked job in the console, the run log and logs/handoff.log."""
    what = result.blocker or result.status
    line = f"{job.get('platform', '?')} | {job.get('title', '?')} | {job.get('company') or '-'} | {what} | {result.reason}"
    with open(common.LOGS / "handoff.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} | {job['url']} | {line}\n")
    common.log.warning("NEEDS YOU: %s", line)
    common.log.warning("           %s", job["url"])


def review(blocked: list[tuple[dict, object]]) -> None:
    """One prompt at the end of the run, listing everything that needs a person."""
    if not blocked:
        return
    print(f"\n{BANNER}\n{len(blocked)} job(s) need you. Nothing was sent for these:")
    for job, result in blocked:
        print(f"\n  {job.get('title') or '(no title)'}  -  {job.get('company') or '(no company)'}")
        print(f"  {job['url']}")
        print(f"  why: {result.blocker or result.status} - {result.reason}")
    print(f"\nThey are marked needs_human in {common.DB} and in logs/handoff.log.")
    print("Open the URL and finish them by hand.\n" + BANNER)
    try:
        input("Press Enter to finish. ")
    except (EOFError, KeyboardInterrupt):
        pass
