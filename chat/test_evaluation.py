# tests for the accuracy evaluation (python manage.py evaluate)
# never calls the real llm or chromadb(only fake answers and passages)
# run offline and are pretty quick
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse


from chat import evaluation, rag

TITLES = {"10050-medicare-and-you.pdf": "Medicare & You (official handbook)"}


# fake search result for grading
def passage(title="Medicare & You (official handbook)", number=1):
    p = rag.Passage(text="Part A covers hospital stays.", title=title,
                    url="https://example.com/a.pdf", page=3, distance=0.2)
    p.number = number
    return p


CASE = {
    "id": "part-a",
    "question": "What does Part A cover?",
    "required": [["hospital"], ["inpatient", "stay"]],
    "sources": ["10050-medicare-and-you.pdf"],
}

# tests for grade
class GradeTests(SimpleTestCase):
    def test_correct_cited_answer_passes(self):
        result = evaluation.grade(CASE, "Part A covers hospital stays [1].", [passage()], TITLES)
        self.assertTrue(result.passed)

    def test_missing_keyword_fails_and_says_why(self):
        result = evaluation.grade(CASE, "Part A covers inpatient care [1].", [passage()], TITLES)
        self.assertFalse(result.passed)
        self.assertFalse(result.checks["keywords"])
        self.assertIn("hospital", result.problems[0])

    def test_any_word_in_a_group_counts(self):
        result = evaluation.grade(CASE, "HOSPITAL inpatient care [1].", [passage()], TITLES)
        self.assertTrue(result.checks["keywords"])

    def test_wrong_document_retrieved_fails(self):
        result = evaluation.grade(CASE, "Hospital stays [1].", [passage(title="Other")], TITLES)
        self.assertFalse(result.checks["retrieval"])

    def test_citation_to_missing_passage_does_not_count(self):
        result = evaluation.grade(CASE, "Hospital stays [7].", [passage()], TITLES)
        self.assertFalse(result.checks["citations"])

    def test_forbidden_word_fails(self):
        case = {**CASE, "forbidden": ["$999"]}
        result = evaluation.grade(case, "Hospital stays cost $999 [1].", [passage()], TITLES)
        self.assertFalse(result.checks["forbidden"])

    def test_declined_question_must_not_cite(self):
        case = {"id": "off", "question": "Cookie recipe?",
                "required": [["medicare"]], "cited": False}
        ok = evaluation.grade(case, "I can only help with Medicare.", [], TITLES)
        bad = evaluation.grade(case, "Medicare says bake it [1].", [passage()], TITLES)
        self.assertTrue(ok.passed)
        self.assertFalse(bad.passed)

#tests for running the question like one crash doesnt stop the run
class RunEvaluationTests(SimpleTestCase):
    def test_one_crash_does_not_stop_the_run(self):
        def flaky(question):
            if "boom" in question:
                raise RuntimeError("LLM down")
            return "Hospital stays [1].", [passage()]

        cases = [{**CASE, "question": "boom"}, CASE]
        with patch.object(rag, "load_manifest",
                          return_value=[{"file": f, "title": t} for f, t in TITLES.items()]):
            results = evaluation.run_evaluation(cases, answer_fn=flaky)
        self.assertEqual(results[0].error, "LLM down")
        self.assertFalse(results[0].passed)
        self.assertTrue(results[1].passed)
        self.assertEqual(evaluation.summarize(results)["accuracy"], 0.5)

    def test_answer_question_uses_the_same_pipeline_as_ask(self):
        with patch("chat.evaluation.rag.search_conversation", return_value=[passage()]), \
             patch("chat.evaluation.classify_question", return_value="factual_lookup"), \
             patch("chat.evaluation.chat_completion", return_value="Hospital 【1†L1】") as llm:
            answer, passages = evaluation.answer_question("What does Part A cover?")
        system_prompt = llm.call_args[0][0][0]["content"]
        self.assertIn("Part A covers hospital stays.", system_prompt)
        self.assertEqual(answer, "Hospital [1]")

#question file
class GoldenSetTests(SimpleTestCase):
    #checks if file is valid
    def test_shipped_question_file_is_valid(self):
        # catches typos like a source file name that isn't in sources.json
        cases = evaluation.load_cases()
        self.assertGreaterEqual(len(cases), 10)

# command tests
class EvaluateCommandTests(SimpleTestCase):
    def fake_results(self, passed):
        result = evaluation.CaseResult("x", "q", answer="a", checks={"keywords": passed})
        return [result]

    def test_command_reports_and_passes(self):
        out = StringIO()
        with patch("chat.evaluation.run_evaluation", return_value=self.fake_results(True)):
            call_command("evaluate", stdout=out)
        self.assertIn("1/1 passed", out.getvalue())

    def test_command_fails_below_threshold(self):
        with patch("chat.evaluation.run_evaluation", return_value=self.fake_results(False)):
            with self.assertRaises(CommandError):
                call_command("evaluate", stdout=StringIO())

class AccuracyPageTests(TestCase):
    # the developer page with the Run button, and the endpoint it calls per question
    def setUp(self):
        developer = get_user_model().objects.create_user(
            "dev", password="pw", is_staff=True)
        self.client.force_login(developer)

    def test_visitors_cannot_run_questions(self):
        self.client.logout()
        response = self.client.post(reverse("run_accuracy_case", args=["part-a-coverage"]))
        self.assertEqual(response.status_code, 403)

    def test_page_lists_every_known_question(self):
        response = self.client.get(reverse("accuracy_results"))
        self.assertContains(response, "Run accuracy test")
        for case in evaluation.load_cases():
            self.assertContains(response, case["question"])

    @patch("chat.evaluation.answer_question")
    def test_run_endpoint_grades_one_question(self, fake_answer):
        fake_answer.return_value = (
            "Part A covers inpatient hospital stays [1].",
            [passage(title="Medicare & You (official handbook)")],
        )
        response = self.client.post(reverse("run_accuracy_case", args=["part-a-coverage"]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("passed", response.json())
        fake_answer.assert_called_once()

    def test_unknown_question_is_404(self):
        response = self.client.post(reverse("run_accuracy_case", args=["nope"]))
        self.assertEqual(response.status_code, 404)