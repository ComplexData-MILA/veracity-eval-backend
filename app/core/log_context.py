"""Tags every log line with the check it belongs to, so concurrent chat sessions can be told apart in the logs.

`set_check("claim 1a2b3c4d")` at the start of a request; the root handler's filter adds it to each record as `check`
(asyncio tasks inherit it, so search, LLM and cache lines carry it too). Lines outside a request show "-".
"""

import logging
from contextvars import ContextVar

_check: ContextVar[str] = ContextVar("check", default="-")


def set_check(label: str) -> None:
    _check.set(label)


def short_id(value) -> str:
    return str(value)[:8]


class CheckFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.check = _check.get()
        return True
