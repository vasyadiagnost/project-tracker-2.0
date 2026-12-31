"""MAX Sender 1.0.0 offline contract. No login, browser, file or live send path."""

import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Protocol

from project_tracker.domain.transport import SendResult

# max_sender/text.py, session.normalize_chat_url and sender._parts from the
# approved archive. Source hashes are recorded in docs/engineering/MAX_AUDIT.md.
MAX_SENDER_NOTICE = """MIT License

Copyright (c) 2026 vasyadiagnost

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def _units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


_LINE_ENDS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def _starts(value: str) -> list[int]:
    """Начала групп символов. Сохраняем CRLF и распространённые составные эмодзи."""
    starts = []
    regional_count = 0
    previous = ""
    for index, char in enumerate(value):
        code = ord(char)
        regional = 0x1F1E6 <= code <= 0x1F1FF
        if not index or previous in _LINE_ENDS or char in _LINE_ENDS:
            joined = previous == "\r" and char == "\n"
        else:
            joined = (
                previous == "\u200d"
                or char == "\u200d"
                or unicodedata.category(char).startswith("M")
                or 0x1F3FB <= code <= 0x1F3FF
                or 0xE0020 <= code <= 0xE007F
                or (regional and regional_count % 2 == 1)
            )
        if not joined:
            starts.append(index)
        regional_count = regional_count + 1 if regional else 0
        previous = char
    return starts


def _bodies(value: str, starts: list[int], limit: int) -> list[str]:
    # Идём от конца, чтобы не оставить последней части одни пробелы.
    # В очередях только границы, после которых остаток уже можно разбить.
    right = first_nonspace = len(value)
    possible = deque([(right, 0)])
    lines = deque([(right, 0)])
    next_break = {}
    units = 0
    for start in reversed(starts):
        group = value[start:right]
        right = start
        if not group.isspace():
            first_nonspace = start
        units += _units(group)
        for queue in (possible, lines):
            while queue and units - queue[0][1] > limit:
                queue.popleft()
        if not possible:
            break
        if possible[0][0] > first_nonspace:
            preferred = lines if lines and lines[0][0] > first_nonspace else possible
            next_break[start] = preferred[0][0]
            possible.append((start, units))
            if start and value[start - 1] in _LINE_ENDS:
                lines.append((start, units))

    if 0 not in next_break:
        raise ValueError("Лимит не позволяет разбить текст без пустых частей и потерь")
    bodies = []
    start = 0
    while start < len(value):
        end = next_break[start]
        bodies.append(value[start:end])
        start = end
    return bodies


def split_message(value: str, max_chars: int = 3500) -> list[str]:
    """Разбить текст по строкам, при необходимости внутри длинной строки.

    Лимит в единицах UTF-16 включает заголовок «Часть i/N» и перевод строки.
    Для всех частей резервируется длина самого длинного заголовка. Одна
    часть возвращается без заголовка. Пробелы и переводы строк сохраняются.
    Пустой или целиком пробельный текст даёт []. Если при таком резерве
    невозможно получить непустые части, возникает ValueError.

    Сохраняются пары CRLF, флаги, сочетания с ZWJ и модификаторами тона
    кожи. Полный алгоритм границ графем Unicode не реализован.
    """
    if not isinstance(value, str):
        raise TypeError("Ожидается строка")
    if not isinstance(max_chars, int) or isinstance(max_chars, bool):
        raise TypeError("Лимит должен быть целым числом")
    if max_chars < 1:
        raise ValueError("Лимит должен быть положительным")
    if not value or value.isspace():
        return []
    if _units(value) <= max_chars:
        return [value]

    starts = _starts(value)
    digits = 1
    while True:
        limit = max_chars - _units("Часть /\n") - 2 * digits
        bodies = _bodies(value, starts, limit)
        total = len(bodies)
        if len(str(total)) <= digits:
            return [
                f"Часть {index}/{total}\n{body}"
                for index, body in enumerate(bodies, 1)
            ]
        digits = len(str(total))


def normalize_chat_url(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"https://web\.max\.ru/(?:0|-?[1-9][0-9]*)/?", value
    ):
        raise ValueError("Нужен точный адрес чата https://web.max.ru/<число>.")
    return value.rstrip("/")


def valid_chat_id(chat_id: object) -> bool:
    """Same explicit route contract as max_sender.session, including the string '0'."""
    return isinstance(chat_id, str) and re.fullmatch(r"0|-?[1-9][0-9]*", chat_id) is not None


def _chat_url(chat_id: str) -> str:
    # IDs are identity strings. Reject whitespace and URL aliases including trailing slashes.
    if not valid_chat_id(chat_id):
        raise ValueError("Нужен точный строковый ID чата MAX")
    return normalize_chat_url("https://web.max.ru/" + chat_id)


@dataclass(frozen=True, slots=True)
class MaxConfig:
    """Explicit, previously confirmed routes for a single preview context."""

    confirmed_chat_ids: frozenset[str] = field(default_factory=frozenset, repr=False)

    def __post_init__(self):
        if not isinstance(self.confirmed_chat_ids, frozenset):
            raise TypeError("Нужен неизменяемый набор маршрутов MAX")
        for chat_id in self.confirmed_chat_ids:
            _chat_url(chat_id)


@dataclass(frozen=True, slots=True)
class MaxPreview:
    chat_url: str = field(repr=False)
    parts: tuple[str, ...] = field(repr=False)


class MaxPreviewError(ValueError):
    def __init__(self, result: SendResult):
        self.result = result
        super().__init__(result.code)


class _SenderResult(Protocol):
    dry_run: bool
    text_parts: int
    attachment_count: int
    completed_count: int
    delivery_checked: bool


class PortableSender(Protocol):
    """Narrow subset of the approved module, injected only for an offline comparison."""

    def MaxSenderConfig(self, *, chat_url: str) -> object: ...

    def send_text_messages_to_max_chat(
        self, messages: str, config: object, *, dry_run: bool,
        before_send: Callable[[], bool | None],
    ) -> _SenderResult: ...


def _deny() -> bool:
    return False


def _check_sender(sender: PortableSender, preview: MaxPreview, text: str) -> None:
    try:
        # The pinned sender defaults storage_state_path to None. No credentials
        # are loaded, and dry_run returns before opening a page or writing a draft.
        cfg = sender.MaxSenderConfig(chat_url=preview.chat_url)
        result = sender.send_text_messages_to_max_chat(
            text, cfg, dry_run=True, before_send=_deny,
        )
        if (result.dry_run is not True or result.completed_count != 0
                or result.delivery_checked is not False):
            failure = SendResult("unknown", code="max_unverified")
        elif result.text_parts != len(preview.parts) or result.attachment_count != 0:
            failure = SendResult("failed", code="max_contract")
        else:
            return
    except Exception as exc:
        # Never pass exception messages, the URL or browser state to the outbox.
        if (getattr(exc, "attempted", None) is False
                and getattr(exc, "completed_count", None) == 0
                and getattr(exc, "stage", None) in ("prepare", "browser", "navigation")):
            failure = SendResult("failed", code="max_unavailable")
        else:
            failure = SendResult("unknown", code="max_unverified")
    raise MaxPreviewError(failure)


@dataclass(frozen=True, slots=True)
class MaxTransport:
    config: MaxConfig = field(default_factory=MaxConfig, repr=False)
    sender: PortableSender | None = field(default=None, repr=False)

    def validate_config(self) -> bool:
        """Local route validation only. Health separately gates real delivery."""
        return bool(self.config.confirmed_chat_ids)

    def health_check(self) -> bool:
        # The approved donor lacks secure session storage and an acceptance receipt.
        return False

    def preview(self, chat_id: str, text: str) -> MaxPreview:
        if not isinstance(chat_id, str) or chat_id not in self.config.confirmed_chat_ids:
            raise MaxPreviewError(SendResult("skipped_no_route", code="no_route"))
        if not isinstance(text, str) or not text.strip():
            raise MaxPreviewError(SendResult("failed", code="empty_text"))
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            parts = tuple(split_message(normalized))
        except ValueError:
            raise MaxPreviewError(SendResult("failed", code="max_invalid_text")) from None
        preview = MaxPreview(_chat_url(chat_id), parts)
        if self.sender is not None:
            _check_sender(self.sender, preview, normalized)
        return preview

    def send(self, chat_id: str, text: str, idempotency_key: str) -> SendResult:
        # The key remains in the local outbox. The donor has no idempotency parameter.
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            return SendResult("failed", code="empty_key")
        try:
            self.preview(chat_id, text)
        except MaxPreviewError as exc:
            return exc.result
        return SendResult("failed", code="max_live_disabled")
