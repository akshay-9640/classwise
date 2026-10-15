"""Fills the app with fictional demo data so the portals have something to show.

    uv run classwise-seed --teacher <your teacher username>
    uv run classwise-seed --remove

Everything created here is flagged demo=1 and shown with a "Demo" label. Nothing here
was written or graded by Claude: multiple choice is scored by the app's own code, past
exams carry scores only, and short answers on open exams wait in the review queue
marked "not graded by Claude", so the teacher can try the review workflow.
"""

import argparse
import random
import secrets
import sys

from .ai import normalize
from .grading import grade_multiple_choice
from .schemas import Criterion, CriterionScore, ExamDraft, Question, QuestionResult
from .store import Store

PROGRAM = "B.Tech Computer Science and Engineering"
DEMO_STUDENT = ("demo.student", "Riya Sharma", "demo-student-2026")
OTHER_TEACHERS = ["Dr. Kavya Iyer", "Prof. Arjun Mehta", "Dr. Neha Kapoor", "Prof. Rahul Verma"]
FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Vihaan", "Isha", "Arjun", "Meera", "Rohan", "Sara", "Aditya", "Nisha", "Karan", "Pooja",
         "Dev", "Tanvi", "Yash", "Aisha", "Nikhil", "Sneha", "Omar", "Leela", "Samir", "Fatima", "Rahul", "Priya", "Zoya", "Varun"]
LAST = ["Patel", "Reddy", "Nair", "Singh", "Gupta", "Rao", "Menon", "Khan", "Joshi", "Das", "Pillai", "Bose", "Shetty", "Iqbal", "Kulkarni", "Chopra"]
SCORE_ONLY = "Scores only: detailed answers are not part of the demo data."
NOT_GRADED = "Demo data: not graded by Claude. Review the answer and set a score."


def mcq(qid, topic, prompt, options, answer, why, difficulty="medium"):
    return Question(id=qid, kind="multiple_choice", topic=topic, difficulty=difficulty, prompt=prompt, options=options,
                    answer_index=answer, model_answer=why, rubric=[], points=1)


def short(qid, topic, prompt, rubric, model_answer, difficulty="medium"):
    return Question(id=qid, kind="short_answer", topic=topic, difficulty=difficulty, prompt=prompt, options=[], answer_index=None,
                    model_answer=model_answer, rubric=[Criterion(name=n, description=d, points=p) for n, d, p in rubric], points=0)


