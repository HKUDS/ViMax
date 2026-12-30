import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from agent_runtime.llm import OpenAICompatibleLLM


class AgentLLMTests(unittest.IsolatedAsyncioTestCase):
    async def test_string_response_retries_before_clear_error(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        create = AsyncMock(side_effect=["data: [DONE]", "bad response"])
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with self.assertRaisesRegex(RuntimeError, "returned a string"):
            await llm.complete([], [])
        self.assertEqual(create.await_count, 2)

    async def test_string_response_retry_can_recover(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        create = AsyncMock(side_effect=["data: [DONE]", {"choices": [{"message": {"content": "recovered", "tool_calls": []}}]}])
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = await llm.complete([], [])
        self.assertEqual(message.text, "recovered")
        self.assertEqual(create.await_count, 2)

    async def test_tool_request_falls_back_to_plain_chat_after_bad_tool_responses(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        create = AsyncMock(side_effect=[
            "data: [DONE]",
            "data: [DONE]",
            {"choices": [{"message": {"content": "plain fallback", "tool_calls": []}}]},
        ])
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        message = await llm.complete([], [{"type": "function", "function": {"name": "x", "parameters": {}}}])
        self.assertEqual(message.text, "plain fallback")
        self.assertEqual(create.await_count, 3)
        self.assertIsNone(create.await_args_list[-1].kwargs.get("tools"))

    async def test_dict_response_is_accepted(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value={
            "choices": [{"message": {"content": "hello", "tool_calls": []}}]
        }))))
        message = await llm.complete([], [])
        self.assertEqual(message.text, "hello")

    async def test_block_content_and_malformed_tool_calls_are_normalized(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value={
            "choices": [{
                "message": {
                    "content": [
                        {"type": "thinking", "text": "hidden chain of thought"},
                        {"type": "text", "text": "Part 1 "},
                        {"type": "output_text", "text": "Part 2"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}},
                    ],
                    "tool_calls": [
                        {"id": "c1", "function": {"name": "read_file", "arguments": {"path": "a.txt"}}},
                        {"id": "c2", "function": {"name": "read_file", "arguments": "null"}},
                        {"id": "c3", "function": {"name": "read_file", "arguments": '["not", "a", "dict"]'}},
                        {"id": "c4", "function": {"name": None, "arguments": "123"}},
                    ],
                }
            }]
        }))))
        message = await llm.complete([], [])
        self.assertEqual(message.text, "Part 1 Part 2")
        self.assertEqual(len(message.tool_calls), 4)
        self.assertEqual(message.tool_calls[0].arguments, {"path": "a.txt"})
        self.assertEqual(message.tool_calls[1].arguments, {})
        self.assertEqual(message.tool_calls[2].arguments, {})
        self.assertIsNone(message.tool_calls[0].parse_error)
        self.assertTrue(all(call.parse_error for call in message.tool_calls[1:]))
        self.assertEqual(message.tool_calls[3].parse_error, "Missing tool name")
        self.assertEqual(message.tool_calls[3].arguments, {})

    async def test_non_list_choices_triggers_shape_error(self):
        llm = OpenAICompatibleLLM(model="test", base_url="https://example.invalid/v1", api_key="test-key")
        create = AsyncMock(side_effect=[{"choices": "not-a-list"}, {"choices": "still-bad"}])
        llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with self.assertRaisesRegex(RuntimeError, "missing choices"):
            await llm.complete([], [])
        self.assertEqual(create.await_count, 2)

    async def test_registry_handles_non_dict_arguments_missing_name_and_bool_for_int(self):
        from agent_runtime.models import ToolResult
        from agent_runtime.tools import ToolArgumentSchema, ToolRegistry, ToolSpec

        registry = ToolRegistry([
            ToolSpec("sleep", "Sleep", lambda args: ToolResult("sleep", True, "ok"), schema={"seconds": ToolArgumentSchema(int, True)}),
        ])
        self.assertEqual(registry.resolve_name(None), "")
        _, err_unknown = registry.validate_arguments(None, {})
        self.assertIn("Unknown tool", err_unknown)
        _, err_non_dict = registry.validate_arguments("sleep", ["not", "dict"])
        self.assertIn("JSON object", err_non_dict)
        _, err_bool = registry.validate_arguments("sleep", {"seconds": True})
        self.assertIn("must be int", err_bool)


if __name__ == "__main__":
    unittest.main()
