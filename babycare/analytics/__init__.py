"""Structured care/growth logging and sessionized analytics engine."""
from .event_log import StructuredEventLogger
from .sessions import (
    DEFAULT_RULES,
    merge_spans,
    persist_daily_summary,
    summarize_day,
    summarize_range,
)

__all__ = [
    'DEFAULT_RULES',
    'StructuredEventLogger',
    'merge_spans',
    'persist_daily_summary',
    'summarize_day',
    'summarize_range',
]
