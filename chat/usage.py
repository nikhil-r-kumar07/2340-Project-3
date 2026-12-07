"""
Usage logging and statistics (Story: administrator usage logs).

- log_query: saves one QueryLog row for a handled question. Never raises, so
  a logging problem can't break the chat.
- usage_summary: totals, response times, and per-day counts for the
  administrator dashboard.

No question or answer text is stored or shown.
"""
import logging
import math
from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.crypto import salted_hmac

from . import rag
from .models import QueryLog

logger = logging.getLogger(__name__)

# (value for ?range=, button label, how far back; None means all time)
USAGE_RANGES = [
    ("24h", "Last 24 hours", timedelta(hours=24)),
    ("7d", "Last 7 days", timedelta(days=7)),
    ("30d", "Last 30 days", timedelta(days=30)),
    ("all", "All time", None),
]
DEFAULT_RANGE = "7d"
RECENT_PER_PAGE = 25


def session_hash(request):
    """A keyed hash of the session key: counts unique visitors without identifying them."""
    if not request.session.session_key:
        request.session.save()
    return salted_hmac(
        "chat.usage.session", request.session.session_key, algorithm="sha256",
    ).hexdigest()


def log_query(request, *, status, response_ms, retrieval_ms=None, llm_ms=None,
              intent="", passages_found=0, sources=()):
    """Save one usage row. `sources` are the cited sources returned to the visitor."""
    try:
        QueryLog.objects.create(
            status=status,
            response_ms=response_ms,
            retrieval_ms=retrieval_ms,
            llm_ms=llm_ms,
            intent=intent,
            passages_found=passages_found,
            sources_cited=len(sources),
            cited_documents=list(dict.fromkeys(source["title"] for source in sources)),
            session_hash=session_hash(request),
        )
    except Exception:
        logger.warning("Could not save the usage log entry", exc_info=True)


def elapsed_ms(start, end):
    """Milliseconds between two time.perf_counter() readings."""
    return round((end - start) * 1000)


def percentile(sorted_values, pct):
    """Nearest-rank percentile of an already-sorted list (None when empty)."""
    if not sorted_values:
        return None
    rank = math.ceil(pct / 100 * len(sorted_values))
    return sorted_values[max(rank, 1) - 1]


def usage_summary(range_key=DEFAULT_RANGE, page=1):
    ranges = {key: delta for key, _, delta in USAGE_RANGES}
    if range_key not in ranges:
        range_key = DEFAULT_RANGE

    logs = QueryLog.objects.all()
    if ranges[range_key] is not None:
        logs = logs.filter(created_at__gte=timezone.now() - ranges[range_key])

    total = logs.count()
    errors = logs.exclude(status=QueryLog.STATUS_OK).count()
    slow_ms = settings.SLOW_RESPONSE_MS
    slow = logs.filter(response_ms__gt=slow_ms).count()
    response_times = sorted(logs.values_list("response_ms", flat=True))
    averages = logs.aggregate(
        response=Avg("response_ms"),
        retrieval=Avg("retrieval_ms"),
        llm=Avg("llm_ms"),
    )

    per_day = (
        logs.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(
            queries=Count("id"),
            avg_ms=Avg("response_ms"),
            slow=Count("id", filter=Q(response_ms__gt=slow_ms)),
        )
        .order_by("-day")
    )
    status_labels = dict(QueryLog.STATUS_CHOICES)
    by_status = [
        {"label": status_labels.get(row["status"], row["status"]), "count": row["count"]}
        for row in logs.values("status").annotate(count=Count("id")).order_by("-count")
    ]
    by_intent = [
        {"label": QueryLog(intent=row["intent"]).intent_label, "count": row["count"]}
        for row in logs.values("intent").annotate(count=Count("id")).order_by("-count")
    ]

    answered = logs.filter(status=QueryLog.STATUS_OK).count()

    return {
        "range": range_key,
        "ranges": [(key, label) for key, label, _ in USAGE_RANGES],
        "total": total,
        "unique_sessions": logs.exclude(session_hash="").values("session_hash").distinct().count(),
        "avg_response_ms": _round(averages["response"]),
        "p95_response_ms": percentile(response_times, 95),
        "avg_retrieval_ms": _round(averages["retrieval"]),
        "avg_llm_ms": _round(averages["llm"]),
        "errors": errors,
        "error_rate": round(errors / total * 100, 1) if total else 0,
        "slow_threshold_ms": slow_ms,
        "slow": slow,
        "slow_rate": round(slow / total * 100, 1) if total else 0,
        "no_passages": logs.filter(status=QueryLog.STATUS_OK, passages_found=0).count(),
        "per_day": [{**row, "avg_ms": _round(row["avg_ms"])} for row in per_day],
        "by_status": by_status,
        "by_intent": by_intent,
        "cited_documents": cited_documents(logs, answered),
        "recent": Paginator(logs.order_by("-created_at"), RECENT_PER_PAGE).get_page(page),
    }


def cited_documents(logs, answered):
    """How many answers cited each document, including catalog documents never cited."""
    counts = Counter()
    for titles in logs.filter(status=QueryLog.STATUS_OK).values_list("cited_documents", flat=True):
        counts.update(titles or [])
    try:
        for source in rag.load_manifest():
            counts.setdefault(source["title"], 0)
    except Exception:
        logger.warning("Could not read the source catalog for usage stats", exc_info=True)
    rows = sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))
    return [
        {
            "title": title,
            "answers": count,
            "share": round(count / answered * 100) if answered else 0,
        }
        for title, count in rows
    ]


def _round(value):
    return None if value is None else round(value)
