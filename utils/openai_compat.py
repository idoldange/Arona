"""OpenAI-compatible custom endpoints: translate Gemini payloads/responses and send them.

`send()` returns an object shaped like the aiohttp response of a Gemini generateContent call,
so the tool loop in main.py can consume it unchanged.
"""
import asyncio
import base64
import io
import ipaddress
import json
import os
import re
from urllib.parse import urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 300
CAPABILITIES = ("vision", "audio", "pdf", "video", "tools")
DEFAULT_CAPS = {"vision": False, "audio": False, "pdf": False, "video": False, "tools": True}
_AUDIO_FORMATS = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/mp3": "mp3"}


# ── URL safety ───────────────────────────────────────────────────────────────
def normalize_base_url(url: str) -> str:
    """Return the cleaned base URL, or raise ValueError."""
    url = url.strip().rstrip("/")
    url = url.removesuffix("/chat/completions")
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme != "https" or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Base URL must be https, without credentials, query or fragment.")
    # Block every textual-IP encoding a resolver may accept, not just plain dotted-decimal:
    # a host made entirely of dot-separated decimal or 0x-hex labels ("0x7f.0.0.1",
    # "2130706433") is a literal address in disguise. The per-label check below also
    # catches a bare numeric host (no dot at all), so it subsumes the old [\d.]+ check.
    is_ip_literal = all(re.fullmatch(r"0x[0-9a-f]+|[0-9]+", label, re.IGNORECASE) for label in host.split("."))
    if "." not in host or host == "localhost" or is_ip_literal or ":" in host:
        raise ValueError("Base URL must use a public hostname, not an IP or local name.")
    return url


class _PublicOnlyResolver(AbstractResolver):
    """Checks the addresses actually connected to, so DNS rebinding cannot reach the LAN."""

    def __init__(self):
        self._inner = aiohttp.ThreadedResolver()

    async def resolve(self, host, port=0, family=0):
        infos = await self._inner.resolve(host, port, family)
        if not infos or any(not ipaddress.ip_address(i["host"].split("%")[0]).is_global for i in infos):
            raise OSError(f"{host} resolves to a non-public address")
        return infos

    async def close(self):
        await self._inner.close()


async def _request(method: str, url: str, key: str, body: dict | None, timeout: float) -> tuple[int, str]:
    """One HTTP request, through PROXY_URL (cf_worker.js) when set, else direct with SSRF checks."""
    # identity: avoid br/gzip responses the bot would need extra decoders for
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    proxy = (os.getenv("PROXY_URL") or "").strip()
    if proxy:
        headers["x-proxy-secret"] = (os.getenv("PROXY_SECRET") or "").strip()
        headers["x-upstream-url"] = url
        target, connector = proxy, None
    else:
        target, connector = url, aiohttp.TCPConnector(resolver=_PublicOnlyResolver())
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=timeout)) as s:
        async with s.request(method, target, json=body, headers=headers, allow_redirects=False) as r:
            data = bytearray()
            async for chunk in r.content.iter_chunked(65536):
                data += chunk
                if len(data) > MAX_RESPONSE_BYTES:
                    return 502, "response too large"
            return r.status, data.decode("utf-8", "replace")


# ── Gemini -> OpenAI ─────────────────────────────────────────────────────────
def _pdf_text(b64: str) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(base64.b64decode(b64)))
        return "\n".join(p.extract_text() or "" for p in reader.pages)[:100_000]
    except Exception:
        return ""


def _media(inline: dict, caps: dict) -> dict:
    mime = (inline.get("mime_type") or inline.get("mimeType") or "application/octet-stream").split(";")[0]
    data = inline.get("data", "")
    uri = f"data:{mime};base64,{data}"
    if mime.startswith("image/") and caps.get("vision"):
        return {"type": "image_url", "image_url": {"url": uri}}
    if mime in _AUDIO_FORMATS and caps.get("audio"):
        return {"type": "input_audio", "input_audio": {"data": data, "format": _AUDIO_FORMATS[mime]}}
    if mime == "application/pdf":
        if caps.get("pdf"):
            return {"type": "file", "file": {"filename": "file.pdf", "file_data": uri}}
        text = _pdf_text(data)
        if text:
            return {"type": "text", "text": f"[PDF text]\n{text}"}
    if mime.startswith("video/") and caps.get("video"):
        return {"type": "video_url", "video_url": {"url": uri}}
    if mime.startswith("text/") or mime == "application/json":
        return {"type": "text", "text": base64.b64decode(data).decode("utf-8", "replace")}
    return {"type": "text", "text": f"[Attachment ({mime}) omitted: this model cannot read it]"}


