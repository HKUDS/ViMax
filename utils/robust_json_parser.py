# Some chat models (observed with gemini-flash-lite via the OpenAI-compatible
# endpoint) frequently emit a trailing comma before a closing `}`/`]` in
# structured JSON responses (e.g. `"variation_reason": "...",\n}`). That is
# invalid JSON, so PydanticOutputParser raises OutputParserException even
# though the payload is otherwise well-formed and semantically complete --
# and resampling burns LLM calls while often failing the same way again.
# Wrap PydanticOutputParser so a parse failure retries locally with trailing
# commas stripped before giving up.
import json
import re
from typing import List

from langchain_core.exceptions import OutputParserException
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.outputs import Generation
from langchain_core.utils.json import parse_json_markdown, parse_partial_json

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
        except OutputParserException as error:
            if not result:
                raise

            def parse_repaired(payload: str):
                cleaned = strip_trailing_commas(payload)
                if cleaned == payload:
                    # A quote in the preamble can hide an already valid fenced payload.
                    return json.loads(payload, strict=False)
                parsed = parse_partial_json(cleaned)
                if parsed is None:
                    # Let LangChain retry with just the fenced JSON.
                    raise json.JSONDecodeError("No repairable JSON payload", payload, 0)
                return parsed

            try:
                parsed = parse_json_markdown(result[0].text, parser=parse_repaired)
            except json.JSONDecodeError:
                raise error
            return self._parse_obj(parsed)
