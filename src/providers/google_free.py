import asyncio
import re

from deep_translator import GoogleTranslator

from ..languages import Language
from .base import TranslationError

_SPACE = re.compile(r" (?!id=)")  # a space, but not the one inside a <m id="N"/> placeholder


def split_lines(text: str, limit: int = 4500) -> list[tuple[str, str]]:
    """Google takes less than 5000 characters per request, so longer texts go line by line,
    and a line that alone is too long goes word by word. Returns (piece, separator after it):
    joining them gives the text back."""
    pieces = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < 0:
            # endpos reaches past the limit so the look-ahead sees a placeholder cut there
            spaces = [match.start() for match in _SPACE.finditer(text, 0, limit + 3) if match.start() < limit]
            if not spaces:
                raise TranslationError("a word is too long")
            cut = spaces[-1]
        pieces.append((text[:cut], text[cut]))
        text = text[cut + 1 :]
    return pieces + [(text, "")]


class GoogleFree:
    """Unofficial Google Translate access. May be throttled or stop working."""

    name = "google"

    async def translate(self, texts: list[str], target: Language, source: Language | None) -> list[str]:
        results = []
        try:
            translator = GoogleTranslator(source=source.code if source else "auto", target=target.code)
            for text in texts:
                pieces = []
                for piece, separator in split_lines(text):
                    if piece.strip():
                        piece = await asyncio.to_thread(translator.translate, piece)
                        if not isinstance(piece, str):
                            raise TranslationError("empty result")
                    pieces.append(piece + separator)
                result = "".join(pieces)
                if not result.strip():
                    raise TranslationError("empty result")
                results.append(result)
        except TranslationError:
            raise
        except Exception as error:
            raise TranslationError(f"{type(error).__name__}: {error}") from None
        return results