def _schema(node):
    if isinstance(node, dict):
        return {k: (v.lower() if k == "type" and isinstance(v, str) else _schema(v)) for k, v in node.items()}
    if isinstance(node, list):
        return [_schema(v) for v in node]
    return node


def _user_message(content: list) -> dict:
    if all(c["type"] == "text" for c in content):
        return {"role": "user", "content": "\n".join(c["text"] for c in content)}
    return {"role": "user", "content": content}


def to_openai(payload: dict, model: str, caps: dict) -> dict:
    messages = []
    system = payload.get("system_instruction") or payload.get("systemInstruction")
    if system:
        messages.append({"role": "system", "content": "\n".join(p.get("text", "") for p in system.get("parts", []))})

    use_tools = caps.get("tools", True)
    pending: list[tuple[str, str]] = []  # (call id, name) still waiting for a tool message
    counter = 0

    def close_pending():
        for call_id, _ in pending:
            messages.append({"role": "tool", "tool_call_id": call_id, "content": "(no result)"})
        pending.clear()

    for turn in payload.get("contents", []):
        texts, content, calls, results = [], [], [], []
        is_model = turn.get("role") == "model"
        for part in turn.get("parts", []):
            if part.get("thought"):
                continue
            call = part.get("functionCall") or part.get("function_call")
            resp = part.get("functionResponse") or part.get("function_response")
            inline = part.get("inline_data") or part.get("inlineData")
            if call:
                args = json.dumps(call.get("args") or {}, ensure_ascii=False)
                if use_tools:
                    counter += 1
                    calls.append({"id": f"call_{counter}", "type": "function",
                                  "function": {"name": call.get("name", ""), "arguments": args}})
                else:
                    texts.append(f"[Called tool {call.get('name')}: {args}]")
            elif resp:
                results.append(resp)
            elif inline:
                content.append(_media(inline, caps))
            elif part.get("text"):
                (texts if is_model else content).append(part["text"] if is_model else {"type": "text", "text": part["text"]})

        for resp in results:
            name = resp.get("name", "")
            body = json.dumps(resp.get("response", {}), ensure_ascii=False, default=str)
            match = next((i for i, (_, n) in enumerate(pending) if n == name), None)
            if match is None:
                content.append({"type": "text", "text": f"[Result of {name}]: {body}"})
            else:
                messages.append({"role": "tool", "tool_call_id": pending.pop(match)[0], "content": body})

        if is_model:
            # assistant content is text only; media from a model turn is passed on as user input
            if texts or calls:
                close_pending()
                msg = {"role": "assistant", "content": "\n".join(texts) or None}
                if calls:
                    msg["tool_calls"] = calls
                    pending.extend((c["id"], c["function"]["name"]) for c in calls)
                messages.append(msg)
            if content:
                close_pending()
                messages.append(_user_message(content))
        elif content:
            close_pending()
            messages.append(_user_message(content))
    close_pending()

    body = {"model": model, "messages": messages}
    temperature = (payload.get("generationConfig") or {}).get("temperature")
    if temperature is not None:
        body["temperature"] = temperature
    config = payload.get("generationConfig") or {}
    if config.get("maxOutputTokens"):
        body["max_tokens"] = config["maxOutputTokens"]
    if config.get("reasoningEffort"):
        body["reasoning_effort"] = config["reasoningEffort"]
    if use_tools:
        tools = [{"type": "function", "function": {
                    "name": d["name"], "description": d.get("description", ""),
                    "parameters": _schema(d.get("parameters") or {"type": "object", "properties": {}})}}
                 for group in payload.get("tools") or [] for d in group.get("function_declarations", [])]
        if tools:
            body["tools"] = tools
    return body


# ── OpenAI -> Gemini ─────────────────────────────────────────────────────────
def from_openai(data: dict) -> dict:
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    if isinstance(content, list):
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    thoughts = [msg.get("reasoning_content") or msg.get("reasoning") or ""]
    match = re.match(r"\s*<think>(.*?)</think>", content, re.S)
    if match:
        thoughts.append(match.group(1))
        content = content[match.end():]
    parts = [{"text": t, "thought": True} for t in thoughts if isinstance(t, str) and t.strip()]
    if content.strip():
        parts.append({"text": content.strip()})
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        parts.append({"functionCall": {"name": fn.get("name", ""), "args": args if isinstance(args, dict) else {}}})
    usage = data.get("usage") or {}
    return {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": usage.get("prompt_tokens", 0),
                          "candidatesTokenCount": usage.get("completion_tokens", 0),
                          "totalTokenCount": usage.get("total_tokens", 0)},
    }


