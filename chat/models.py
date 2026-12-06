"""
Database models for the chatbot.

QueryLog (Story: administrator usage logs) records one row per question the
chatbot handles, so administrators can see how much it is used and how fast it
answers. For privacy, the question and answer text are never stored: older
adults may type personal health details into their questions.
"""
from django.db import models


class QueryLog(models.Model):
    STATUS_OK = "ok"
    STATUS_RETRIEVAL_ERROR = "retrieval_error"
    STATUS_LLM_ERROR = "llm_error"
    STATUS_CHOICES = [
        (STATUS_OK, "Answered"),
        (STATUS_RETRIEVAL_ERROR, "Search error"),
        (STATUS_LLM_ERROR, "Model error"),
    ]

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    # Timings in milliseconds. retrieval_ms / llm_ms are empty when that step never ran.
    response_ms = models.PositiveIntegerField(help_text="Total time to handle the question.")
    retrieval_ms = models.PositiveIntegerField(null=True, blank=True, help_text="Document search time.")
    llm_ms = models.PositiveIntegerField(null=True, blank=True, help_text="Classification + answer time.")
    intent = models.CharField(max_length=30, blank=True)
    passages_found = models.PositiveSmallIntegerField(default=0)
    sources_cited = models.PositiveSmallIntegerField(default=0)
    # Distinct titles of the documents the answer cited (no question or answer text).
    cited_documents = models.JSONField(default=list, blank=True)
    # Keyed hash of the visitor's session, used only to count unique visitors.
    session_hash = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def intent_label(self):
        """'factual_lookup' -> 'Factual lookup', for display."""
        return self.intent.replace("_", " ").capitalize() if self.intent else "Not classified"

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M:%S} {self.status} ({self.response_ms} ms)"
