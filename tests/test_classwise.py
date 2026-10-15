"""Tests run against a fake Anthropic client, so they never call the API or cost anything."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from classwise.ai import AIError, ExamAI, exam_problems
from classwise.app import create_app
from classwise.grading import apply_rubric
from classwise.schemas import AnswerGrade, Criterion, CriterionScore, ExamDraft, ExamSpec, Question
from classwise.store import Store

SYLLABUS = "Unit 1: Photosynthesis, light reactions, Calvin cycle. Unit 2: Cellular respiration, glycolysis."


def mcq(qid, answer_index=1, topic="Photosynthesis"):
    return Question(id=qid, kind="multiple_choice", topic=topic, difficulty="easy", prompt=f"{qid}?",
                    options=["A", "B", "C", "D"], answer_index=answer_index, model_answer="B because.", rubric=[], points=1)


def short(qid, topic="Cellular respiration"):
    return Question(id=qid, kind="short_answer", topic=topic, difficulty="medium", prompt="Explain glycolysis.",
                    options=[], answer_index=None, model_answer="Glucose is split into pyruvate...",
                    rubric=[Criterion(name="Products", description="Names pyruvate and ATP", points=2),
                            Criterion(name="Location", description="Says cytoplasm", points=1)],
                    points=99)


def draft(*questions):
    return ExamDraft(title="Bio quiz", instructions="Answer all.", questions=list(questions))


class FakeMessages:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outputs.pop(0)
        if isinstance(out, SimpleNamespace):
            return out
        return SimpleNamespace(stop_reason="end_turn", parsed_output=out, stop_details=None)


def fake_ai(*outputs):
    messages = FakeMessages(outputs)
    return ExamAI(client=SimpleNamespace(beta=SimpleNamespace(messages=messages)), model="test-model"), messages


SPEC = ExamSpec(syllabus=SYLLABUS, num_multiple_choice=2, num_short_answer=1)


def test_generate_sends_syllabus_and_fallbacks_and_normalizes_points():
    ai, messages = fake_ai(draft(mcq("q1"), mcq("q2"), short("q3")))
    exam = ai.generate_exam(SPEC)
    call = messages.calls[0]
    assert SYLLABUS in call["messages"][0]["content"]
    assert call["fallbacks"] == "default" and call["output_format"] is ExamDraft
    assert exam.questions[2].points == 3  # recomputed from the rubric, not the model's 99


def test_generate_retries_once_with_the_problems_then_gives_up():
    bad = draft(mcq("q1", answer_index=7), mcq("q2"), short("q3"))
    ai, messages = fake_ai(bad, bad)
    with pytest.raises(AIError, match="answer_index"):
        ai.generate_exam(SPEC)
    assert "previous attempt" in messages.calls[1]["messages"][0]["content"]


def test_generate_retry_can_succeed():
    ai, _ = fake_ai(draft(mcq("q1")), draft(mcq("q1"), mcq("q2"), short("q3")))
    assert len(ai.generate_exam(SPEC).questions) == 3


def test_refusal_is_reported_not_parsed():
    refusal = SimpleNamespace(stop_reason="refusal", parsed_output=None, stop_details=SimpleNamespace(category="bio"))
    ai, _ = fake_ai(refusal)
    with pytest.raises(AIError, match="declined"):
        ai.generate_exam(SPEC)


def test_exam_problems_catches_counts_and_bad_rubrics():
    q = short("q2")
    q.rubric = []
    problems = exam_problems(draft(mcq("q1"), q), SPEC)
    assert any("multiple_choice" in p for p in problems)
    assert any("rubric" in p for p in problems)


def test_rubric_scores_are_clamped_and_missing_criteria_flagged():
    q = short("q3")
    grade = AnswerGrade(criterion_scores=[CriterionScore(criterion="products", points_awarded=5, justification="x")],
                        feedback="ok", needs_human_review=False)
    result = apply_rubric(q, grade)
    assert result.points == 2  # 5 clamped to the criterion's 2, Location missing scores 0
    assert result.needs_review


PASSWORD = "correct horse battery"


def make_app():
    exam = draft(mcq("q1"), mcq("q2", answer_index=0, topic="Calvin cycle"), short("q3"))
    grade = AnswerGrade(criterion_scores=[CriterionScore(criterion="Products", points_awarded=2, justification="names both"),
                                          CriterionScore(criterion="Location", points_awarded=0, justification="missing")],
                        feedback="Good, but say where it happens.", needs_human_review=False)
    ai, messages = fake_ai(exam, grade)
    store = Store(":memory:")
    return create_app(store=store, ai=ai), store, messages


def signed_up(app, role, username, code=None):
    """A browser session for a new account. Each TestClient keeps its own cookies."""
    client = TestClient(app)
    res = client.post("/api/auth/signup", json={"name": username.title(), "username": username, "password": PASSWORD, "role": role, "teacher_code": code})
    assert res.status_code == 200, res.text
    return client


def new_exam(teacher):
    return teacher.post("/api/exams", json={"syllabus": SYLLABUS, "num_multiple_choice": 2, "num_short_answer": 1}).json()


def test_teacher_to_student_flow():
    app, _, messages = make_app()
    teacher, sam = signed_up(app, "teacher", "ms_rivera"), signed_up(app, "student", "sam")
    exam_id = new_exam(teacher)["id"]

    assert sam.get(f"/api/open-exams/{exam_id}").status_code == 404  # drafts are hidden from students
    teacher.post(f"/api/exams/{exam_id}/publish")

    view = sam.get(f"/api/open-exams/{exam_id}").json()
    assert all("answer_index" not in q and "rubric" not in q and "model_answer" not in q for q in view["questions"])

    result = sam.post(f"/api/open-exams/{exam_id}/submit", json={"answers": {"q1": 1, "q2": 3, "q3": "Glucose becomes pyruvate and ATP."}}).json()
    assert result["score"] == 1 + 0 + 2 and result["max_score"] == 5 and result["student"] == "Sam"
    grading_call = messages.calls[1]  # only the short answer goes to Claude
    assert len(messages.calls) == 2
    schema = grading_call["output_format"].model_json_schema()
    assert schema["$defs"]["CriterionScore"]["properties"]["criterion"]["enum"] == ["Products", "Location"]
    assert "<student_answer>" in grading_call["messages"][0]["content"]

    assert sam.post(f"/api/open-exams/{exam_id}/submit", json={"answers": {}}).status_code == 409  # one attempt
    assert sam.get(f"/api/open-exams/{exam_id}").json()["submitted"]["score"] == 3
    assert [r["title"] for r in sam.get("/api/my-results").json()] == ["Bio quiz"]
    assert sam.get("/api/student/overview").json()["open"] == []  # taken, so no longer open

    rep = teacher.get(f"/api/exams/{exam_id}/report").json()
    assert rep["submissions"] == 1
    assert rep["topics"][0]["topic"] == "Calvin cycle"  # weakest topic first

    sub_id = result["id"]
    assert teacher.patch(f"/api/submissions/{sub_id}/questions/q3", json={"points": 9}).status_code == 422
    over = teacher.patch(f"/api/submissions/{sub_id}/questions/q3", json={"points": 3, "note": "Location implied."}).json()
    assert over["score"] == 4 and over["results"][2]["source"] == "teacher"


def test_roles_guard_the_api():
    app, _, _ = make_app()
    teacher, sam, anon = signed_up(app, "teacher", "ms_rivera"), signed_up(app, "student", "sam"), TestClient(app)
    assert anon.get("/api/exams").status_code == 401
    assert sam.get("/api/exams").status_code == 403
    assert sam.post("/api/exams", json={"syllabus": SYLLABUS}).status_code == 403
    assert teacher.get("/api/student/overview").status_code == 403
    assert anon.get("/api/student/overview").status_code == 401


def test_only_the_first_teacher_signs_up_without_a_code(monkeypatch):
    app, _, _ = make_app()
    assert TestClient(app).get("/api/auth/setup").json() == {"first_teacher": True, "teacher_code_required": False}
    signed_up(app, "teacher", "first")
    body = {"name": "X", "username": "second", "password": PASSWORD, "role": "teacher"}
    assert TestClient(app).post("/api/auth/signup", json=body).status_code == 403  # closed without a code
    monkeypatch.setenv("CLASSWISE_TEACHER_CODE", "staffroom")
    assert TestClient(app).post("/api/auth/signup", json={**body, "teacher_code": "guess"}).status_code == 403
    signed_up(app, "teacher", "second", code="staffroom")


def test_login_logout_and_password_storage():
    app, store, _ = make_app()
    signed_up(app, "student", "sam")
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"username": "sam", "password": "wrong password"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "SAM", "password": PASSWORD}).json()["home"] == "/student"
    assert client.get("/api/auth/me").json()["username"] == "sam"
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    stored = store.db.execute("SELECT password_hash FROM users WHERE username = 'sam'").fetchone()[0]
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert TestClient(app).post("/api/auth/signup", json={"name": "S", "username": "sam", "password": PASSWORD, "role": "student"}).status_code == 409


def test_pages_route_by_role():
    app, _, _ = make_app()
    anon = TestClient(app, follow_redirects=False)
    assert "Sign in" in anon.get("/").text
    assert anon.get("/teacher").headers["location"] == "/?next=/teacher"
    sam = signed_up(app, "student", "sam")
    sam.follow_redirects = False
    assert sam.get("/").headers["location"] == "/student"
    assert sam.get("/teacher").headers["location"] == "/student"
    assert sam.get("/take/abc").status_code == 200
    teacher = signed_up(app, "teacher", "ms_rivera")
    teacher.follow_redirects = False
    assert teacher.get("/student").headers["location"] == "/teacher"
    assert teacher.get("/take/abc").headers["location"] == "/teacher#/exam/abc"  # teachers land in the portal
    assert teacher.get("/take/abc?preview=1").status_code == 200  # unless they ask for the preview
    assert anon.get("/static/style.css").status_code == 200


def test_editing_is_blocked_after_publish_and_validated_before():
    app, _, _ = make_app()
    teacher = signed_up(app, "teacher", "ms_rivera")
    exam = new_exam(teacher)
    body = {k: exam[k] for k in ("title", "instructions", "questions")}
    body["questions"][0]["answer_index"] = 9
    assert teacher.put(f"/api/exams/{exam['id']}", json=body).status_code == 422
    teacher.post(f"/api/exams/{exam['id']}/publish")
    body["questions"][0]["answer_index"] = 0
    assert teacher.put(f"/api/exams/{exam['id']}", json=body).status_code == 409


def test_preview_shows_student_view_of_a_draft():
    app, _, _ = make_app()
    teacher = signed_up(app, "teacher", "ms_rivera")
    exam = new_exam(teacher)
    preview = teacher.get(f"/api/exams/{exam['id']}/preview").json()
    assert len(preview["questions"]) == 3 and all("answer_index" not in q for q in preview["questions"])


def test_claude_code_backend_reads_structured_output(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text('#!/bin/sh\ncat > /dev/null\necho \'{"is_error": false, "structured_output": {"criterion_scores": [], "feedback": "ok", "needs_human_review": true}}\'\n')
    fake.chmod(0o755)
    monkeypatch.setenv("CLASSWISE_CLAUDE_BIN", str(fake))
    ai = ExamAI(backend="claude-code", model="test-model")
    assert ai.cli and ai.client is None
    grade = ai.grade_short_answer(short("q1"), "Pyruvate.")
    assert grade.feedback == "ok" and grade.needs_human_review



COURSE = {"code": "CS 340", "name": "Machine Learning", "program": "B.Tech CSE", "year_level": 3, "semester": 1, "academic_year": "2026-27"}


def test_courses_gate_who_sees_what(monkeypatch):
    app, _, _ = make_app()
    teacher = signed_up(app, "teacher", "ms_rivera")
    course = teacher.post("/api/courses", json=COURSE).json()
    exam = teacher.post("/api/exams", json={"syllabus": SYLLABUS, "num_multiple_choice": 2, "num_short_answer": 1, "course_id": course["id"]}).json()
    teacher.post(f"/api/exams/{exam['id']}/publish")
    assert exam["course"]["code"] == "CS 340"

    sam = signed_up(app, "student", "sam")
    assert sam.get(f"/api/open-exams/{exam['id']}").status_code == 404  # not enrolled yet
    assert sam.post("/api/courses/join", json={"code": "NOPE99"}).status_code == 404
    assert sam.post("/api/courses/join", json={"code": course["join_code"].lower()}).json()["code"] == "CS 340"
    assert sam.get(f"/api/open-exams/{exam['id']}").status_code == 200
    assert [e["title"] for e in sam.get("/api/student/overview").json()["open"]] == ["Bio quiz"]

    detail = teacher.get(f"/api/courses/{course['id']}").json()
    assert detail["students"] == 1 and detail["roster"][0]["username"] == "sam" and len(detail["exam_list"]) == 1

    # A second teacher cannot see or touch the first teacher's course or exams.
    monkeypatch.setenv("CLASSWISE_TEACHER_CODE", "staffroom")
    other = signed_up(app, "teacher", "mr_khan", code="staffroom")
    assert other.get(f"/api/courses/{course['id']}").status_code == 404
    assert other.get(f"/api/exams/{exam['id']}").status_code == 404
    assert other.post(f"/api/exams/{exam['id']}/close").status_code == 404
    assert other.get("/api/courses").json() == []


def test_review_queue_and_approve():
    app, store, _ = make_app()
    teacher = signed_up(app, "teacher", "ms_rivera")
    exam_id = new_exam(teacher)["id"]
    teacher.post(f"/api/exams/{exam_id}/publish")
    sam = signed_up(app, "student", "sam")
    sub = sam.post(f"/api/open-exams/{exam_id}/submit", json={"answers": {"q1": 1, "q2": 0}}).json()  # q3 blank
    # Flag one answer the way the grader would.
    results = store.get_submission(sub["id"])["results"]
    results[0]["needs_review"] = True
    store._save_results(sub["id"], results)

    queue = teacher.get("/api/review-queue").json()
    assert [(q["id"], q["flagged"]) for q in queue] == [(sub["id"], 1)]
    assert teacher.get("/api/teacher/overview").json()["needs_review"] == 1
    detail = teacher.get(f"/api/submissions/{sub['id']}").json()
    assert detail["exam"]["id"] == exam_id and "rubric" in detail["exam"]["questions"][2]
    approved = teacher.post(f"/api/submissions/{sub['id']}/approve").json()
    assert approved["reviewed_at"] and not approved["needs_review"]
    assert teacher.get("/api/review-queue").json() == []
    assert sam.post(f"/api/submissions/{sub['id']}/approve").status_code == 403


def test_student_overview_arranges_courses_by_year():
    app, store, _ = make_app()
    teacher = signed_up(app, "teacher", "ms_rivera")
    client = TestClient(app)
    client.post("/api/auth/signup", json={"name": "Sam", "username": "sam", "password": PASSWORD, "role": "student",
                                          "program": "B.Tech CSE", "year_level": 3}).raise_for_status()
    for year, sem, code in ((1, 1, "CS 101"), (3, 1, "CS 340"), (3, 2, "CS 360")):
        course = teacher.post("/api/courses", json={**COURSE, "code": code, "year_level": year, "semester": sem}).json()
        client.post("/api/courses/join", json={"code": course["join_code"]}).raise_for_status()
    years = client.get("/api/student/overview").json()["years"]
    assert [y["status"] for y in years] == ["completed", "completed", "current", "upcoming"]
    assert [c["code"] for c in years[0]["semesters"][0]["courses"]] == ["CS 101"]
    assert [[c["code"] for c in s["courses"]] for s in years[2]["semesters"]] == [["CS 340"], ["CS 360"]]