class Response:
    """The subset of aiohttp.ClientResponse that main.py uses."""

    def __init__(self, status: int, data: "dict | str"):
        self.status = status
        self._data = data

    async def json(self):
        return self._data

    async def text(self):
        return self._data if isinstance(self._data, str) else json.dumps(self._data, ensure_ascii=False)


def _short(text: str, key: str) -> str:
    return (text.replace(key, "***") if key else text)[:300]


def _adjust(body: dict, error: str) -> bool:
    """Change one optional parameter after a rejection. False when nothing is left to change."""
    if "max_tokens" in body and "max_completion_tokens" in error:  # OpenAI reasoning models
        body["max_completion_tokens"] = body.pop("max_tokens")
    elif body.get("reasoning_effort") == "xhigh":
        body["reasoning_effort"] = "high"
    elif "reasoning_effort" in body:
        del body["reasoning_effort"]
    elif "max_tokens" in body or "max_completion_tokens" in body:
        body.pop("max_tokens", None)
        body.pop("max_completion_tokens", None)
    else:
        return False
    return True


async def send(endpoint: dict, payload: dict, attempts: int = 3) -> Response:
    """endpoint = {"base_url", "key", "model", "caps"}. Never raises (except cancellation)."""
    key = endpoint.get("key") or ""
    status, error = 502, "no response"
    for attempt in range(attempts):
        try:
            body = to_openai(payload, endpoint["model"], endpoint["caps"])
            status, text = await _request("POST", endpoint["base_url"] + "/chat/completions", key, body, REQUEST_TIMEOUT)
            for _ in range(3):  # adjust parameters this provider/model rejects
                if status not in (400, 422) or not _adjust(body, text):
                    break
                status, text = await _request("POST", endpoint["base_url"] + "/chat/completions", key, body, REQUEST_TIMEOUT)
            if status == 200:
                return Response(200, from_openai(json.loads(text)))
            error = _short(text, key)
        except asyncio.TimeoutError:
            return Response(504, "endpoint timed out")
        except Exception as e:
            status, error = 502, _short(f"{type(e).__name__}: {e}", key)
        if status not in (429, 500, 502, 503) or attempt == attempts - 1:
            break
        await asyncio.sleep(3 * (attempt + 1))
    return Response(status, error)


_NON_CHAT = ("embed", "whisper", "tts", "transcri", "moderation", "rerank", "dall-e", "image-gen")
_MODALITIES = (("vision", "image"), ("audio", "audio"), ("pdf", "file"), ("video", "video"))


def _caps_from_info(info: dict) -> dict:
    """Capabilities from OpenRouter-style metadata; defaults when the provider sends none."""
    caps = dict(DEFAULT_CAPS)
    modalities = (info.get("architecture") or {}).get("input_modalities") or []
    for cap, name in _MODALITIES:
        caps[cap] = name in modalities
    supported = info.get("supported_parameters")
    if supported:
        caps["tools"] = "tools" in supported
    return caps


async def list_models(base_url: str, key: str, limit: int = 500) -> tuple[dict, "str | None"]:
    """GET {base_url}/models. Returns ({name: caps}, None) or ({}, reason)."""
    try:
        status, text = await _request("GET", base_url + "/models", key, None, 20)
        if status != 200:
            return {}, f"HTTP {status}: {_short(text, key)}"
        data = json.loads(text)
        items = data.get("data", []) if isinstance(data, dict) else data
        models = {m["id"]: _caps_from_info(m) for m in items
                  if m.get("id") and len(m["id"]) <= 100 and not any(x in m["id"].lower() for x in _NON_CHAT)}
    except Exception as e:
        return {}, _short(f"{type(e).__name__}: {e}", key)
    if not models:
        return {}, "the provider listed no chat models"
    return dict(list(models.items())[:limit]), None


async def probe(base_url: str, key: str, model: str) -> tuple["dict | None", "str | None"]:
    """Test one model. Returns (capabilities, None) or (None, reason)."""
    caps = dict(DEFAULT_CAPS)
    ping = {"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}],
            "tools": [{"function_declarations": [{"name": "noop", "description": "Does nothing."}]}]}
    endpoint = {"base_url": base_url, "key": key, "model": model, "caps": caps}
    resp = await send(endpoint, ping, attempts=1)
    if resp.status == 400:  # some models reject `tools` altogether
        caps["tools"] = False
        resp = await send(endpoint, ping, attempts=1)
    if resp.status != 200:
        return None, f"HTTP {resp.status}: {await resp.text()}"
    models, _ = await list_models(base_url, key, limit=10_000)  # optional metadata
    if model in models:
        caps.update({c: models[model][c] for c, _ in _MODALITIES})
    return caps, None
