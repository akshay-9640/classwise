"""HTTP API and the browser pages.

Everyone signs in on one page and is routed by the role on their account:
teachers to the admin portal at /teacher, students to /student. Teachers manage
only their own courses (plus exams not in any course). Students see exams only for
courses they are enrolled in. Answer keys and rubrics leave the server only
through teacher routes. Sessions are an HttpOnly cookie.
"""

import hmac
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .ai import AIError, ExamAI, exam_problems, normalize
from .grading import grade_submission, report
from .schemas import ExamDraft, ExamSpec
from .store import SESSION_DAYS, Store

WEB = Path(__file__).parent / "web"
STUDENT_FIELDS = ("id", "kind", "topic", "prompt", "options", "points")
COOKIE = "classwise_session"
HOME = {"teacher": "/teacher", "student": "/student"}


class Override(BaseModel):
    points: float
    note: str = ""


class Login(BaseModel):
    username: str
    password: str


class Signup(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(pattern="^(teacher|student)$")
    teacher_code: str | None = None
    program: str | None = Field(default=None, max_length=120)
    year_level: int | None = Field(default=None, ge=1, le=4)


class Answers(BaseModel):
    answers: dict[str, str | int]


class NewExam(ExamSpec):
    course_id: str | None = None


class NewCourse(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=120)
    program: str = Field(min_length=1, max_length=120)
    year_level: int = Field(ge=1, le=4)
    semester: int = Field(ge=1, le=2)
    academic_year: str = Field(pattern=r"^\d{4}-\d{2}$")
    section: str = Field(default="A", max_length=10)


class JoinCourse(BaseModel):
    code: str = Field(min_length=4, max_length=12)


class ExamCourse(BaseModel):
    course_id: str | None


def student_view(exam: dict) -> dict:
    return {
        "id": exam["id"],
        "title": exam["title"],
        "instructions": exam["instructions"],
        "course": exam["course"] and {k: exam["course"][k] for k in ("code", "name")},
        "questions": [{k: q[k] for k in STUDENT_FIELDS} for q in exam["questions"]],
    }


def create_app(store: Store | None = None, ai: ExamAI | None = None) -> FastAPI:
    app = FastAPI(title="Classwise")
    store = store or Store()
    state = {"ai": ai}

    def get_ai() -> ExamAI:
        if state["ai"] is None:
            state["ai"] = ExamAI()
        return state["ai"]

    def current_user(request: Request) -> dict | None:
        token = request.cookies.get(COOKIE)
        return store.session_user(token) if token else None

    def require(role: str):
        def dependency(request: Request) -> dict:
            user = current_user(request)
            if user is None:
                raise HTTPException(401, "Sign in first")
            if user["role"] != role:
                raise HTTPException(403, f"Only {role}s can do that")
            return user
        return dependency

    teacher = require("teacher")
    student = require("student")

    def own_course(course_id: str, user: dict) -> dict:
        course = store.get_course(course_id)
        if course is None or course["teacher_id"] != user["id"]:
            raise HTTPException(404, "Course not found")
        return course

    def managed_exam(exam_id: str, user: dict) -> dict:
        """An exam this teacher may manage: one in their course, or one not in any course."""
        exam = store.get_exam(exam_id)
        if exam is None or (exam["course"] and exam["course"]["teacher_id"] != user["id"]):
            raise HTTPException(404, "Exam not found")
        return exam

    def managed_submission(sub_id: str, user: dict) -> dict:
        sub = store.get_submission(sub_id)
        if sub is None:
            raise HTTPException(404, "Submission not found")
        managed_exam(sub["exam_id"], user)
        return sub

    def visible_exam(exam_id: str, user: dict) -> dict:
        """An exam this student may see: not in a course, or in a course they are enrolled in."""
        exam = store.get_exam(exam_id)
        if exam is None or (exam["course_id"] and not store.is_enrolled(exam["course_id"], user["id"])):
            raise HTTPException(404, "Exam not found")
        return exam

    # Pages
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    def page(name: str, request: Request, role: str):
        """Serves a page, or sends the visitor to sign in (or to their own home) first."""
        user = current_user(request)
        if user is None:
            return RedirectResponse(f"/?next={request.url.path}", status_code=303)
        if user["role"] != role:
            return RedirectResponse(HOME[user["role"]], status_code=303)
        return FileResponse(WEB / f"{name}.html")

    @app.get("/")
    def login_page(request: Request):
        user = current_user(request)
        return RedirectResponse(HOME[user["role"]], status_code=303) if user else FileResponse(WEB / "login.html")

    @app.get("/teacher")
    def teacher_page(request: Request):
        return page("teacher", request, "teacher")

    @app.get("/student")
    def student_home(request: Request):
        return page("student", request, "student")

    @app.get("/take/{exam_id}")
    def take_page(exam_id: str, request: Request):
        user = current_user(request)
        if user and user["role"] == "teacher":
            # Teachers see an exam link as a student preview only when they ask for one.
            if "preview" in request.query_params:
                return FileResponse(WEB / "take.html")
            return RedirectResponse(f"/teacher#/exam/{exam_id}", status_code=303)
        return page("take", request, "student")

    # Accounts
    @app.get("/api/auth/setup")
    def setup():
        no_teacher = store.count_teachers() == 0
        return {"first_teacher": no_teacher, "teacher_code_required": not no_teacher}

    def start_session(response: Response, request: Request, user: dict) -> dict:
        token = store.create_session(user["id"])
        response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https")
        return {**user, "home": HOME[user["role"]]}

    @app.post("/api/auth/signup")
    def signup(body: Signup, request: Request, response: Response):
        if body.role == "teacher" and store.count_teachers() > 0:
            code = os.environ.get("CLASSWISE_TEACHER_CODE")
            if not code:
                raise HTTPException(403, "Teacher sign-up is closed. Ask the person who runs this app to set a teacher code.")
            if not hmac.compare_digest(body.teacher_code or "", code):
                raise HTTPException(403, "That teacher code is not right")
        extra = {"program": body.program, "year_level": body.year_level} if body.role == "student" else {}
        try:
            user = store.create_user(body.username, body.name, body.role, body.password, **extra)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return start_session(response, request, user)

    @app.post("/api/auth/login")
    def login(body: Login, request: Request, response: Response):
        user = store.authenticate(body.username, body.password)
        if user is None:
            raise HTTPException(401, "Username or password is not right")
        return start_session(response, request, user)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        token = request.cookies.get(COOKIE)
        if token:
            store.delete_session(token)
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(request: Request):
        user = current_user(request)
        if user is None:
            raise HTTPException(401, "Sign in first")
        return {**user, "home": HOME[user["role"]]}

    # Teacher: overview, courses, review
    @app.get("/api/teacher/overview")
    def overview(user: dict = Depends(teacher)):
        courses = store.list_courses(user["id"])
        subs = store.teacher_submissions(user["id"])
        flagged = [s for s in subs if s["needs_review"]]
        students = {r["id"] for c in courses for r in store.course_detail(c["id"])["roster"]}
        summary = lambda s: {k: s[k] for k in ("id", "exam_id", "title", "course_code", "student", "score", "max_score", "percent", "needs_review", "created_at")}
        return {
            "courses": len(courses), "students": len(students),
            "open_exams": sum(c["open_exams"] for c in courses) + sum(e["status"] == "published" and not e["course_id"] for e in store.list_exams(teacher_id=user["id"])),
            "needs_review": len(flagged),
            "review": [summary(s) for s in flagged[:6]],
            "recent": [summary(s) for s in subs[:8]],
            "current": [c for c in courses if c["academic_year"] == (courses[0]["academic_year"] if courses else None)],
        }

    @app.get("/api/courses")
    def list_courses(user: dict = Depends(teacher)):
        return store.list_courses(user["id"])

    @app.post("/api/courses")
    def create_course(body: NewCourse, user: dict = Depends(teacher)):
        return store.create_course(user["id"], **body.model_dump())

    @app.get("/api/courses/{course_id}")
    def course_detail(course_id: str, user: dict = Depends(teacher)):
        own_course(course_id, user)
        return store.course_detail(course_id)

    @app.get("/api/review-queue")
    def review_queue(user: dict = Depends(teacher)):
        return [{k: s[k] for k in ("id", "exam_id", "title", "course_code", "student", "score", "max_score", "percent", "created_at")}
                | {"flagged": sum(r["needs_review"] for r in s["results"])}
                for s in store.teacher_submissions(user["id"]) if s["needs_review"]]

    @app.get("/api/submissions/{sub_id}")
    def submission_detail(sub_id: str, user: dict = Depends(teacher)):
        sub = managed_submission(sub_id, user)
        return {**sub, "exam": store.get_exam(sub["exam_id"])}

    @app.post("/api/submissions/{sub_id}/approve")
    def approve(sub_id: str, user: dict = Depends(teacher)):
        managed_submission(sub_id, user)
        return store.approve_submission(sub_id)

    @app.patch("/api/submissions/{sub_id}/questions/{question_id}")
    def override(sub_id: str, question_id: str, body: Override, user: dict = Depends(teacher)):
        managed_submission(sub_id, user)
        try:
            return store.override_result(sub_id, question_id, body.points, body.note)
        except KeyError:
            raise HTTPException(404, "Submission or question not found")
        except ValueError as e:
            raise HTTPException(422, str(e))

    # Teacher: exams
    @app.post("/api/exams")
    def generate(spec: NewExam, user: dict = Depends(teacher)):
        if spec.num_multiple_choice + spec.num_short_answer == 0:
            raise HTTPException(422, "Ask for at least one question")
        if spec.course_id:
            own_course(spec.course_id, user)
        try:
            draft = get_ai().generate_exam(ExamSpec(**spec.model_dump(exclude={"course_id"})))
        except AIError as e:
            raise HTTPException(502, str(e))
        return store.get_exam(store.create_exam(draft, spec.syllabus, spec.level, course_id=spec.course_id))

    @app.get("/api/exams")
    def list_exams(user: dict = Depends(teacher)):
        return store.list_exams(teacher_id=user["id"])

    @app.get("/api/exams/{exam_id}")
    def get_exam(exam_id: str, user: dict = Depends(teacher)):
        return managed_exam(exam_id, user)

    @app.get("/api/exams/{exam_id}/preview")
    def preview(exam_id: str, user: dict = Depends(teacher)):
        """The student view of any exam, drafts included, for the teacher's preview."""
        return student_view(managed_exam(exam_id, user))

    @app.put("/api/exams/{exam_id}")
    def edit_exam(exam_id: str, draft: ExamDraft, user: dict = Depends(teacher)):
        if managed_exam(exam_id, user)["status"] != "draft":
            raise HTTPException(409, "Only drafts can be edited")
        draft = normalize(draft)
        problems = exam_problems(draft)
        if problems:
            raise HTTPException(422, "; ".join(problems))
        store.update_exam(exam_id, draft)
        return store.get_exam(exam_id)

    @app.put("/api/exams/{exam_id}/course")
    def move_exam(exam_id: str, body: ExamCourse, user: dict = Depends(teacher)):
        managed_exam(exam_id, user)
        if body.course_id:
            own_course(body.course_id, user)
        store.set_exam_course(exam_id, body.course_id)
        return store.get_exam(exam_id)

    @app.post("/api/exams/{exam_id}/publish")
    def publish(exam_id: str, user: dict = Depends(teacher)):
        managed_exam(exam_id, user)
        store.set_status(exam_id, "published")
        return store.get_exam(exam_id)

    @app.post("/api/exams/{exam_id}/close")
    def close(exam_id: str, user: dict = Depends(teacher)):
        managed_exam(exam_id, user)
        store.set_status(exam_id, "closed")
        return store.get_exam(exam_id)

    @app.get("/api/exams/{exam_id}/submissions")
    def submissions(exam_id: str, user: dict = Depends(teacher)):
        managed_exam(exam_id, user)
        return store.list_submissions(exam_id)

    @app.get("/api/exams/{exam_id}/report")
    def class_report(exam_id: str, user: dict = Depends(teacher)):
        managed_exam(exam_id, user)
        return report(store.get_draft(exam_id), store.list_submissions(exam_id))

    # Student
    def own_result(sub: dict) -> dict:
        return {k: sub[k] for k in ("id", "exam_id", "student", "score", "max_score", "percent", "results", "created_at", "reviewed_at")}

    @app.get("/api/student/overview")
    def student_overview(user: dict = Depends(student)):
        return {"user": user, **store.student_overview(user)}

    @app.post("/api/courses/join")
    def join(body: JoinCourse, user: dict = Depends(student)):
        course = store.course_by_code(body.code)
        if course is None:
            raise HTTPException(404, "No course has that code. Check it with your teacher.")
        store.enroll(course["id"], user["id"])
        return {k: course[k] for k in ("id", "code", "name", "teacher")}

    @app.get("/api/my-results")
    def my_results(user: dict = Depends(student)):
        return [{**own_result(s), "title": s["title"]} for s in store.user_submissions(user["id"])]

    @app.get("/api/open-exams/{exam_id}")
    def take(exam_id: str, user: dict = Depends(student)):
        exam = visible_exam(exam_id, user)
        done = store.user_submission(exam_id, user["id"])
        if done:
            return {**student_view(exam), "submitted": own_result(done)}
        if exam["status"] != "published":
            raise HTTPException(404, "Exam not found")
        return student_view(exam)

    @app.post("/api/open-exams/{exam_id}/submit")
    def submit(exam_id: str, body: Answers, user: dict = Depends(student)):
        exam = visible_exam(exam_id, user)
        if exam["status"] != "published":
            raise HTTPException(409, "This exam is not accepting submissions")
        if store.user_submission(exam_id, user["id"]):
            raise HTTPException(409, "You have already submitted this exam")
        results = grade_submission(store.get_draft(exam_id), body.answers, get_ai())
        return own_result(store.add_submission(exam_id, user["name"], body.answers, results, user_id=user["id"]))

    return app
