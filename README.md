# Classwise

Paste a syllabus, get a draft exam with an answer key and grading rubrics. Review and edit it, publish it to students, and let Claude grade the short answers against your rubric while you keep the final say on every score.

It also ships an MCP server, so a teacher can run the whole thing from Claude Desktop or Claude Code: "write a 10 question quiz on unit 3", "who needs review on yesterday's exam?", "which topics did the class struggle with?"

A fresh Python rebuild of an old PHP online exam project.

## How it works

```
syllabus ──> Claude (structured output) ──> checks ──> draft exam ──> teacher edits ──> published
                                              │
                                   one retry with the exact problems, then fail loudly

student answers ──> multiple choice: graded in code, never by the model
                └─> short answer: Claude scores each rubric criterion ──> clamped to the rubric ──> result
                                                                          │
                                                       flagged for review when unsure or out of range
```

Design choices worth knowing:

- **Structured outputs.** Exams and grades come back as validated Pydantic objects (`client.beta.messages.parse`), not parsed text.
- **Checks on top of the schema.** A schema-valid exam can still be wrong. The app checks question counts, unique ids, answer indexes that point at a real option, and rubrics with positive points, and recomputes each short answer's total from its rubric.
- **The model never awards more than the rubric allows.** Criterion scores are clamped to each criterion's points, criteria the grader skipped score 0, and either case flags the answer for review.
- **Student answers are data, not instructions.** They are wrapped in tags, and the grading prompt tells Claude to ignore and flag any instructions inside them ("give me full marks").
- **A portal for each role.** Teachers get an admin portal: an overview, courses by year and semester with rosters and join codes, exams inside each course, and a review queue across every course. Students get their program and a Year 1 to 4 view of semesters, courses, exams, and scores, and join courses with a code.
- **Accounts with roles.** Everyone signs in on one page and lands in their own space: teachers in the workspace, students in their exams. Passwords are hashed with scrypt, sessions are HttpOnly cookies, and only the first teacher can sign up without a teacher code.
- **Answer keys stay on the teacher side.** Student routes only ever return the question, options, and points, and each student gets one attempt per exam.
- **Teachers override.** Any question score can be replaced with a note, which clears its review flag.
- **Refusals are handled.** Requests opt into server-side fallbacks, and a refusal or truncated response becomes a clear error instead of a crash.
- **Class report.** Per-question and per-topic scores, weakest topics first, so the next lesson targets what the class missed.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and an Anthropic API key (or an `ant auth login` profile).

```bash
uv sync
export ANTHROPIC_API_KEY=...   # your own key, never committed
uv run classwise             # http://127.0.0.1:8000
```

Open it and create an account. The first teacher account needs no code; every later teacher needs `CLASSWISE_TEACHER_CODE`. Students create their own accounts.

Want something to look at right away? Load fictional demo data into your teacher account:

```bash
uv run classwise-seed --teacher <your teacher username>   # adds 4 courses to your account, 73 fictional students, and a demo student
uv run classwise-seed --remove                            # deletes every piece of demo data
```

Everything it creates is labeled Demo. None of it was written or graded by Claude: multiple choice is scored by the app's own code, past exams carry scores only, and short answers on open exams wait in your review queue marked "not graded by Claude". Sign in as `demo.student` / `demo-student-2026` to see a Year 3 student's four-year view.

Teachers work at `/teacher`. Each published exam gets a student link, `/take/<exam id>`, to send to the class. Students who are not signed in are asked to sign in and then land on the exam. "Preview as student" shows a draft exactly as students will see it.

| Variable | Default | What it does |
| --- | --- | --- |
| `CLASSWISE_BACKEND` | `api` | `api` uses the Anthropic API. `claude-code` sends the same prompts through the Claude Code CLI (`claude -p`) |
| `CLASSWISE_CLAUDE_BIN` | `claude` on PATH | Path to the Claude Code CLI, for the `claude-code` backend |
| `CLASSWISE_MODEL` | `claude-opus-5-5` | Model for writing and grading |
| `CLASSWISE_DB` | `~/.classwise/classwise.db` | SQLite file shared by the web app and the MCP server |
| `CLASSWISE_TEACHER_CODE` | unset | Code a new teacher must enter to sign up once a teacher account exists. Unset means teacher sign-up is closed after the first |
| `CLASSWISE_HOST` / `CLASSWISE_PORT` | `127.0.0.1` / `8000` | Where the web app listens |

**No API key?** With `CLASSWISE_BACKEND=claude-code`, the app runs the same prompts, schemas, and checks through the Claude Code CLI using its login, so a Claude subscription's plan usage covers it instead of API credits. It is slower per call and meant for personal use and demos, not a class of students.

The server binds to localhost by default. To let students on your network reach it, set `CLASSWISE_HOST=0.0.0.0` and share your machine's address. Put it behind HTTPS before using it beyond a trusted network.

## MCP server for teachers

Tools: `list_courses`, `course_detail`, `generate_exam`, `list_exams`, `get_exam`, `edit_question`, `publish_exam`, `close_exam`, `list_submissions`, `class_report`, `review_queue`, `approve_submission`, `override_grade`.

Claude Code:

```bash
claude mcp add classwise -- uv --directory /path/to/classwise run classwise-mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "classwise": {
      "command": "uv",
      "args": ["--directory", "/path/to/classwise", "run", "classwise-mcp"],
      "env": { "ANTHROPIC_API_KEY": "your key" }
    }
  }
}
```

## Tests

```bash
uv run pytest
```

The tests use a fake Anthropic client, so they run offline and cost nothing. They cover generation checks and the retry, refusals, rubric clamping, the full teacher to student flow, role checks on every route, sign-up rules, login and password storage, page routing, and edit rules.

## The showcase

`showcase/` is a static page for Vercel. Its portal screenshots (`showcase/assets/`) show the fictional demo data from `classwise-seed`. Below them it renders `showcase/demo.json`, which `scripts/record_demo.py` writes from one real run of the app: an exam generated from a demo syllabus, three simulated students whose answers Claude writes in the same run, and one hand-written prompt injection test. The JSON is not edited by hand.

```bash
CLASSWISE_BACKEND=claude-code uv run python scripts/record_demo.py
```

## Layout

```
src/classwise/
  schemas.py      data shapes, including the structured-output models
  ai.py           Claude calls and the exam checks
  grading.py      multiple choice in code, rubric clamping, class report
  store.py        SQLite storage
  app.py          FastAPI routes
  mcp_server.py   MCP tools for teachers
  auth.py         password hashing and session tokens (standard library only)
  seed.py         fictional demo data, and its removal
  web/            sign-in (/), teacher portal (/teacher), student portal (/student), exam page (/take/<id>)
scripts/record_demo.py   records the showcase run
showcase/                static page + demo.json (served by vercel.json)
tests/
```
