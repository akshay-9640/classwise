"""SQLite storage. Exams and results are stored as JSON next to a few indexed columns."""

import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .auth import hash_password, new_token, token_hash, verify_password
from .schemas import ExamDraft, QuestionResult

DEFAULT_DB = os.environ.get("CLASSWISE_DB", str(Path.home() / ".classwise" / "classwise.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS exams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    syllabus TEXT NOT NULL,
    level TEXT NOT NULL,
    exam_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    exam_id TEXT NOT NULL REFERENCES exams(id),
    student TEXT NOT NULL,
    answers_json TEXT NOT NULL,
    results_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS submissions_exam ON submissions(exam_id);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('teacher', 'student')),
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    program TEXT NOT NULL,
    year_level INTEGER NOT NULL CHECK (year_level BETWEEN 1 AND 4),
    semester INTEGER NOT NULL CHECK (semester IN (1, 2)),
    academic_year TEXT NOT NULL,
    section TEXT NOT NULL DEFAULT 'A',
    teacher_id TEXT NOT NULL REFERENCES users(id),
    join_code TEXT NOT NULL UNIQUE,
    demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS enrollments (
    course_id TEXT NOT NULL REFERENCES courses(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY (course_id, user_id)
);
"""
SESSION_DAYS = 7
PUBLIC_USER = ("id", "username", "name", "role", "program", "year_level")
# Columns added after the first release; older databases get them on startup.
MIGRATIONS = {
    "submissions": {"user_id": "TEXT", "reviewed_at": "TEXT"},
    "exams": {"course_id": "TEXT", "demo": "INTEGER NOT NULL DEFAULT 0"},
    "users": {"program": "TEXT", "year_level": "INTEGER", "demo": "INTEGER NOT NULL DEFAULT 0"},
}
JOIN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _totals(results: list[dict]) -> dict:
    # Answers still waiting for a grade are left out of the score until they have one.
    graded = [r for r in results if r["source"] != "pending"]
    earned = sum(r["points"] for r in graded)
    possible = sum(r["max_points"] for r in graded)
    return {
        "score": earned,
        "max_score": possible,
        "percent": round(100 * earned / possible, 1) if possible else 0.0,
        "pending": len(results) - len(graded),
        "needs_review": any(r["needs_review"] for r in results),
    }


class Store:
    def __init__(self, path: str = DEFAULT_DB):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for column, decl in columns.items():
                if column not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        self.db.execute("CREATE INDEX IF NOT EXISTS submissions_user ON submissions(exam_id, user_id)")
        self.db.execute("CREATE INDEX IF NOT EXISTS exams_course ON exams(course_id)")
        self.db.commit()

    # Accounts
    def create_user(self, username: str, name: str, role: str, password: str,
                    program: str | None = None, year_level: int | None = None, demo: bool = False) -> dict:
        user = {"id": uuid.uuid4().hex[:10], "username": username.strip().lower(), "name": name.strip(), "role": role,
                "program": program, "year_level": year_level}
        try:
            self.db.execute(
                "INSERT INTO users (id, username, name, role, password_hash, created_at, program, year_level, demo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user["id"], user["username"], user["name"], role, hash_password(password), _now(), program, year_level, int(demo)),
            )
        except sqlite3.IntegrityError:
            raise ValueError("That username is taken")
        self.db.commit()
        return user

    def get_user(self, username: str) -> dict | None:
        row = self.db.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
        return {k: row[k] for k in PUBLIC_USER} if row else None

    def authenticate(self, username: str, password: str) -> dict | None:
        row = self.db.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
        if row is None:
            verify_password(password, hash_password("timing-equalizer"))  # same work whether or not the user exists
            return None
        return {k: row[k] for k in PUBLIC_USER} if verify_password(password, row["password_hash"]) else None

    def count_teachers(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM users WHERE role = 'teacher'").fetchone()[0]

    def create_session(self, user_id: str) -> str:
        token = new_token()
        expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
        self.db.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)", (token_hash(token), user_id, expires))
        self.db.commit()
        return token

    def session_user(self, token: str) -> dict | None:
        row = self.db.execute(
            "SELECT u.id, u.username, u.name, u.role, u.program, u.year_level FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at > ?",
            (token_hash(token), _now()),
        ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
        self.db.commit()

    # Courses
    def create_course(self, teacher_id: str, code: str, name: str, program: str, year_level: int, semester: int,
                      academic_year: str, section: str = "A", demo: bool = False) -> dict:
        course_id = uuid.uuid4().hex[:10]
        for _ in range(20):
            join_code = "".join(secrets.choice(JOIN_ALPHABET) for _ in range(6))
            try:
                self.db.execute(
                    """INSERT INTO courses (id, code, name, program, year_level, semester, academic_year, section, teacher_id, join_code, demo, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (course_id, code.strip(), name.strip(), program.strip(), year_level, semester, academic_year.strip(), section.strip() or "A",
                     teacher_id, join_code, int(demo), _now()),
                )
                break
            except sqlite3.IntegrityError:
                continue
        self.db.commit()
        return self.get_course(course_id)

    def get_course(self, course_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT c.*, u.name AS teacher FROM courses c JOIN users u ON u.id = c.teacher_id WHERE c.id = ?", (course_id,)
        ).fetchone()
        return dict(row) if row else None

    def _course_stats(self, course: dict) -> dict:
        exams = self.list_exams(course_id=course["id"])
        subs = [s for e in exams for s in self.list_submissions(e["id"])]
        students = self.db.execute("SELECT COUNT(*) FROM enrollments WHERE course_id = ?", (course["id"],)).fetchone()[0]
        return {
            **course,
            "students": students,
            "exams": len(exams),
            "open_exams": sum(e["status"] == "published" for e in exams),
            "needs_review": sum(s["needs_review"] for s in subs),
            "average": round(sum(s["percent"] for s in subs) / len(subs), 1) if subs else None,
        }

    def list_courses(self, teacher_id: str) -> list[dict]:
        rows = self.db.execute(
            """SELECT c.*, u.name AS teacher FROM courses c JOIN users u ON u.id = c.teacher_id WHERE c.teacher_id = ?
               ORDER BY c.academic_year DESC, c.semester DESC, c.year_level, c.code""", (teacher_id,)
        )
        return [self._course_stats(dict(r)) for r in rows]

    def course_detail(self, course_id: str) -> dict:
        course = self._course_stats(self.get_course(course_id))
        exams = self.list_exams(course_id=course_id)
        subs_by_user: dict[str, list] = {}
        for e in exams:
            for sub in self.list_submissions(e["id"]):
                subs_by_user.setdefault(sub["user_id"], []).append(sub)
        roster = []
        for r in self.db.execute(
            "SELECT u.id, u.name, u.username, u.demo FROM enrollments en JOIN users u ON u.id = en.user_id WHERE en.course_id = ? ORDER BY u.name", (course_id,)
        ):
            subs = subs_by_user.get(r["id"], [])
            roster.append({**dict(r), "submissions": len(subs),
                           "average": round(sum(s["percent"] for s in subs) / len(subs), 1) if subs else None})
        return {**course, "exam_list": exams, "roster": roster}

    def enroll(self, course_id: str, user_id: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO enrollments (course_id, user_id) VALUES (?, ?)", (course_id, user_id))
        self.db.commit()

    def is_enrolled(self, course_id: str, user_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM enrollments WHERE course_id = ? AND user_id = ?", (course_id, user_id)).fetchone() is not None

    def course_by_code(self, join_code: str) -> dict | None:
        row = self.db.execute("SELECT id FROM courses WHERE join_code = ?", (join_code.strip().upper(),)).fetchone()
        return self.get_course(row["id"]) if row else None

    # Exams
    def create_exam(self, draft: ExamDraft, syllabus: str, level: str, course_id: str | None = None,
                    status: str = "draft", demo: bool = False, created_at: str | None = None) -> str:
        exam_id = uuid.uuid4().hex[:10]
        self.db.execute(
            "INSERT INTO exams (id, title, syllabus, level, exam_json, status, created_at, course_id, demo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (exam_id, draft.title, syllabus, level, draft.model_dump_json(), status, created_at or _now(), course_id, int(demo)),
        )
        self.db.commit()
        return exam_id

    def _exam_row(self, row) -> dict:
        exam = json.loads(row["exam_json"])
        course = self.get_course(row["course_id"]) if row["course_id"] else None
        return {"id": row["id"], "status": row["status"], "level": row["level"], "syllabus": row["syllabus"],
                "created_at": row["created_at"], "course_id": row["course_id"], "demo": bool(row["demo"]),
                "course": {k: course[k] for k in ("id", "code", "name", "teacher_id")} if course else None, **exam}

    def get_exam(self, exam_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
        return self._exam_row(row) if row else None

    def get_draft(self, exam_id: str) -> ExamDraft | None:
        row = self.db.execute("SELECT exam_json FROM exams WHERE id = ?", (exam_id,)).fetchone()
        return ExamDraft.model_validate_json(row["exam_json"]) if row else None

    def list_exams(self, status: str | None = None, course_id: str | None = None, teacher_id: str | None = None) -> list[dict]:
        """Exams with submission counts. teacher_id limits to that teacher's courses plus exams not in any course."""
        query = """SELECT e.id, e.title, e.status, e.level, e.created_at, e.course_id, e.demo, c.code AS course_code,
                          COUNT(s.id) AS submissions
                   FROM exams e LEFT JOIN courses c ON c.id = e.course_id LEFT JOIN submissions s ON s.exam_id = e.id"""
        where, args = [], []
        if status:
            where.append("e.status = ?"); args.append(status)
        if course_id:
            where.append("e.course_id = ?"); args.append(course_id)
        if teacher_id:
            where.append("(c.teacher_id = ? OR e.course_id IS NULL)"); args.append(teacher_id)
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " GROUP BY e.id ORDER BY e.created_at DESC"
        return [{**dict(r), "demo": bool(r["demo"])} for r in self.db.execute(query, args)]

    def update_exam(self, exam_id: str, draft: ExamDraft) -> None:
        self.db.execute("UPDATE exams SET title = ?, exam_json = ? WHERE id = ?", (draft.title, draft.model_dump_json(), exam_id))
        self.db.commit()

    def set_status(self, exam_id: str, status: str) -> None:
        self.db.execute("UPDATE exams SET status = ? WHERE id = ?", (status, exam_id))
        self.db.commit()

    def set_exam_course(self, exam_id: str, course_id: str | None) -> None:
        self.db.execute("UPDATE exams SET course_id = ? WHERE id = ?", (course_id, exam_id))
        self.db.commit()

    # Submissions
    def add_submission(self, exam_id: str, student: str, answers: dict, results: list[QuestionResult],
                       user_id: str | None = None, created_at: str | None = None) -> dict:
        sub_id = uuid.uuid4().hex[:10]
        self.db.execute(
            "INSERT INTO submissions (id, exam_id, student, answers_json, results_json, created_at, user_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sub_id, exam_id, student, json.dumps(answers), json.dumps([r.model_dump() for r in results]), created_at or _now(), user_id),
        )
        self.db.commit()
        return self.get_submission(sub_id)

    def _submission_row(self, row) -> dict:
        results = json.loads(row["results_json"])
        return {
            "id": row["id"],
            "exam_id": row["exam_id"],
            "student": row["student"],
            "user_id": row["user_id"],
            "created_at": row["created_at"],
            "reviewed_at": row["reviewed_at"],
            "answers": json.loads(row["answers_json"]),
            "results": results,
            **_totals(results),
        }

    def get_submission(self, sub_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM submissions WHERE id = ?", (sub_id,)).fetchone()
        return self._submission_row(row) if row else None

    def list_submissions(self, exam_id: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM submissions WHERE exam_id = ? ORDER BY created_at", (exam_id,))
        return [self._submission_row(r) for r in rows]

    def user_submission(self, exam_id: str, user_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM submissions WHERE exam_id = ? AND user_id = ?", (exam_id, user_id)).fetchone()
        return self._submission_row(row) if row else None

    def user_submissions(self, user_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT s.*, e.title FROM submissions s JOIN exams e ON e.id = s.exam_id WHERE s.user_id = ? ORDER BY s.created_at DESC", (user_id,)
        )
        return [{**self._submission_row(r), "title": r["title"]} for r in rows]

    def teacher_submissions(self, teacher_id: str) -> list[dict]:
        """Every submission on exams this teacher manages, newest first, with exam and course labels."""
        rows = self.db.execute(
            """SELECT s.*, e.title, c.code AS course_code FROM submissions s JOIN exams e ON e.id = s.exam_id
               LEFT JOIN courses c ON c.id = e.course_id WHERE c.teacher_id = ? OR e.course_id IS NULL
               ORDER BY s.created_at DESC""", (teacher_id,)
        )
        return [{**self._submission_row(r), "title": r["title"], "course_code": r["course_code"]} for r in rows]

    def _save_results(self, sub_id: str, results: list[dict], reviewed: bool = False) -> dict:
        if reviewed:
            self.db.execute("UPDATE submissions SET results_json = ?, reviewed_at = ? WHERE id = ?", (json.dumps(results), _now(), sub_id))
        else:
            self.db.execute("UPDATE submissions SET results_json = ? WHERE id = ?", (json.dumps(results), sub_id))
        self.db.commit()
        return self.get_submission(sub_id)

    def override_result(self, sub_id: str, question_id: str, points: float, note: str) -> dict:
        """Teacher override: replaces the score for one question and clears its review flag."""
        sub = self.get_submission(sub_id)
        if sub is None:
            raise KeyError(sub_id)
        for r in sub["results"]:
            if r["question_id"] == question_id:
                if not 0 <= points <= r["max_points"]:
                    raise ValueError(f"points must be between 0 and {r['max_points']}")
                r.update(points=points, source="teacher", needs_review=False)
                if note:
                    r["feedback"] = note
                break
        else:
            raise KeyError(question_id)
        return self._save_results(sub_id, sub["results"])

    def approve_submission(self, sub_id: str) -> dict:
        """Teacher accepts the grading as it stands: clears every review flag and stamps the review time."""
        sub = self.get_submission(sub_id)
        if sub is None:
            raise KeyError(sub_id)
        for r in sub["results"]:
            r["needs_review"] = False
            if r["source"] == "pending":  # approving an ungraded answer settles it at 0
                r.update(source="teacher", points=0)
        return self._save_results(sub_id, sub["results"], reviewed=True)

    # Student view: every course they are enrolled in, arranged by year and semester.
    def student_overview(self, user: dict) -> dict:
        rows = self.db.execute(
            """SELECT c.*, u.name AS teacher FROM enrollments en JOIN courses c ON c.id = en.course_id
               JOIN users u ON u.id = c.teacher_id WHERE en.user_id = ? ORDER BY c.year_level, c.semester, c.code""", (user["id"],)
        )
        mine = {s["exam_id"]: s for s in self.user_submissions(user["id"])}
        current = user.get("year_level") or 1
        years = {y: {"year": y, "academic_year": None, "status": "completed" if y < current else "current" if y == current else "upcoming",
                     "semesters": {1: [], 2: []}} for y in range(1, 5)}
        open_exams = []
        for row in rows:
            course = dict(row)
            exams = []
            for e in self.list_exams(course_id=course["id"]):
                if e["status"] == "draft":
                    continue
                sub = mine.get(e["id"])
                has_detail = bool(self.get_draft(e["id"]).questions)
                exams.append({"id": e["id"], "title": e["title"], "status": e["status"], "taken": sub is not None,
                              "score": sub["score"] if sub else None, "max_score": sub["max_score"] if sub else None,
                              "percent": sub["percent"] if sub else None, "detail": has_detail})
                if e["status"] == "published" and sub is None:
                    open_exams.append({"id": e["id"], "title": e["title"], "course_code": course["code"], "course_name": course["name"]})
            taken = [x["percent"] for x in exams if x["taken"]]
            year = years[course["year_level"]]
            year["academic_year"] = year["academic_year"] or course["academic_year"]
            year["semesters"][course["semester"]].append({
                "id": course["id"], "code": course["code"], "name": course["name"], "teacher": course["teacher"],
                "section": course["section"], "academic_year": course["academic_year"], "demo": bool(course["demo"]),
                "average": round(sum(taken) / len(taken), 1) if taken else None, "exams": exams,
            })
        for y in years.values():
            y["semesters"] = [{"semester": n, "courses": cs} for n, cs in y["semesters"].items()]
            scores = [c["average"] for s in y["semesters"] for c in s["courses"] if c["average"] is not None]
            y["average"] = round(sum(scores) / len(scores), 1) if scores else None
        return {"open": open_exams, "years": list(years.values())}

    # Demo data
    def remove_demo(self) -> dict:
        demo_courses = [r["id"] for r in self.db.execute("SELECT id FROM courses WHERE demo = 1")]
        demo_exams = [r["id"] for r in self.db.execute("SELECT id FROM exams WHERE demo = 1")]
        demo_users = [r["id"] for r in self.db.execute("SELECT id FROM users WHERE demo = 1")]
        q = lambda ids: ",".join("?" * len(ids))
        if demo_exams:
            self.db.execute(f"DELETE FROM submissions WHERE exam_id IN ({q(demo_exams)})", demo_exams)
            self.db.execute(f"DELETE FROM exams WHERE id IN ({q(demo_exams)})", demo_exams)
        if demo_courses:
            self.db.execute(f"DELETE FROM enrollments WHERE course_id IN ({q(demo_courses)})", demo_courses)
            self.db.execute(f"DELETE FROM courses WHERE id IN ({q(demo_courses)})", demo_courses)
        if demo_users:
            self.db.execute(f"DELETE FROM submissions WHERE user_id IN ({q(demo_users)})", demo_users)
            self.db.execute(f"DELETE FROM enrollments WHERE user_id IN ({q(demo_users)})", demo_users)
            self.db.execute(f"DELETE FROM sessions WHERE user_id IN ({q(demo_users)})", demo_users)
            self.db.execute(f"DELETE FROM users WHERE id IN ({q(demo_users)})", demo_users)
        self.db.commit()
        return {"courses": len(demo_courses), "exams": len(demo_exams), "users": len(demo_users)}
