"""Pi text stream bridged through official Python google-genai, no fallback."""
import base64
import json
from uuid import uuid4
import httpx
from google import genai
from google.genai import types
from core.coach import MAX_CONTEXT_BYTES
from core.coach_prompt import DRAFT_TOOLS, SYSTEM, TOOLS
from core.config import get_settings
from core.errors import DomainError


class _RelayEventStream(httpx.SyncByteStream):
    """Remove SSE comments before google-genai 1.68 parses stream lines."""

    def __init__(self, response):
        self.response = httpx.Response(response.status_code, headers=response.headers, stream=response.stream)

    def __iter__(self):
        pending = b''
        for chunk in self.response.iter_bytes():
            pending += chunk
            while bytes([10]) in pending:
                line, pending = pending.split(bytes([10]), 1)
                if not line.startswith(b':'):
                    yield line + bytes([10])
        if pending and not pending.startswith(b':'):
            yield pending

    def close(self):
        self.response.close()


def _filter_relay_comments(response):
    if response.headers.get('content-type', '').split(';', 1)[0].strip() == 'text/event-stream':
        response.stream = _RelayEventStream(response)
        # The wrapper yields decoded bytes, so HTTPX must not decode them twice.
        response.headers.pop('content-encoding', None)
        response.headers.pop('content-length', None)


def contents_for(messages):
    contents = []
    calls = {}
    for message in messages:
        role = message.get('role')
        content = message.get('content', [])
        if role == 'user':
            text = content if isinstance(content, str) else '\n'.join(p.get('text', '') for p in content if p.get('type') == 'text')
            contents.append(types.Content(role='user', parts=[types.Part.from_text(text=text)]))
        elif role == 'assistant':
            parts = []
            for part in content:
                if part.get('type') == 'text':
                    parts.append(types.Part.from_text(text=part['text']))
                elif part.get('type') == 'toolCall':
                    calls[part['id']] = part['name']
                    signature = part.get('thoughtSignature')
                    parts.append(types.Part(function_call=types.FunctionCall(id=part['id'], name=part['name'], args=part['arguments']),
                        thought_signature=base64.b64decode(signature) if signature else None))
            if parts:
                contents.append(types.Content(role='model', parts=parts))
        elif role == 'toolResult':
            contents.append(types.Content(role='user', parts=[types.Part(function_response=types.FunctionResponse(
                name=calls.get(message['toolCallId'], message.get('toolName', 'unknown')),
                response={'result': content, 'is_error': message.get('isError', False)}, id=message['toolCallId']))]))
    return contents


def stream_model(snapshot, context):
    settings = get_settings()
    if not settings.gemini_api_key:
        raise DomainError(503, 'COACH_NOT_CONFIGURED', 'Gemini 未配置。')
    messages = context.get('messages', [])
    prepared = any(m.get('role') == 'toolResult' and m.get('toolName') == 'respond' and not m.get('isError') for m in messages)
    instructions = SYSTEM + '\n授权执行快照（JSON 数据）：\n' + json.dumps(snapshot, ensure_ascii=False)
    size = len((instructions + json.dumps(messages, ensure_ascii=False)).encode())
    if size > MAX_CONTEXT_BYTES + 70_000:
        raise DomainError(422, 'COACH_CONTEXT_TOO_LARGE', '上下文超出预算，请重试或缩小查询范围。')
    options = {'timeout': settings.gemini_request_timeout_ms,
               'retry_options': types.HttpRetryOptions(attempts=1)}
    if settings.gemini_base_url:
        options['base_url'] = settings.gemini_base_url
        options['client_args'] = {'event_hooks': {'response': [_filter_relay_comments]}}
    client = genai.Client(api_key=settings.gemini_api_key.get_secret_value(), http_options=types.HttpOptions(**options))
    # Runtime and backend may roll independently. Advertise only draft tools supported by this Pi run.
    available = {tool['name'] for tool in context.get('tools', [])}
    registered = TOOLS + [tool for tool in DRAFT_TOOLS if tool['name'] in available]
    content, usage, response_model = [], {}, settings.gemini_model_id
    try:
        config = types.GenerateContentConfig(system_instruction=instructions, max_output_tokens=4096,
            tools=None if prepared else [types.Tool(function_declarations=[types.FunctionDeclaration(name=t['name'], description=t['description'], parameters_json_schema=t['parameters']) for t in registered])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tool_config=None if prepared else types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode='ANY')))
        for chunk in client.models.generate_content_stream(model=settings.gemini_model_id,
                contents=contents_for(messages), config=config):
            response_model = chunk.model_version or response_model
            if chunk.usage_metadata:
                usage = chunk.usage_metadata.model_dump(mode='json', exclude_none=True)
            for candidate in chunk.candidates or []:
                for part in (candidate.content.parts if candidate.content else []) or []:
                    if part.text and not part.thought:
                        content.append({'type': 'text', 'text': part.text})
                        yield {'kind': 'delta', 'text': part.text}
                    if part.function_call:
                        call = part.function_call
                        content.append({'type': 'toolCall', 'id': call.id or str(uuid4()), 'name': call.name,
                            'arguments': call.args or {}, **({'thoughtSignature': base64.b64encode(part.thought_signature).decode()} if part.thought_signature else {})})
        if not content:
            raise ValueError('No model answer')
        yield {'kind': 'message', 'content': content, 'model': response_model, 'usage': usage}
    finally:
        client.close()
