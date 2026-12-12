# Some chat models (observed with gemini-flash-lite via the OpenAI-compatible
# endpoint) frequently emit a trailing comma before a closing `}`/`]` in
# structured JSON responses (e.g. `"variation_reason": "...",\n}`). That is
# invalid JSON, so PydanticOutputParser raises OutputParserException even
# though the payload is otherwise well-formed and semantically complete --
# and resampling burns LLM calls while often failing the same way again.
# Wrap PydanticOutputParser so a parse failure retries locally with trailing
# commas stripped before giving up.
import re
from typing import List

from langchain_core.exceptions import OutputParserException
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.outputs import Generation

# Consume escaped characters together so an escaped quote never ends a string.
_JSON_TOKENS = re.compile(r'\\.|"|,(?=\s*[}\]])', re.DOTALL)


def strip_trailing_commas(text: str) -> str:
    parts = []
    start = 0
    in_string = False
    for match in _JSON_TOKENS.finditer(text):
        if match[0] == '"':
            in_string = not in_string
        elif match[0] == "," and not in_string:
            parts.append(text[start:match.start()])
            start = match.end()
    parts.append(text[start:])
    return "".join(parts)


class TrailingCommaTolerantPydanticOutputParser(PydanticOutputParser):
    """PydanticOutputParser that retries once with trailing commas stripped."""

    def parse_result(self, result: List[Generation], *, partial: bool = False):
        try:
            return super().parse_result(result, partial=partial)
        except OutputParserException:
            if not result:
                raise
            text = result[0].text
            # In a fenced reply the introduction can contain unmatched quotation marks.
            if not text.lstrip().startswith(("{", "[")):
                fence = text.find("```")
                if fence != -1:
                    text = text[fence:]
            cleaned_text = strip_trailing_commas(text)
            if cleaned_text == text:
                raise
            return super().parse_result([Generation(text=cleaned_text)], partial=partial)
