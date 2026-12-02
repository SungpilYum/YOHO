"""Text-only formatting; never infer sounds missing from transcription."""
import re


# Only standalone tokens, not words such as 음악, 아름답다 or 어머니.
_FILLER = re.compile(r"(?<![\w])(?:으음+|음+|흠+|아+|어+)[~～∼]*(?![\w])")
_BRACKETS = {"(": ")", "[": "]", "{": "}", "（": "）"}


def parenthesize_fillers(text: str) -> str:
    """Wrap lexical fillers outside existing annotations without rewriting text.

    This is not acoustic classification. Responses such as 네/예/응 stay intact.
    """
    result = []
    stack = []
    plain_start = 0
    for index, char in enumerate(text):
        if char in _BRACKETS:
            if not stack:
                result.append(_FILLER.sub(lambda m: f"({m.group()})", text[plain_start:index]))
                plain_start = index
            stack.append(_BRACKETS[char])
        elif stack and char == stack[-1]:
            stack.pop()
            if not stack:
                result.append(text[plain_start:index + 1])
                plain_start = index + 1
    tail = text[plain_start:]
    result.append(tail if stack else _FILLER.sub(lambda m: f"({m.group()})", tail))
    return "".join(result)


def format_fillers(text: str, enabled=False, edited=False) -> str:
    """A reversible display/export option; manual text is always literal.

    Old projects stored automatic parentheses in unedited text. Remove only
    top-level, filler-only parentheses when OFF; preserve other annotations.
    """
    if edited:
        return text
    if enabled:
        return parenthesize_fillers(text)
    result, stack, start = [], [], 0
    for index, char in enumerate(text):
        if char in _BRACKETS:
            if not stack:
                result.append(text[start:index])
                start = index
            stack.append(_BRACKETS[char])
        elif stack and char == stack[-1]:
            stack.pop()
            if not stack:
                span = text[start:index + 1]
                if span[0] in "(（" and _FILLER.fullmatch(span[1:-1]):
                    span = span[1:-1]
                result.append(span)
                start = index + 1
    result.append(text[start:])
    return "".join(result)
