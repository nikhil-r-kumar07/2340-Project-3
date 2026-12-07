"""
Tests for administrator usage logs.

The model and search are faked, so no API key or ingest is needed.
"""
import json
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import rag
from .llm import LLMError
from .models import QueryLog
from .usage import percentile, usage_summary

QUESTION = "My SSN is 123-45-6789, does Part B cover my diabetes?"


def fake_passage(title="Medicare & You", page=5):
    return rag.Passage(
        text="Part B covers doctor visits.",
        title=title,
        url=f"https://www.medicare.gov/publications/{title}.pdf",
        page=page,
        distance=0.2,
    )


def make_log(age=timedelta(0), **fields):
    """Create a QueryLog row as if it had been saved `age` ago."""
    defaults = {"status": QueryLog.STATUS_OK, "response_ms": 1000, "intent": "factual_lookup", "passages_found": 3}
    log = QueryLog.objects.create(**{**defaults, **fields})
    QueryLog.objects.filter(pk=log.pk).update(created_at=timezone.now() - age)
    return log


class QueryLoggingTests(TestCase):
    def setUp(self):
        patcher = patch("chat.views.rag.search_conversation", return_value=[fake_passage()])
        self.mock_search = patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, question=QUESTION):
        return self.client.post(
            reverse("ask"),
            data=json.dumps({"question": question}),
            content_type="application/json",
        )

    @patch("chat.views.chat_completion", side_effect=["explanation", "Part B covers it [1]."])
    def test_successful_answer_is_logged(self, mock_llm):
        response = self.ask()

        self.assertEqual(response.status_code, 200)
        log = QueryLog.objects.get()
        self.assertEqual(log.status, QueryLog.STATUS_OK)
        self.assertEqual(log.intent, "explanation")
        self.assertEqual(log.passages_found, 1)
        self.assertEqual(log.sources_cited, 1)
        self.assertIsNotNone(log.retrieval_ms)
        self.assertIsNotNone(log.llm_ms)
        self.assertGreaterEqual(log.response_ms, log.retrieval_ms)
        self.assertEqual(len(log.session_hash), 64)

    @patch("chat.views.time.perf_counter", side_effect=[10.0, 10.25, 11.0, 11.1])
    @patch("chat.views.chat_completion", side_effect=["factual_lookup", "Part B covers it [1]."])
    def test_pipeline_timings_measure_the_expected_stages(self, mock_llm, perf_counter):
        response = self.ask()

        self.assertEqual(response.status_code, 200)
        log = QueryLog.objects.get()
        self.assertEqual(log.retrieval_ms, 250)
        self.assertEqual(log.llm_ms, 750)
        self.assertEqual(log.response_ms, 1100)

    @patch("chat.views.chat_completion", return_value="See [1], [2] and [3].")
    def test_cited_document_titles_are_logged_once_each(self, mock_llm):
        self.mock_search.return_value = [
            fake_passage("Medicare & You", page=5),
            fake_passage("Medicare & You", page=9),
            fake_passage("Medicare Costs", page=2),
            fake_passage("Choosing a Medigap Policy", page=1),
        ]
        self.ask()

        log = QueryLog.objects.get()
        self.assertEqual(log.sources_cited, 3)
        self.assertEqual(log.cited_documents, ["Medicare & You", "Medicare Costs"])

    @patch("chat.views.chat_completion", return_value="Answer")
    def test_same_visitor_gets_same_session_hash(self, mock_llm):
        self.ask()
        self.ask()
        self.assertEqual(QueryLog.objects.values("session_hash").distinct().count(), 1)
        self.assertNotIn(self.client.session.session_key, QueryLog.objects.first().session_hash)

    def test_retrieval_failure_is_logged(self):
        self.mock_search.side_effect = RuntimeError("chroma down")
        response = self.ask()

        self.assertEqual(response.status_code, 503)
        log = QueryLog.objects.get()
        self.assertEqual(log.status, QueryLog.STATUS_RETRIEVAL_ERROR)
        self.assertIsNone(log.llm_ms)

    @patch("chat.views.chat_completion", side_effect=LLMError("down"))
    def test_llm_failure_is_logged(self, mock_llm):
        response = self.ask()

        self.assertEqual(response.status_code, 503)
        log = QueryLog.objects.get()
        self.assertEqual(log.status, QueryLog.STATUS_LLM_ERROR)
        self.assertEqual(log.passages_found, 1)
        self.assertEqual(log.sources_cited, 0)

    def test_invalid_questions_are_not_logged(self):
        self.ask("   ")
        self.ask("a" * 1001)
        self.assertEqual(QueryLog.objects.count(), 0)

    @patch("chat.views.chat_completion", return_value="Answer")
    def test_logging_failure_does_not_break_chat(self, mock_llm):
        with patch("chat.usage.QueryLog.objects.create", side_effect=RuntimeError("db locked")):
            response = self.ask()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], "Answer")

    @patch("chat.views.chat_completion", return_value="Part B covers it [1].")
    def test_question_and_answer_text_are_never_stored(self, mock_llm):
        self.ask()
        row = QueryLog.objects.values().get()
        stored = " ".join(str(value) for value in row.values())
        self.assertNotIn("123-45-6789", stored)
        self.assertNotIn("diabetes", stored)
        self.assertNotIn("Part B covers it", stored)


