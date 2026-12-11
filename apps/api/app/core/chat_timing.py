from contextlib import suppress
from contextvars import ContextVar
from logging import getLogger
from time import monotonic

correlation_id: ContextVar[str | None] = ContextVar("chat_timing_id", default=None)
logger = getLogger("uvicorn.error")


def log_timing(
    stage: str, started: float, *, outcome: str = "complete", count: int | None = None,
    call_id: str | None = None, ended: float | None = None,
    model: str | None = None, profile: str | None = None,
    error_type: str | None = None, exception_class: str | None = None,
    status_code: int | None = None, error_code: str | None = None,
) -> None:
    with suppress(Exception):
        request_id = correlation_id.get()
        if request_id is not None:
            elapsed_ms = round(((monotonic() if ended is None else ended) - started) * 1000, 2)
            model_family = next(
                (family for family in ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.2", "text-only")
                 if model == family or (model and model.startswith(f"{family}-"))),
                "other" if model is not None else None,
            )
            logger.info(
                "chat_timing request_id=%s stage=%s elapsed_ms=%s outcome=%s count=%s call_id=%s "
                "model=%s profile=%s error_type=%s exception_class=%s status_code=%s error_code=%s",
                request_id, stage, elapsed_ms, outcome, count, call_id,
                model_family, profile if profile in ("low", "medium", "high") else None,
                error_type, exception_class, status_code, error_code,
            )
