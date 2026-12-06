from django.contrib import admin

from .models import QueryLog


@admin.register(QueryLog)
class QueryLogAdmin(admin.ModelAdmin):
    """Read-only view of usage logs; rows are only created by the chat API."""

    list_display = ("created_at", "status", "intent", "response_ms", "retrieval_ms", "llm_ms", "sources_cited")
    list_filter = ("status", "intent", "created_at")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