class UsageSummaryTests(TestCase):
    def test_summary_numbers(self):
        make_log(response_ms=100, session_hash="a")
        make_log(response_ms=300, session_hash="a", intent="explanation")
        make_log(response_ms=500, session_hash="b", status=QueryLog.STATUS_LLM_ERROR)
        make_log(response_ms=700, session_hash="c", passages_found=0)

        summary = usage_summary("7d")

        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["unique_sessions"], 3)
        self.assertEqual(summary["avg_response_ms"], 400)
        self.assertEqual(summary["p95_response_ms"], 700)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["error_rate"], 25.0)
        self.assertEqual(summary["no_passages"], 1)
        self.assertEqual(summary["per_day"][0]["queries"], 4)
        self.assertEqual({row["label"]: row["count"] for row in summary["by_intent"]},
                         {"Factual lookup": 3, "Explanation": 1})

    def test_range_filter_excludes_older_logs(self):
        make_log(age=timedelta(hours=1))
        make_log(age=timedelta(days=3))
        make_log(age=timedelta(days=20))
        make_log(age=timedelta(days=60))

        self.assertEqual(usage_summary("24h")["total"], 1)
        self.assertEqual(usage_summary("7d")["total"], 2)
        self.assertEqual(usage_summary("30d")["total"], 3)
        self.assertEqual(usage_summary("all")["total"], 4)
        self.assertEqual(usage_summary("bogus")["range"], "7d")

    def test_per_day_counts_are_grouped_newest_first(self):
        make_log(age=timedelta(days=2))
        make_log(age=timedelta(days=2))
        make_log()

        per_day = usage_summary("7d")["per_day"]
        self.assertEqual([row["queries"] for row in per_day], [1, 2])

    @override_settings(SLOW_RESPONSE_MS=500)
    def test_slow_responses_are_counted_above_the_threshold(self):
        make_log(response_ms=100)
        make_log(response_ms=500)
        make_log(response_ms=501)
        make_log(response_ms=2000, status=QueryLog.STATUS_LLM_ERROR)

        summary = usage_summary("7d")

        self.assertEqual(summary["slow_threshold_ms"], 500)
        self.assertEqual(summary["slow"], 2)
        self.assertEqual(summary["slow_rate"], 50.0)
        self.assertEqual(summary["per_day"][0]["slow"], 2)

    def test_empty_summary(self):
        summary = usage_summary()
        self.assertEqual(summary["total"], 0)
        self.assertIsNone(summary["avg_response_ms"])
        self.assertIsNone(summary["p95_response_ms"])
        self.assertEqual(summary["error_rate"], 0)
        self.assertEqual(summary["slow_rate"], 0)

    @patch("chat.usage.rag.load_manifest", return_value=[
        {"title": "Medicare & You"}, {"title": "Medicare Costs"}, {"title": "Choosing a Medigap Policy"},
    ])
    def test_most_cited_documents(self, load_manifest):
        make_log(cited_documents=["Medicare & You", "Medicare Costs"])
        make_log(cited_documents=["Medicare & You"])
        make_log(cited_documents=[])
        make_log(cited_documents=["Removed Guide"])
        make_log(status=QueryLog.STATUS_LLM_ERROR, cited_documents=["Medicare Costs"])

        rows = usage_summary("7d")["cited_documents"]

        self.assertEqual(rows, [
            {"title": "Medicare & You", "answers": 2, "share": 50},
            {"title": "Medicare Costs", "answers": 1, "share": 25},
            {"title": "Removed Guide", "answers": 1, "share": 25},
            {"title": "Choosing a Medigap Policy", "answers": 0, "share": 0},
        ])

    @patch("chat.usage.rag.load_manifest", side_effect=OSError("missing"))
    def test_most_cited_documents_without_catalog(self, load_manifest):
        make_log(cited_documents=["Medicare & You"])
        rows = usage_summary("7d")["cited_documents"]
        self.assertEqual(rows, [{"title": "Medicare & You", "answers": 1, "share": 100}])

    def test_percentile(self):
        values = list(range(1, 101))
        self.assertEqual(percentile(values, 95), 95)
        self.assertEqual(percentile([42], 95), 42)
        self.assertIsNone(percentile([], 95))