# Hand-written demo exams for the teacher's own courses. Short-answer entries carry
# three fictional student answers: strong, partial, weak.
EXAMS = {
    "ml_unit1": (ExamDraft(title="Unit 1 Quiz: Foundations", instructions="Answer all questions. Multiple choice is 1 point each.", questions=[
        mcq("q1", "Types of learning", "Which of these is a regression problem?",
            ["Predicting whether an email is spam", "Predicting tomorrow's temperature in degrees", "Grouping customers by purchase history", "Teaching a robot to walk by trial and reward"], 1,
            "Regression predicts a continuous number; spam is classification, grouping is clustering, and trial and reward is reinforcement learning.", "easy"),
        mcq("q2", "Data preparation", "Why must the test set stay unseen until the final evaluation?",
            ["It is smaller than the training set", "So the final score estimates performance on new data", "So training runs faster", "Test data is usually noisier"], 1,
            "Any decision made by looking at the test set leaks information, so the score stops being an honest estimate."),
        mcq("q3", "Overfitting", "A model scores 99% on training data and 71% on validation data. What is most likely happening?",
            ["Underfitting", "Overfitting", "The learning rate is too small", "The validation set is too large"], 1,
            "A large gap between training and validation performance is the signature of overfitting."),
        mcq("q4", "Regularization", "How does L2 regularization reduce overfitting?",
            ["By removing training examples", "By penalizing large weights", "By adding more layers", "By raising the learning rate"], 1,
            "L2 adds the squared weights to the loss, pushing the model toward smaller, smoother weights."),
        mcq("q5", "Gradient descent", "What usually happens when the learning rate is far too large?",
            ["The loss bounces around or diverges", "Training converges more slowly but more accurately", "The model underfits by design", "Nothing, the gradient sets the step size"], 0,
            "Steps overshoot the minimum, so the loss oscillates or grows.", "hard"),
        short("q6", "Bias-variance tradeoff", "Explain the bias-variance tradeoff, and how you would tell from training and validation error which one is hurting a model.",
              [("Defines bias", "Bias as error from overly simple assumptions, leading to underfitting", 2),
               ("Defines variance", "Variance as sensitivity to the training data, leading to overfitting", 2),
               ("Diagnoses from errors", "High train and validation error means bias; low train but high validation error means variance", 2)],
              "Bias is error from a model too simple to capture the pattern, so it underfits. Variance is error from a model that reacts to noise in the training data, so it overfits. If both training and validation error are high, bias dominates; if training error is low but validation error is high, variance dominates."),
    ]), {"q6": ["Bias is when the model is too simple and underfits, so both training and validation error stay high. Variance is when it memorizes noise and overfits, so training error is low but validation error is high. Comparing the two errors tells you which one is the problem.",
                "Bias means the model is too simple and underfits. Variance is the opposite. You can look at the errors to see which one it is.",
                "Bias and variance are both errors in machine learning and you have to balance them."]}),
    "ml_unit2": (ExamDraft(title="Unit 2 Quiz: Model Evaluation", instructions="Answer all questions. Show your working for the short answer.", questions=[
        mcq("q1", "Evaluation metrics", "A dataset is 95% negative. A model always predicts negative. What is its accuracy?", ["95%", "50%", "5%", "0%"], 0,
            "It is right on every negative example, which is 95% of the data, which is why accuracy misleads on imbalanced data.", "easy"),
        mcq("q2", "Evaluation metrics", "Which formula is precision?", ["TP / (TP + FP)", "TP / (TP + FN)", "(TP + TN) / total", "TN / (TN + FP)"], 0,
            "Precision is the share of predicted positives that are truly positive."),
        mcq("q3", "Evaluation metrics", "For a cancer screening test where missing a case is very costly, which metric matters most?", ["Recall", "Precision", "Accuracy", "Specificity"], 0,
            "Recall measures how many real positives are caught; a missed case is a false negative."),
        mcq("q4", "k-Nearest Neighbors", "What does k-NN with k = 1 tend to do?",
            ["Overfit, following noise in the training data", "Underfit, ignoring local structure", "Always match a linear model", "Ignore feature scaling"], 0,
            "With one neighbor, every training point, including noisy ones, decides its own region.", "hard"),
        short("q5", "Evaluation metrics", "A confusion matrix has TP = 40, FP = 10, FN = 20, TN = 130. Compute precision and recall, then say which one you would improve for a fraud detector and why.",
              [("Precision", "Precision = 40 / 50 = 0.8", 2), ("Recall", "Recall = 40 / 60 = 0.67", 2),
               ("Justified choice", "Recall for fraud, because a missed fraud case costs more than a false alarm", 2)],
              "Precision = 40 / (40 + 10) = 0.8. Recall = 40 / (40 + 20) = 0.67. For fraud I would improve recall, because each missed fraud case is expensive, while a false alarm only costs a manual check."),
    ]), {"q5": ["Precision is 40/50 = 0.8 and recall is 40/60 = 0.67. For fraud I would raise recall because missing fraud costs much more than checking a false alarm.",
                "Precision = 0.8. Recall = 40/70 = 0.57. I would improve precision so we do not bother customers.",
                "Precision is how accurate it is, about 80%. Recall is similar. Both are important for fraud."]}),
    "ml_midterm": (ExamDraft(title="Midterm Exam", instructions="Answer all questions. You have 90 minutes.", questions=[
        mcq("q1", "Decision trees", "What usually happens as you let a decision tree grow deeper?",
            ["Training error drops and the risk of overfitting rises", "Training error rises", "The tree becomes linear", "Validation error always drops"], 0,
            "Deeper trees fit the training data more closely, which raises variance."),
        mcq("q2", "Data preparation", "Feature scaling matters most for which model?", ["k-Nearest Neighbors", "Decision trees", "A majority-class baseline", "Random guessing"], 0,
            "k-NN uses distances, so a feature with a large range dominates unless features are scaled."),
        mcq("q3", "Data preparation", "What is the validation set for?", ["Choosing hyperparameters without touching the test set", "Training the final model", "Reporting the final score", "Replacing the test set"], 0,
            "The validation set guides choices so the test set stays an honest final check."),
        short("q4", "Gradient descent", "Describe how gradient descent updates the weights of a linear regression model, including the role of the learning rate.",
              [("Gradient of the loss", "Computes the gradient of the mean squared error with respect to the weights", 2),
               ("Update rule", "Moves weights against the gradient: w = w - learning rate x gradient", 2),
               ("Learning rate", "Explains that too small is slow and too large overshoots or diverges", 2)],
              "Each step computes the gradient of the mean squared error with respect to every weight, then moves each weight a small step against it: w = w - learning rate x gradient. A tiny learning rate converges slowly; a large one overshoots and can diverge."),
    ]), {}),
    "db_quiz1": (ExamDraft(title="Quiz 1: SQL Basics", instructions="Answer all questions.", questions=[
        mcq("q1", "SQL basics", "Which clause filters groups after aggregation?", ["HAVING", "WHERE", "ORDER BY", "GROUP BY"], 0, "WHERE filters rows before grouping; HAVING filters groups after.", "easy"),
        mcq("q2", "Joins", "What does a LEFT JOIN return?", ["All rows from the left table, with NULLs where there is no match", "Only matching rows", "All rows from both tables", "Only rows with no match"], 0,
            "Unmatched left rows are kept, padded with NULLs on the right."),
        mcq("q3", "Relational model", "A primary key must be...", ["Unique and not null", "A number", "The first column", "Indexed by hand"], 0, "Uniqueness and non-null values are what identify each row.", "easy"),
        mcq("q4", "SQL basics", "How does COUNT(column) differ from COUNT(*)?", ["COUNT(column) skips NULLs in that column", "They are always equal", "COUNT(*) skips NULLs", "COUNT(column) counts distinct values"], 0,
            "COUNT(*) counts rows; COUNT(column) counts non-null values in that column.", "hard"),
        short("q5", "SQL basics", "Write a query that lists each department with the number of employees earning over 50,000, showing only departments with more than 3 such employees. Table: employees(name, department, salary).",
              [("Row filter", "WHERE salary > 50000", 2), ("Grouping", "GROUP BY department with COUNT(*)", 2), ("Group filter", "HAVING COUNT(*) > 3", 2)],
              "SELECT department, COUNT(*) FROM employees WHERE salary > 50000 GROUP BY department HAVING COUNT(*) > 3;"),
    ]), {"q5": ["SELECT department, COUNT(*) AS n FROM employees WHERE salary > 50000 GROUP BY department HAVING COUNT(*) > 3;",
                "SELECT department, COUNT(*) FROM employees WHERE salary > 50000 GROUP BY department;",
                "SELECT * FROM employees WHERE salary > 50000 AND COUNT > 3;"]}),
    "db_quiz2": (ExamDraft(title="Quiz 2: Normalization", instructions="Answer all questions.", questions=[
        mcq("q1", "Normalization", "First normal form requires...", ["Atomic values in every column", "No transitive dependencies", "A single-column primary key", "No NULLs"], 0, "1NF means no repeating groups or lists inside a column.", "easy"),
        mcq("q2", "Normalization", "A table is in second normal form when...", ["It is in 1NF and no non-key column depends on only part of a composite key", "It has no foreign keys", "Every column is indexed", "It has at most two keys"], 0,
            "2NF removes partial dependencies on a composite key."),
        mcq("q3", "Normalization", "Which is an update anomaly?", ["The same fact is stored in several rows and only some get changed", "A query returns too many rows", "An index slows inserts", "A transaction rolls back"], 0,
            "Duplicated facts drift apart when only some copies are updated."),
        short("q4", "Normalization", "Table Orders(order_id, customer_id, customer_name, product_id, quantity). Identify the normalization problem and show how you would split the table.",
              [("Identifies the dependency", "customer_name depends on customer_id, not on the order", 2), ("Customers table", "Moves customer_id and customer_name to a Customers table", 2),
               ("Keeps the link", "Orders keeps customer_id as a foreign key", 2)],
              "customer_name depends on customer_id rather than on the order, a transitive dependency that repeats names. Split into Customers(customer_id, customer_name) and Orders(order_id, customer_id, product_id, quantity) with customer_id as a foreign key."),
    ]), {"q4": ["customer_name depends on customer_id, not the order, so names repeat. Make Customers(customer_id, customer_name) and keep Orders(order_id, customer_id, product_id, quantity) with customer_id as a foreign key.",
                "The customer name is repeated in every order. Put customers in their own table.",
                "The table has too many columns, so split it into two tables."]}),
    "py_week4": (ExamDraft(title="Week 4 Quiz", instructions="Answer all questions.", questions=[
        mcq("q1", "Lists", "What is len([1, [2, 3], 4])?", ["3", "4", "2", "An error"], 0, "The inner list counts as one element.", "easy"),
        mcq("q2", "Operators", "What does print(7 // 2, 7 % 2) show?", ["3 1", "3.5 1", "3 0.5", "4 1"], 0, "// is floor division and % is the remainder."),
        mcq("q3", "Data types", "Which of these types is mutable?", ["list", "tuple", "str", "int"], 0, "Lists can be changed in place; the others cannot.", "easy"),
        mcq("q4", "Loops", "Which values does range(2, 8, 2) produce?", ["2, 4, 6", "2, 4, 6, 8", "2, 3, 4, 5, 6, 7", "4, 6, 8"], 0, "The stop value 8 is excluded."),
    ]), {}),
}


