"""
Accuracy testing against known questions.

We keep a set of Medicare questions whose correct answers we already
know (eval_questions.json). For each one we run the REAL pipeline, the
same steps the /ask endpoint uses (search ChromaDB, pick the intent, build the
grounded prompt, call the LLM), and then grade the answer with simple checks:

  1. retrieval  - did search find a passage from the document that holds the answer?
  2. keywords   - does the answer contain the key facts?
  3. forbidden  - does the answer avoid things it must never say?
  4. citations  - does it cite a real passage like [1] or a citation that is off topic (won't cite anything)?

Run:  python manage.py evaluate
"""
import json
import re
import time
from dataclasses import dataclass, field

from django.conf import settings

from . import rag
from .llm import chat_completion
from .prompts import build_system_prompt, classify_question
from .views import normalize_citations

CITATION_PATTERN = re.compile(r"\[(\d+)\]")


def default_cases_path():
    return settings.DATA_DIR / "eval_questions.json"

@dataclass
class CaseResult:
    case_id: str
    question: str
    answer: str = ""
    checks: dict = field(default_factory=dict)  # check name -> True/False
    problems: list = field(default_factory=list)  # plain-English reasons it failed
    retrieved: list = field(default_factory=list)  # titles search returned
    error: str = ""

    @property
    def passed(self):
        return not self.error and all(self.checks.values())
# load and validate questions
def load_cases(path=None):
    # reads question file and checks every question is set up correctly
    path = path or default_cases_path()
    with open(path, encoding="utf-8") as f:
        cases = json.load(f)

    known_files = {source["file"] for source in rag.load_manifest()}
    seen_ids = set()
    for case in cases:
        case_id = case.get("id")
        if not case_id or not case.get("question"):
            raise ValueError(f"Every case needs an 'id' and a 'question': {case}")
        if case_id in seen_ids:
            raise ValueError(f"Duplicate case id: {case_id}")
        seen_ids.add(case_id)
        if not case.get("required"):
            raise ValueError(f"{case_id}: 'required' must list at least one keyword group.")
        unknown = set(case.get("sources", [])) - known_files
        if unknown:
            raise ValueError(f"{case_id}: sources not in data/sources.json: {sorted(unknown)}")
    return cases

def answer_question(question):
    #ask for fresh chat and then do the search, intent, prompt, llm
    passages = rag.search_conversation(question)
    intent = classify_question(question, None, completion=chat_completion)
    rag.number_sources(passages)
    messages = [
        {"role": "system", "content": build_system_prompt(passages, intent)},
        {"role": "user", "content": question},
    ]
    answer = normalize_citations(chat_completion(messages))
    return answer, passages

#grading
def grade(case, answer, passages, titles_by_file):
    #grades based on one answer. doesnt do network calls for testing
    result = CaseResult(case_id=case["id"], question=case["question"], answer=answer)
    result.retrieved = [p.title for p in passages]
    text = answer.casefold()
    # 1. retrieval: at least one passage came from an expected doc
    expected_files = case.get("sources", [])
    if expected_files:
        expected_titles = {titles_by_file[f] for f in expected_files}
        hit = any(p.title in expected_titles for p in passages)
        result.checks["retrieval"] = hit
        if not hit:
            result.problems.append(
                f"search did not return any of {sorted(expected_titles)}"
            )
    # 2. keywords: every group should have an alternative in the answer
    missing = [
        group for group in case["required"]
        if not any(word.casefold() in text for word in group)
    ]
    result.checks["keywords"] = not missing
    for group in missing:
        result.problems.append(f"answer is missing one of {group}")

    # 3. check for forbidden: answers that shouldn't appear
    said = [word for word in case.get("forbidden", []) if word.casefold() in text]
    result.checks["forbidden"] = not said
    for word in said:
        result.problems.append(f"answer should not say '{word}'")
    # 4. check for citations: only numbers that cite a real passage
    valid_numbers = {p.number for p in passages}
    cited = {int(n) for n in CITATION_PATTERN.findall(answer)} & valid_numbers
    if case.get("cited", True):
        result.checks["citations"] = bool(cited)
        if not cited:
            result.problems.append("answer has no citation to a retrieved passage")
    else:
        result.checks["citations"] = not cited
        if cited:
            result.problems.append("answer cites sources for a question it should decline")
    return result
#ask every question in the evaluation and grade. one wrong answer won't stop the whole thing
def run_evaluation(cases, answer_fn=None, delay=0):
    answer_fn = answer_fn or answer_question
    titles_by_file = {source["file"]: source["title"] for source in rag.load_manifest()}
    results = []
    for index, case in enumerate(cases):
        if delay and index:
            time.sleep(delay)
        try:
            answer, passages = answer_fn(case["question"])
        except Exception as error:  # LLM down, ChromaDB missing, etc.
            results.append(CaseResult(case["id"], case["question"], error=str(error)))
            continue
        results.append(grade(case, answer, passages, titles_by_file))
    return results
#summary of results
def summarize(results):
    total = len(results)
    passed = sum(r.passed for r in results)
    with_retrieval = [r for r in results if "retrieval" in r.checks]
    retrieval_hits = sum(r.checks["retrieval"] for r in with_retrieval)
    return {
        "total": total,
        "passed": passed,
        "accuracy": passed / total if total else 0.0,
        "retrieval_hit_rate": (
            retrieval_hits / len(with_retrieval) if with_retrieval else 0.0
        ),
    }