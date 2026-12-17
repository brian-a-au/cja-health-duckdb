"""Text from Adobe made safe to print in a terminal."""

import unicodedata
from typing import Any

# Characters that would move the cursor, start a new line or turn the text around in a terminal:
# controls, line and paragraph separators, and the marks that change the direction of text.
_UNSAFE_CATEGORIES = ("Cc", "Zl", "Zp")
_DIRECTION_MARKS = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def whole(value: Any) -> Any:
    """The value of a JSON answer with each lone half of a character pair as U+FFFD.

    JSON can hold half of a pair, e.g., "\\ud83d" from a name cut in the middle of an emoji, and
    Python reads it as a lone surrogate. DuckDB refuses such text and a file cannot hold it, so
    one such name would end the whole run. Lists and objects are cleaned all the way down.
    """
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        return value
    if isinstance(value, list):
        return [whole(v) for v in value]
    if isinstance(value, dict):
        return {whole(k): whole(v) for k, v in value.items()}
    return value


def inert(text: Any) -> str:
    """The text with each character that could change how a terminal shows it as "?"."""
    return "".join(
        "?" if unicodedata.category(c) in _UNSAFE_CATEGORIES or c in _DIRECTION_MARKS else c
        for c in str(text)
    )