def answer_mcq(q: Question, ability: float, rng: random.Random) -> int:
    if rng.random() < ability:
        return q.answer_index
    return rng.choice([i for i in range(len(q.options)) if i != q.answer_index])


def score_short(q: Question, tier: int) -> list[CriterionScore]:
    """Teacher-set demo scores for a strong (0), partial (1), or weak (2) answer."""
    scores = []
    for i, c in enumerate(q.rubric):
        full = c.points if tier == 0 else (c.points if i == 0 else 0) if tier == 1 else (c.points // 2 if i == 0 else 0)
        scores.append(CriterionScore(criterion=c.name, points_awarded=full, justification="Demo score."))
    return scores


def take(exam: ExamDraft, texts: dict, ability: float, rng: random.Random, graded: bool) -> tuple[dict, list[QuestionResult]]:
    answers, results = {}, []
    for q in exam.questions:
        if q.kind == "multiple_choice":
            answers[q.id] = answer_mcq(q, ability, rng)
            results.append(grade_multiple_choice(q, answers[q.id]))
            continue
        tier = 0 if ability > 0.8 else 1 if ability > 0.6 else 2
        answers[q.id] = texts[q.id][tier]
        if graded:
            scores = score_short(q, tier)
            results.append(QuestionResult(question_id=q.id, points=sum(s.points_awarded for s in scores), max_points=q.points, source="teacher",
                                          feedback="Demo score set by the teacher.", criterion_scores=scores))
        else:
            results.append(QuestionResult(question_id=q.id, points=0, max_points=q.points, source="pending", feedback=NOT_GRADED, needs_review=True))
    return answers, results


def score_only(points: int, ability: float, rng: random.Random) -> list[QuestionResult]:
    earned = max(0, min(points, round(points * (ability + rng.uniform(-0.12, 0.08)))))
    return [QuestionResult(question_id="total", points=earned, max_points=points, source="teacher", feedback=SCORE_ONLY)]


def seed(store: Store, teacher_username: str) -> dict:
    teacher = store.get_user(teacher_username)
    if teacher is None or teacher["role"] != "teacher":
        sys.exit(f"No teacher account named '{teacher_username}'. Create your teacher account in the app first, then run this again.")
    if store.db.execute("SELECT 1 FROM courses WHERE demo = 1").fetchone():
        sys.exit("Demo data is already loaded. Run with --remove first to reload it.")

    rng = random.Random(2026)
    password = lambda: secrets.token_urlsafe(16)
    names = rng.sample([f"{f} {l}" for f in FIRST for l in LAST], 72)

    def cohort(names_slice, year):
        people = []
        for name in names_slice:
            username = "demo_" + name.lower().replace(" ", ".")
            user = store.create_user(username, name, "student", password(), program=PROGRAM, year_level=year, demo=True)
            people.append((user, rng.uniform(0.45, 0.97)))
        return people

    year3, year2, year1 = cohort(names[:24], 3), cohort(names[24:48], 2), cohort(names[48:], 1)
    riya = store.create_user(DEMO_STUDENT[0], DEMO_STUDENT[1], "student", DEMO_STUDENT[2], program=PROGRAM, year_level=3, demo=True)
    year3.insert(0, (riya, 0.86))
    others = {n: store.create_user("demo_" + n.split()[-1].lower() + ".teacher", n, "teacher", password(), demo=True) for n in OTHER_TEACHERS}

    def course(owner, code, name, year, sem, ay, students, section="A"):
        c = store.create_course(owner["id"], code, name, PROGRAM, year, sem, ay, section, demo=True)
        for user, _ in students:
            store.enroll(c["id"], user["id"])
        return c

    def full_exam(c, key, status, students, dates, graded, skip=()):
        exam, texts = EXAMS[key]
        exam = normalize(exam.model_copy(deep=True))
        opened = f"{dates[0]}T08:00:00+00:00" if dates else None
        exam_id = store.create_exam(exam, f"Demo exam for {c['code']} {c['name']}", "undergraduate", course_id=c["id"], status=status, demo=True, created_at=opened)
        for i, (user, ability) in enumerate(students):
            if user["username"] in skip:
                continue
            answers, results = take(exam, texts, ability, rng, graded)
            store.add_submission(exam_id, user["name"], answers, results, user_id=user["id"], created_at=f"{dates[i % len(dates)]}T10:{10 + i:02d}:00+00:00")
        return exam_id

    def scores_exam(c, title, points, students, date):
        draft = ExamDraft(title=title, instructions=SCORE_ONLY, questions=[])
        exam_id = store.create_exam(draft, "Demo data", "undergraduate", course_id=c["id"], status="closed", demo=True, created_at=f"{date}T08:00:00+00:00")
        for i, (user, ability) in enumerate(students):
            store.add_submission(exam_id, user["name"], {}, score_only(points, ability, rng), user_id=user["id"], created_at=f"{date}T09:{i % 60:02d}:00+00:00")

    # The signed-in teacher's courses: this semester across three years, plus one from last year.
    ml = course(teacher, "CS 340", "Machine Learning", 3, 1, "2026-27", year3)
    full_exam(ml, "ml_unit1", "closed", year3, ["2026-09-18"], graded=True)
    full_exam(ml, "ml_unit2", "published", year3[1:19], ["2026-10-13", "2026-10-14"], graded=False)  # Riya has not taken it yet
    full_exam(ml, "ml_midterm", "draft", [], [], graded=True)
    db = course(teacher, "CS 220", "Database Systems", 2, 1, "2026-27", year2, section="B")
    full_exam(db, "db_quiz1", "closed", year2, ["2026-09-20"], graded=True)
    full_exam(db, "db_quiz2", "published", year2[:15], ["2026-10-12", "2026-10-14"], graded=False)
    py = course(teacher, "CS 101", "Programming in Python", 1, 1, "2026-27", year1)
    full_exam(py, "py_week4", "closed", year1, ["2026-09-25"], graded=True)
    os_course = course(teacher, "CS 260", "Operating Systems", 2, 2, "2025-26", year3)
    scores_exam(os_course, "Midterm", 50, year3, "2026-03-05")
    scores_exam(os_course, "End-semester exam", 100, year3, "2026-05-02")

    # Riya's other courses, taught by other demo teachers, so her four-year view is full.
    me = [(riya, 0.86)]
    history = [
        (1, 1, "2024-25", [("CS 101", "Programming in Python", 0), ("MA 101", "Engineering Mathematics I", 1), ("PH 101", "Engineering Physics", 2)]),
        (1, 2, "2024-25", [("CS 102", "Data Structures", 0), ("MA 102", "Engineering Mathematics II", 1), ("EE 101", "Basic Electrical Engineering", 3)]),
        (2, 1, "2025-26", [("CS 201", "Discrete Mathematics", 1), ("CS 220", "Database Systems", 0), ("CS 230", "Computer Organization", 3)]),
        (2, 2, "2025-26", [("CS 250", "Design and Analysis of Algorithms", 0), ("CS 270", "Computer Networks", 2)]),
        (3, 1, "2026-27", [("CS 350", "Compiler Design", 3), ("CS 360", "Software Engineering", 2)]),
    ]
    for year, sem, ay, courses in history:
        start = int(ay[:4]) + (0 if sem == 1 else 1)
        for code, name, t in courses:
            c = course(others[OTHER_TEACHERS[t]], code, name, year, sem, ay, me)
            if ay == "2026-27":
                scores_exam(c, "Quiz 1", 20, me, "2026-09-22")
            else:
                scores_exam(c, "Midterm", 50, me, f"{start}-{'09' if sem == 1 else '03'}-15")
                scores_exam(c, "End-semester exam", 100, me, f"{start}-{'11' if sem == 1 else '05'}-20")

    return {"teacher": teacher["username"], "demo_student": DEMO_STUDENT[0], "demo_password": DEMO_STUDENT[2],
            "students": 73, "courses": store.db.execute("SELECT COUNT(*) FROM courses WHERE demo = 1").fetchone()[0]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Load or remove fictional demo data.")
    parser.add_argument("--teacher", help="your teacher username; demo courses are added to your account")
    parser.add_argument("--remove", action="store_true", help="delete all demo data")
    args = parser.parse_args()
    store = Store()
    if args.remove:
        print("Removed demo data:", store.remove_demo())
        return
    if not args.teacher:
        parser.error("pass --teacher <your teacher username>, or --remove")
    out = seed(store, args.teacher)
    print(f"Loaded demo data into {out['courses']} courses with {out['students']} fictional students.")
    print(f"Your teacher account '{out['teacher']}' now teaches CS 340, CS 220, CS 101 (this semester) and CS 260 (last year).")
    print(f"Demo student login: {out['demo_student']} / {out['demo_password']} (Year 3, two years of history).")
    print("Remove it any time with: uv run classwise-seed --remove")


if __name__ == "__main__":
    main()
