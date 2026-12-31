"""Synchronous delivery port. Adapters run outside database transactions."""
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class SendResult:
    status: str
    result_id: str | None = None
    code: str | None = None

    def __post_init__(self):
        if self.status not in ("sent", "retry_wait", "failed", "unknown", "skipped_no_route"):
            raise ValueError("Неизвестный результат попытки отправки")


@runtime_checkable
class NotificationTransport(Protocol):
    def validate_config(self) -> bool: ...

    def health_check(self) -> bool: ...

    def send(self, chat_id: str, text: str, idempotency_key: str) -> SendResult: ...
