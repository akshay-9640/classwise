"""MCP server for teachers: run it from Claude Desktop or Claude Code and manage exams by chat.

It reads and writes the same SQLite database as the web app, so an exam generated
here shows up in the browser and the other way round.
"""

from mcp.server import MCPServer

from .ai import ExamAI, exam_problems, normalize
from .grading import report
from .schemas import ExamDraft, ExamSpec
from .store import Store

mcp = MCPServer(
    "classwise",
    instructions=(
        "Tools for a teacher's exams. Exams start as drafts; publish one before students can take it. "
        "Scores flagged needs_review should be checked by the teacher, who can override them."
    ),
)
store = Store()
_ai: ExamAI | None = None


def ai() -> ExamAI:
    global _ai
    if _ai is None:
        _ai = ExamAI()
    return _ai


@mcp.tool()
def generate_exam(syllabus: str, num_multiple_choice: int = 5, num_short_answer: int = 2, level: str = "undergraduate",
                  title: str | None = None, course_id: str | None = None) -> dict:
    """Write a draft exam from a syllabus with Claude, optionally inside a course (see list_courses). Returns the draft with answer keys and rubrics."""
    if course_id and store.get_course(course_id) is None:
        raise ValueError(f"No course with id {course_id}")
    spec = ExamSpec(syllabus=syllabus, num_multiple_choice=num_multiple_choice, num_short_answer=num_short_answer, level=level, title=title)
    draft = ai().generate_exam(spec)
    return store.get_exam(store.create_exam(draft, spec.syllabus, spec.level, course_id=course_id))


@mcp.tool()
def list_courses(teacher_username: str) -> list[dict]:
    """List a teacher's courses with year, semester, student count, class average, and answers waiting for review."""
    teacher = store.get_user(teacher_username)
    if teacher is None or teacher["role"] != "teacher":
        raise ValueError(f"No teacher named {teacher_username}")
    return store.list_courses(teacher["id"])


@mcp.tool()
def course_detail(course_id: str) -> dict:
    """One course: its exams and its student roster with each student's average."""
    if store.get_course(course_id) is None:
        raise ValueError(f"No course with id {course_id}")
    return store.course_detail(course_id)


@mcp.tool()
def review_queue(teacher_username: str) -> list[dict]:
    """Submissions with answers flagged for the teacher's review, newest first."""
    teacher = store.get_user(teacher_username)
    if teacher is None:
        raise ValueError(f"No teacher named {teacher_username}")
    return [{k: s[k] for k in ("id", "title", "course_code", "student", "score", "max_score", "created_at")}
            for s in store.teacher_submissions(teacher["id"]) if s["needs_review"]]


@mcp.tool()
def approve_submission(submission_id: str) -> dict:
    """Accept the grading on a submission as it stands and clear its review flags."""
    return store.approve_submission(submission_id)


@mcp.tool()
def list_exams() -> list[dict]:
    """List every exam with its status (draft, published, closed) and submission count."""
    return store.list_exams()


@mcp.tool()
def get_exam(exam_id: str) -> dict:
    """Get one exam with its questions, answer keys, and rubrics."""
    exam = store.get_exam(exam_id)
    if exam is None:
        raise ValueError(f"No exam with id {exam_id}")
    return exam


@mcp.tool()
def edit_question(exam_id: str, question_id: str, prompt: str | None = None, options: list[str] | None = None, answer_index: int | None = None, model_answer: str | None = None) -> dict:
    """Change one question on a draft exam. Only the fields you pass are changed."""
    exam = get_exam(exam_id)
    if exam["status"] != "draft":
        raise ValueError("Only drafts can be edited")
    draft = store.get_draft(exam_id)
    question = next((q for q in draft.questions if q.id == question_id), None)
    if question is None:
        raise ValueError(f"No question {question_id} on exam {exam_id}")
    for field, value in (("prompt", prompt), ("options", options), ("answer_index", answer_index), ("model_answer", model_answer)):
        if value is not None:
            setattr(question, field, value)
    draft = normalize(ExamDraft.model_validate(draft.model_dump()))
    problems = exam_problems(draft)
    if problems:
        raise ValueError("; ".join(problems))
    store.update_exam(exam_id, draft)
    return store.get_exam(exam_id)


@mcp.tool()
def publish_exam(exam_id: str) -> dict:
    """Publish a draft so students can see and take it in the web app."""
    get_exam(exam_id)
    store.set_status(exam_id, "published")
    return {"id": exam_id, "status": "published"}


@mcp.tool()
def close_exam(exam_id: str) -> dict:
    """Stop accepting submissions for an exam."""
    get_exam(exam_id)
    store.set_status(exam_id, "closed")
    return {"id": exam_id, "status": "closed"}


@mcp.tool()
def list_submissions(exam_id: str, only_needs_review: bool = False) -> list[dict]:
    """List graded submissions for an exam, optionally only the ones flagged for review."""
    get_exam(exam_id)
    subs = store.list_submissions(exam_id)
    return [s for s in subs if s["needs_review"]] if only_needs_review else subs


@mcp.tool()
def class_report(exam_id: str) -> dict:
    """Per-question and per-topic scores across the class, weakest topics first."""
    get_exam(exam_id)
    return report(store.get_draft(exam_id), store.list_submissions(exam_id))


@mcp.tool()
def override_grade(submission_id: str, question_id: str, points: float, note: str = "") -> dict:
    """Replace the score on one question of a submission. The note replaces the feedback the student sees."""
    return store.override_result(submission_id, question_id, points, note)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
