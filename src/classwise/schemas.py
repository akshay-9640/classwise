"""Data shapes shared by the API, the MCP server, and the Claude calls.

The models Claude fills in (ExamDraft, AnswerGrade) are passed to the API as
structured-output schemas, so they avoid defaults and keep every field required.
"""

from typing import Literal

from pydantic import BaseModel, Field

Difficulty = Literal["easy", "medium", "hard"]
QuestionKind = Literal["multiple_choice", "short_answer"]


# What the teacher asks for.
class ExamSpec(BaseModel):
    syllabus: str = Field(min_length=20, max_length=60_000)
    title: str | None = None
    level: str = "undergraduate"
    num_multiple_choice: int = Field(default=5, ge=0, le=30)
    num_short_answer: int = Field(default=2, ge=0, le=10)


# What Claude writes back for an exam.
class Criterion(BaseModel):
    name: str
    description: str
    points: int


class Question(BaseModel):
    id: str
    kind: QuestionKind
    topic: str
    difficulty: Difficulty
    prompt: str
    options: list[str]
    answer_index: int | None
    model_answer: str
    rubric: list[Criterion]
    points: int


class ExamDraft(BaseModel):
    title: str
    instructions: str
    questions: list[Question]


# What Claude writes back when grading one short answer.
class CriterionScore(BaseModel):
    criterion: str
    points_awarded: int
    justification: str


class AnswerGrade(BaseModel):
    criterion_scores: list[CriterionScore]
    feedback: str
    needs_human_review: bool


# What the app stores per question after grading.
class QuestionResult(BaseModel):
    question_id: str
    points: float
    max_points: int
    source: Literal["auto", "ai", "teacher", "pending"]
    feedback: str
    criterion_scores: list[CriterionScore] = []
    needs_review: bool = False
