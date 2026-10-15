"""Turns a submission into per-question results.

Multiple choice is graded in code, never by the model. Short answers go to Claude,
and its scores are clamped to the rubric so a bad response cannot award more than
a criterion is worth.
"""

from .ai import AIError
from .schemas import AnswerGrade, CriterionScore, ExamDraft, Question, QuestionResult


def grade_multiple_choice(question: Question, answer) -> QuestionResult:
    try:
        chosen = int(answer)
    except (TypeError, ValueError):
        chosen = None
    correct = chosen == question.answer_index
    right = question.options[question.answer_index]
    return QuestionResult(
        question_id=question.id,
        points=question.points if correct else 0,
        max_points=question.points,
        source="auto",
        feedback="Correct." if correct else f"The correct answer is: {right}",
    )


def apply_rubric(question: Question, grade: AnswerGrade) -> QuestionResult:
    by_name = {s.criterion.strip().lower(): s for s in grade.criterion_scores}
    scores, needs_review = [], grade.needs_human_review
    for criterion in question.rubric:
        score = by_name.get(criterion.name.strip().lower())
        if score is None:
            needs_review = True
            scores.append(CriterionScore(criterion=criterion.name, points_awarded=0, justification="Not scored by the grader."))
            continue
        awarded = min(max(score.points_awarded, 0), criterion.points)
        if awarded != score.points_awarded:
            needs_review = True
        scores.append(CriterionScore(criterion=criterion.name, points_awarded=awarded, justification=score.justification))
    return QuestionResult(
        question_id=question.id,
        points=sum(s.points_awarded for s in scores),
        max_points=question.points,
        source="ai",
        feedback=grade.feedback,
        criterion_scores=scores,
        needs_review=needs_review,
    )


def grade_submission(exam: ExamDraft, answers: dict, ai) -> list[QuestionResult]:
    results = []
    for question in exam.questions:
        answer = answers.get(question.id)
        if question.kind == "multiple_choice":
            results.append(grade_multiple_choice(question, answer))
        elif answer is None or not str(answer).strip():
            results.append(QuestionResult(question_id=question.id, points=0, max_points=question.points, source="auto", feedback="No answer given."))
        else:
            try:
                results.append(apply_rubric(question, ai.grade_short_answer(question, str(answer))))
            except AIError as e:
                results.append(QuestionResult(question_id=question.id, points=0, max_points=question.points, source="ai", feedback=f"Not graded: {e}", needs_review=True))
    return results


def report(exam: ExamDraft, submissions: list[dict]) -> dict:
    """Class-level view: how each question and each syllabus topic went."""
    per_question = {q.id: {"id": q.id, "topic": q.topic, "kind": q.kind, "earned": 0.0, "possible": 0} for q in exam.questions}
    review = 0
    for sub in submissions:
        for r in sub["results"]:
            row = per_question.get(r["question_id"])
            review += r["needs_review"]
            if row is None or r["source"] == "pending":
                continue
            row["earned"] += r["points"]
            row["possible"] += r["max_points"]

    topics: dict[str, dict] = {}
    for row in per_question.values():
        t = topics.setdefault(row["topic"], {"topic": row["topic"], "earned": 0.0, "possible": 0})
        t["earned"] += row["earned"]
        t["possible"] += row["possible"]

    def pct(row):
        return round(100 * row["earned"] / row["possible"], 1) if row["possible"] else None

    return {
        "submissions": len(submissions),
        "needs_review": review,
        "average_percent": round(sum(s["percent"] for s in submissions) / len(submissions), 1) if submissions else None,
        "questions": [{**row, "percent": pct(row)} for row in per_question.values()],
        "topics": sorted(({**t, "percent": pct(t)} for t in topics.values()), key=lambda t: (t["percent"] is None, t["percent"])),
    }
