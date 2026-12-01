import json
import os

from app.ai.client import AIClient, AIResponse, TokenUsage, ToolCall

DEFAULT_MODEL = "gemini-2.0-flash"


class GeminiClient(AIClient):
    """Async AI client backed by Gemini through Google's Gen AI SDK (``google-genai``).

    The package is an optional dependency. The import is guarded so this module
    can be imported without it installed; the error is only raised on instantiation.
    """

    def __init__(self, api_key: str | None = None, model: str | None = None):
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:  # pragma: no cover - exercised only without dep
            raise RuntimeError(
                "google-genai is not installed. Install the 'gemini' "
                "extra: pip install 'running-coach[gemini]'"
            ) from exc

        self._types = types
        self._client = genai.Client(api_key=api_key or os.getenv("GEMINI_API_KEY"))
        self.model_name = model or os.getenv("GEMINI_MODEL") or DEFAULT_MODEL

    def _to_gemini_tools(self, tools: list[dict]) -> list:
        types = self._types
        return [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=tool["name"],
                        description=tool.get("description", ""),
                        parameters_json_schema=tool["parameters"],
                    )
                    for tool in tools
                ]
            )
        ]

    def _split_system(self, messages: list[dict]) -> tuple[str | None, list]:
        types = self._types
        system_parts: list[str] = []
        contents: list = []
        for msg in messages:
            role = msg.get("role")
            if role == "system":
                system_parts.append(msg["content"])
            else:
                gemini_role = "model" if role == "assistant" else "user"
                contents.append(types.Content(role=gemini_role, parts=[types.Part.from_text(text=msg["content"])]))
        system = "\n\n".join(system_parts) if system_parts else None
        return system, contents

    async def generate(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        response_format: dict | None = None,
    ) -> AIResponse:
        system, contents = self._split_system(messages)

        if response_format is not None and not tools:
            schema_instruction = (
                "You must respond with a single JSON object that conforms to "
                "this JSON schema. Output only the JSON, with no surrounding "
                "prose or markdown fences:\n"
                f"{json.dumps(response_format)}"
            )
            system = (
                f"{system}\n\n{schema_instruction}" if system else schema_instruction
            )

        # Tools are declarations only (no Python callables), so the SDK never runs them itself.
        config = self._types.GenerateContentConfig(
            system_instruction=system,
            tools=self._to_gemini_tools(tools) if tools else None,
        )
        response = await self._client.aio.models.generate_content(
            model=self.model_name, contents=contents, config=config,
        )

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []
        for part in parts:
            fn = part.function_call
            if fn is not None and fn.name:
                tool_calls.append(ToolCall(name=fn.name, arguments=dict(fn.args or {})))
            elif part.text and not part.thought:
                text_parts.append(part.text)

        usage = None
        meta = response.usage_metadata
        if meta is not None:
            usage = TokenUsage(
                input_tokens=meta.prompt_token_count or 0,
                # Thinking tokens are billed as output.
                output_tokens=(meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
            )

        return AIResponse(
            content="".join(text_parts),
            tool_calls=tool_calls,
            usage=usage,
        )
