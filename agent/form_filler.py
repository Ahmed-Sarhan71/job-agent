"""Opens one job, fills the application with the answers we are allowed to give, submits once."""
from contextlib import suppress

from pydantic import BaseModel, Field

from . import common

TASK = """Apply to ONE job on behalf of {name}. Get this wrong and a real company receives it.

Job: {title}
Company: {company}
URL: {url}

Do this in order:
1. Open the URL. If the page says the job is closed, expired, filled, or no longer accepting
   applications, stop and report status=closed. Quote the sentence that says so in reason.
2. Click the Apply button. If that shows a login page, a sign-in wall, a "create account" wall,
   or a captcha, stop immediately and report status=needs_human with blocker=login or
   blocker=captcha. Do not log in, do not solve the captcha, do not retry.
3. Read the whole form before typing anything.
4. Fill each field using ONLY the answers below. Match by meaning, not by exact wording.
   - If a required field's answer is not in the list, stop: status=needs_human,
     blocker=unknown_question, and put the field's label in field.
   - Optional fields with no answer stay empty.
   - Never invent a name, a date, a salary, a number, a company, or a yes/no answer.
   - Never answer "why do you want this job" style questions with made-up text.
5. If the form has a CV/resume upload, upload {cv_path}. If the site wants a different file
   or a cover letter file, stop with status=needs_human, blocker=unknown_file.
6. {submit_step}

Then report:
- status=applied only if the page clearly confirms it (a thank-you, "application sent",
  "your application has been submitted", or the form is replaced by a confirmation). Quote the
  confirming text in reason. If you cannot find such text, do NOT claim applied: use
  needs_human with blocker=unclear_after_submit.
- status=failed if an error is shown. Quote it in reason.

The only facts you may use:
{answers}
"""

DRY = ("DRY RUN: do not click Submit and do not send anything. Fill the form, then stop and "
       "report status=dry_run. List in reason which fields you filled and which required field "
       "you would have had no answer for.")
REAL = ("Click Submit exactly once. Never click it a second time, even if the page looks stuck. "
        "If it does not react, wait and re-read the page.")


class ApplyResult(BaseModel):
    status: str = Field(description="applied | closed | needs_human | failed | dry_run")
    reason: str = Field(description="one line of evidence, quoted from the page where possible")
    blocker: str = Field(default="", description="captcha | login | unknown_question | unknown_file | unclear_after_submit | ''")
    field: str = Field(default="", description="the required field you had no answer for, if any")


OK = {"applied", "closed", "needs_human", "failed", "dry_run"}


def answers_block(answers: dict):
    for key, value in answers.items():
        if isinstance(value, dict):
            for q, a in value.items():
                yield f"  - {q}: {a}"
        else:
            yield f"  - {key.replace('_', ' ')}: {value}"


async def apply(job: dict, answers: dict, dry_run: bool = False, headless: bool = False,
                max_steps: int = 45) -> ApplyResult:
    """Fill and submit one application. Returns what actually happened."""
    from browser_use import Agent

    h, b = await common.browser_ready(headless)
    task = TASK.format(
        name=answers.get("name", "the applicant"),
        title=job.get("title") or "(unknown title)",
        company=job.get("company") or "(unknown company)",
        url=job["url"],
        cv_path=common.CV,
        submit_step=DRY if dry_run else REAL,
        answers="\n".join(answers_block(answers)),
    )

    result = ApplyResult(status="failed", reason="the agent died before reporting anything")
    try:
        agent = Agent(task=task, llm=common.llm(), browser=b, output_model_schema=ApplyResult)
        history = await agent.run(max_steps=max_steps)
        if isinstance(history.structured_output, ApplyResult):
            result = history.structured_output
        else:
            result = ApplyResult(status="needs_human", reason=f"no structured answer: {history.final_result()}",
                                 blocker="unclear_after_submit")
    except Exception as e:  # noqa: BLE001 - one bad job must not kill the run
        result = ApplyResult(status="failed", reason=f"{type(e).__name__}: {e}")
    finally:
        with suppress(Exception):
            h.capture_screenshot(common.SHOTS / f"{common.job_id(job['url'])}.png")

    if result.status not in OK:
        result = ApplyResult(status="needs_human", reason=f"agent said '{result.status}': {result.reason}",
                             blocker=result.blocker)
    common.log.info("apply   %s | %s -> %s (%s)", job.get("title"), job.get("company"), result.status, result.reason[:120])
    return result
