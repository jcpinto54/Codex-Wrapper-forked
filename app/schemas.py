from typing import Any, Dict, List, Optional, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str
    # Accept both legacy string content and the newer array-of-parts format
    # seen in modern OpenAI-compatible clients (e.g., [{type:"text", text:"..."}]).
    # Keep this permissive to avoid 422 for clients sending mixed shapes.
    content: Any = None


class XCodexOptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sandbox: Optional[str] = None
    reasoning_effort: Optional[str] = None
    network_access: Optional[bool] = None
    hide_reasoning: Optional[bool] = None


class ChatCompletionRequest(BaseModel):
    # Ignore unknown fields (e.g. user, stream_options, tools, tool_choice)
    # that OpenAI-compatible clients like Cursor send but we don't use.
    model_config = ConfigDict(extra="ignore")

    model: Optional[str] = Field(default=None)
    # Some clients (e.g. Cursor) send `input` instead of `messages`.
    # Both fields are optional here; the validator below normalises them.
    messages: Optional[List[ChatMessage]] = None
    input: Optional[Any] = None
    stream: Optional[bool] = False
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    max_completion_tokens: Optional[int] = None
    x_codex: Optional[XCodexOptions] = None

    @model_validator(mode="after")
    def normalise_messages(self) -> "ChatCompletionRequest":
        """Populate messages from input when a client uses the Responses API field name.

        Responses API input arrays may contain non-message items such as
        function_call and function_call_output tool entries that have no role.
        These are silently dropped — Codex CLI manages its own tool calls.
        """
        if not self.messages and self.input is not None:
            raw_items = self.input if isinstance(self.input, list) else [self.input]
            converted_messages = []
            for item in raw_items:
                if not isinstance(item, dict):
                    converted_messages.append(item)
                    continue
                # Skip Responses API tool-call/tool-result items (no role field)
                if "role" not in item:
                    continue
                converted_messages.append(ChatMessage(**item))
            self.messages = converted_messages
        if not self.messages:
            raise ValueError("Either 'messages' or 'input' must be provided and contain at least one role-bearing message")
        return self


class ChatMessageResponse(BaseModel):
    role: str = "assistant"
    content: str


class ChatChoice(BaseModel):
    index: int = 0
    message: ChatMessageResponse
    finish_reason: Optional[str] = "stop"


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionResponse(BaseModel):
    id: str = "codex-cli"
    object: str = "chat.completion"
    choices: List[ChatChoice]
    usage: Usage = Usage()


# --- Responses API (minimal compatibility) ---

class ResponsesReasoning(BaseModel):
    effort: Optional[str] = None  # minimal | low | medium | high


class ResponsesRequest(BaseModel):
    model: Optional[str] = Field(default=None)
    input: Any
    stream: Optional[bool] = False
    reasoning: Optional[ResponsesReasoning] = None


class ResponsesOutputText(BaseModel):
    type: Literal["output_text"] = "output_text"
    text: str


class ResponsesMessage(BaseModel):
    id: str
    type: Literal["message"] = "message"
    role: str = "assistant"
    content: List[ResponsesOutputText]


class ResponsesUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class ResponsesObject(BaseModel):
    id: str
    object: Literal["response"] = "response"
    created: int
    model: str = "codex-cli"
    status: Literal["in_progress", "completed", "failed"] = "completed"
    output: List[ResponsesMessage]
    usage: ResponsesUsage = ResponsesUsage()
