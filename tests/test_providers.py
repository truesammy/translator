from types import SimpleNamespace

import pytest

from translator_bot.languages import get_language
from translator_bot.providers.base import TranslationError
from translator_bot.providers.deepl_official import DeepLOfficial, xml_escape
from translator_bot.providers import google_free
from translator_bot.providers.google_free import split_lines


def test_xml_escape_leaves_placeholders_alone():
    assert xml_escape('a < b & c <m id="0"/> > d') == 'a &lt; b &amp; c <m id="0"/> &gt; d'


def test_deepl_error_never_contains_the_key():
    provider = DeepLOfficial("secret-key:fx")
    error = provider._error(RuntimeError("request with secret-key:fx failed"))
    assert "secret-key" not in str(error)


async def test_deepl_request_and_response():
    provider = DeepLOfficial("k:fx")
    seen = {}

    def fake(texts, **options):
        seen.update(options, texts=texts)
        return [SimpleNamespace(text='Tom &amp; Jerry <m id="0"/>')]

    provider._client = SimpleNamespace(translate_text=fake)
    result = await provider.translate(['Tom & Jerry <m id="0"/>'], get_language("no"), get_language("en"))
    assert result == ['Tom & Jerry <m id="0"/>']
    assert seen["texts"] == ['Tom &amp; Jerry <m id="0"/>']
    assert (seen["target_lang"], seen["source_lang"], seen["tag_handling"]) == ("NB", "EN", "xml")


def joined(pieces):
    return "".join(piece + separator for piece, separator in pieces)


def test_google_splits_long_texts_at_line_breaks():
    text = "\n".join(["x" * 999] * 12)
    pieces = split_lines(text)
    assert len(pieces) > 1 and all(len(piece) <= 4500 for piece, _ in pieces) and joined(pieces) == text
    assert {separator for _, separator in pieces[:-1]} == {"\n"}
    assert split_lines("short") == [("short", "")]


def test_google_splits_a_line_that_is_too_long_between_words_but_never_inside_a_placeholder():
    # The last space before the limit is the one inside the placeholder, right at the limit.
    text = "a" * 4494 + ' b <m id="12"/> ' + "c " * 100
    pieces = split_lines(text)
    assert joined(pieces) == text and all(len(piece) <= 4500 for piece, _ in pieces)
    assert '<m id="12"/>' in pieces[1][0]


def test_google_refuses_a_single_word_that_is_too_long():
    with pytest.raises(TranslationError):
        split_lines("x" * 5000)


async def test_google_translates_piece_by_piece_and_joins_them_back(monkeypatch):
    class Fake:
        def __init__(self, **options):
            pass

        def translate(self, text):
            return text.upper()

    monkeypatch.setattr(google_free, "GoogleTranslator", Fake)
    text = "a" * 4400 + "\n\n" + "b " * 2000
    (result,) = await google_free.GoogleFree().translate([text], get_language("de"), None)
    assert result == text.upper()
