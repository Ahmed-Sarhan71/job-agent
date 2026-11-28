"""Opens a site, searches one query, and collects listings from every result page.

The reading of a page is the model's job (any site, no selectors). The loop over pages is
Python's job, because a prompt does not reliably repeat itself.
"""
from pydantic import BaseModel, Field

from . import common


class Job(BaseModel):
    title: str = Field(description="job title as written on the card")
    company: str = Field(default="", description="company name, or empty if the card shows none")
    url: str = Field(description="full absolute URL of the job's own page")


class PageJobs(BaseModel):
    jobs: list[Job] = Field(default_factory=list)
    next_url: str = Field(default="", description="full URL of the next page of results, or empty on the last page")


PAGE_TASK = """The browser is already on page {page} of job search results on {name}:
{url}

Do two things:
1. List EVERY job posting on this page: title, company, and the full URL of the job's own page.
   Read the listings with page code once, e.g. print(js("document.body.innerText")) and/or the
   accessibility tree. Filter it in Python before printing, and keep the URLs.
2. Find the control that leads to the next page of results (Next, ›, or the following page number)
   and give me its full URL. If there is no next page, give "".

Rules:
- Only record jobs that are actually on this page. Never invent a listing, a company or a URL.
- The URL must point at the job itself, not at the results page.
- Do not click Apply. Do not log in. Do not open the job pages one by one.

Site notes: {notes}
"""

async def find(platform: dict, query: str, location: str, headless: bool = True, max_steps: int = 12,
               enough=None) -> list[dict]:
    """One site + one query -> list of {title, company, url, platform}."""
    from browser_use import Agent

    url = platform.get("search_url", "").format(
        query=query.replace(" ", "+"), location=location.replace(" ", "+"))
    common.log.info("search  %s | %s | %s", platform["name"], query, location)

    h, b = await common.browser_ready(headless)
    jobs, seen_urls, visited = [], set(), {common.job_id(url)}
    page, current = 1, url
    h.new_tab(url)
    h.wait_for_load()

    while current:
        task = PAGE_TASK.format(page=page, name=platform["name"], url=current, notes=platform.get("notes", ""))
        result = None
        for attempt in (1, 2):  # deepseek-flash sometimes refuses the forced structured call
            agent = Agent(task=task, llm=common.llm(), browser=b, output_model_schema=PageJobs, judge=False)
            history = await agent.run(max_steps=max_steps)
            result = history.structured_output
            if isinstance(result, PageJobs):
                break
            common.log.warning("page %d attempt %d: no structured result (%s)",
                               page, attempt, (history.final_result() or "")[:150])
        if not isinstance(result, PageJobs):
            break

        fresh = []
        for j in result.jobs:
            u = j.url.strip()
            if not u.startswith("http") or common.job_id(u) in seen_urls:
                continue
            seen_urls.add(common.job_id(u))
            fresh.append({"title": j.title.strip(), "company": j.company.strip(), "url": u,
                          "platform": platform["name"]})
        jobs += fresh
        common.log.info("page %-2d %d new (total %d)", page, len(fresh), len(jobs))
        if enough and enough(jobs):
            break

        nxt = result.next_url.strip()
        if not fresh or not nxt.startswith("http") or common.job_id(nxt) in visited:
            break
        visited.add(common.job_id(nxt))
        page += 1
        current = nxt
        h.goto_url(nxt)
        h.wait_for_load()

    common.log.info("found   %s | %s -> %d listings over %d page(s)", platform["name"], query, len(jobs), page)
    return jobs