@patch("chat.views.rag.get_collection")
class UsageDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.admin = users.create_user("administrator", password="pw", is_superuser=True)
        cls.developer = users.create_user("developer", password="pw", is_staff=True)
        cls.visitor = users.create_user("visitor", password="pw")

    def test_only_administrators_can_see_usage(self, get_collection):
        self.assertEqual(self.client.get(reverse("administrator_dashboard")).status_code, 403)
        for user in (self.developer, self.visitor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("administrator_dashboard")).status_code, 403)

    def test_dashboard_shows_usage_stats(self, get_collection):
        get_collection.return_value.count.return_value = 5
        make_log(response_ms=1234, sources_cited=2, cited_documents=["Medicare Costs"])
        self.client.force_login(self.admin)

        response = self.client.get(reverse("administrator_dashboard"), {"range": "24h"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Usage and performance")
        self.assertContains(response, "1234 ms")
        self.assertContains(response, "Factual lookup")
        self.assertContains(response, "Most cited documents")
        self.assertContains(response, "Medicare Costs")
        self.assertContains(response, 'href="?range=24h#usage" aria-current="page"')

    @override_settings(SLOW_RESPONSE_MS=5000)
    def test_dashboard_flags_slow_and_failed_queries(self, get_collection):
        get_collection.return_value.count.return_value = 0
        make_log(response_ms=9000)
        make_log(response_ms=200, status=QueryLog.STATUS_RETRIEVAL_ERROR)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("administrator_dashboard"))

        self.assertContains(response, "Slow responses (1)")
        self.assertContains(response, '9000 ms <span class="usage-flag">Slow</span>')
        self.assertContains(response, '<tr class="usage-row-error">')
        self.assertContains(response, "<strong>5000 ms</strong> count as slow")
        self.assertNotContains(response, '200 ms <span class="usage-flag">')

    def test_dashboard_with_no_logs(self, get_collection):
        get_collection.return_value.count.return_value = 0
        self.client.force_login(self.admin)

        response = self.client.get(reverse("administrator_dashboard"))

        self.assertContains(response, "No questions have been asked in this time range yet.")

    def test_recent_queries_are_paginated(self, get_collection):
        get_collection.return_value.count.return_value = 0
        for _ in range(30):
            make_log()
        self.client.force_login(self.admin)

        first = self.client.get(reverse("administrator_dashboard"))
        second = self.client.get(reverse("administrator_dashboard"), {"page": 2})

        self.assertEqual(len(first.context["usage"]["recent"]), 25)
        self.assertContains(first, "Page 1 of 2")
        self.assertEqual(len(second.context["usage"]["recent"]), 5)


class PruneLogsCommandTests(TestCase):
    def test_deletes_only_old_logs(self):
        make_log(age=timedelta(days=100))
        recent = make_log(age=timedelta(days=10))

        out = StringIO()
        call_command("prune_logs", "--days", "90", stdout=out)

        self.assertEqual(list(QueryLog.objects.all()), [recent])
        self.assertIn("Deleted 1", out.getvalue())
