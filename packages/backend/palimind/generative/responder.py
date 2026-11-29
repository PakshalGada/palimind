from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path

import httpx

from palimind.exceptions import ImageEncodeError, ResponseError
from palimind.opencode.client import proxy_auth_headers

_MIN_CTX = 2048  # Ollama's default window when num_ctx is not set
# Room left for the reply (incl. hidden reasoning tokens). Without it a long
# answer overflows the window and Ollama's context shift evicts the prompt
# head (system prompt + top-ranked context) mid-generation.
_RESPONSE_RESERVE = 4096
# Round the window up to a multiple of this so small prompt-length changes do
# not produce a new num_ctx (and a full model reload in Ollama) every request.
_CTX_STEP = 2048


def _effective_num_ctx(messages: list[dict], configured: int | None) -> int:
    """Pick a ``num_ctx`` that fits the assembled prompt, capped by config.

    Ollama's default window is 2048 tokens; anything longer is silently
    truncated (oldest tokens dropped first), which destroys long RAG contexts —
    the top-ranked chunks sit at the head of the prompt and get evicted first.
    Grow the window to cover the estimated prompt (+ margin) up to the
    configured ceiling so retrieved context actually reaches the model.
    """
    if not messages:
        return _MIN_CTX
    est = sum(len(m.get("content") or "") // 3 for m in messages) + _RESPONSE_RESERVE
    est = -(-est // _CTX_STEP) * _CTX_STEP
    if configured and configured > 0:
        return max(_MIN_CTX, min(est, configured))
    return max(_MIN_CTX, est)


def encode_image(image_path: str) -> str:
    path = Path(image_path)
    if not path.exists():
        raise ImageEncodeError(f"Image not found: {image_path}")
    try:
        return base64.b64encode(path.read_bytes()).decode("utf-8")
    except OSError as e:
        raise ImageEncodeError(f"Failed to encode image {image_path}: {e}") from e


def generate_response_stream(
    query: str,
    context: str,
    image_paths: list[str],
    ollama_url: str,
    chat_model: str,
    system_prompt: str,
    history: list[dict] | None = None,
    is_chat_only: bool = False,
    num_ctx: int | None = None,
    on_reasoning: Callable[[str], None] | None = None,
    num_predict: int | None = None,
    think: bool | None = None,
    keep_alive: str | None = None,
) -> Iterator[str]:
    """Yield response tokens from Ollama.

    ``on_reasoning`` receives chain-of-thought fragments (``reasoning`` field)
    emitted by reasoning models separately from the answer text, so the answer
    stream stays clean and callers can surface the thinking on demand.
    """
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    if history:
        for h in history:
            messages.append({"role": h["role"], "content": h["content"]})

    if is_chat_only:
        user_content = query
    elif context and context.strip():
        user_content = (
            "Relevant context from the knowledge base:\n"
            "---------------------\n"
            f"{context}\n"
            "---------------------\n\n"
            "Answer the query using ONLY the retrieved context above.\n"
            "CRITICAL INSTRUCTIONS:\n"
            '1. EXACT TEXT: Quote exact sentences from the context when answering. Use "quote marks" for direct quotes.\n'
            "2. CITE SOURCES: You MUST cite the exact source file using brackets (e.g. [filename]) and year for every claim.\n"
            "3. YEAR COVERAGE: If the query asks about specific years (e.g., 2023, 2024, 2025), check whether context for ALL requested years is present. If information for a specific year is missing, explicitly say: 'No information found for [year] in the retrieved context.'\n"
            "4. COMPARISONS: When comparing across years, present each year's information separately with clear year labels. Note what changed, what stayed the same, and any new or removed statements.\n"
            "5. NO HALLUCINATION: Do not infer, guess, or fabricate content. If the context does not contain enough information to answer fully, say explicitly what is missing.\n"
            '6. SECTION AWARENESS: Pay attention to section headers in the context (e.g., "Item 1A. Risk Factors", "Human Capital") and indicate which section the information comes from.\n'
            "Never fabricate specific numbers, dates, names, or statements that are not in the context.\n"
            f"Query: {query}\n"
            "Answer:"
        )
    else:
        # No context — pass query directly; system prompt handles the fallback.
        user_content = query
    user_message: dict = {"role": "user", "content": user_content}

    images = []
    for path in image_paths:
        if Path(path).exists():
            images.append(encode_image(path))
    if images:
        user_message["images"] = images

    messages.append(user_message)
    url = f"{ollama_url.rstrip('/')}/api/chat"
    payload: dict = {"model": chat_model, "messages": messages, "stream": True}

    # Without num_ctx Ollama defaults to a 2048-token window and silently
    # truncates longer prompts, dropping the earliest (highest-ranked) context.
    eff_ctx = _effective_num_ctx(messages, num_ctx)
    if eff_ctx and eff_ctx > 0:
        payload["options"] = {"num_ctx": eff_ctx}
    if num_predict is not None and int(num_predict) > 0:
        payload.setdefault("options", {})["num_predict"] = int(num_predict)
    if think is not None:
        payload["think"] = bool(think)
    if keep_alive:
        payload["keep_alive"] = str(keep_alive)

    # Transient failures (connection dropped mid-stream before any tokens were
    # produced, connect/read errors, timeouts) are retried with a short backoff.
    # Once content has been emitted a retry would duplicate output, so those
    # surface as errors.
    from palimind.settings import LLM_RETRIES

    def _transient(exc: Exception) -> bool:
        return isinstance(
            exc,
            (
                httpx.RemoteProtocolError,
                httpx.ConnectError,
                httpx.ReadError,
                httpx.TimeoutException,
            ),
        )

    attempt = 0
    emitted = False
    usage_prompt = 0
    usage_completion = 0

    def _record_usage() -> None:
        try:
            from palimind import metrics

            metrics.record_tokens(chat_model, usage_prompt, usage_completion)
        except Exception:
            pass

    while True:
        try:
            with httpx.Client(
                timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)
            ) as client:
                with client.stream(
                    "POST", url, json=payload, headers=proxy_auth_headers(url)
                ) as response:
                    if 400 <= response.status_code < 500:
                        # Permanent (e.g. model not found): surface Ollama's
                        # error body instead of a bare "Client error '404'".
                        from palimind.llm.mixture_of_expert.llm import _http_error_message

                        response.read()
                        raise ResponseError(
                            _http_error_message(response.status_code, response.text, chat_model)
                        )
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if not line:
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise ResponseError(f"LLM error: {data['error']}")
                        if data.get("prompt_eval_count") is not None:
                            usage_prompt = int(data["prompt_eval_count"])
                        if data.get("eval_count") is not None:
                            usage_completion = int(data["eval_count"])
                        message = data.get("message", {}) or {}
                        content = message.get("content")
                        if content:
                            emitted = True
                            yield content
                        if on_reasoning is not None:
                            # Ollama's native API streams chain-of-thought as
                            # ``thinking``; OpenAI-style proxies use ``reasoning``.
                            reasoning = message.get("thinking") or message.get("reasoning")
                            if reasoning:
                                # Already delivered to the caller: a retry would
                                # replay (duplicate) the reasoning text.
                                emitted = True
                                on_reasoning(reasoning)
            _record_usage()
            return
        except ResponseError:
            raise
        except (httpx.TimeoutException, httpx.HTTPError) as e:
            if _transient(e) and not emitted and attempt < LLM_RETRIES:
                attempt += 1
                time.sleep(min(0.5 * (2 ** (attempt - 1)), 4.0))
                continue
            if _transient(e) and not emitted:
                # Streaming keeps failing (e.g. the server drops the chunked
                # body before the first token). Re-run in non-streaming mode:
                # one request returns the complete answer, no stream to break.
                fallback_payload = dict(payload, stream=False)
                try:
                    with httpx.Client(
                        timeout=httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0)
                    ) as client:
                        resp = client.post(
                            url, json=fallback_payload, headers=proxy_auth_headers(url)
                        )
                        resp.raise_for_status()
                        data = resp.json()
                except httpx.HTTPError as fe:
                    raise ResponseError(f"Failed to generate response: {fe}") from fe
                if data.get("error"):
                    raise ResponseError(f"LLM error: {data['error']}")
                message = data.get("message") or {}
                if on_reasoning is not None:
                    reasoning = message.get("thinking") or message.get("reasoning")
                    if reasoning:
                        on_reasoning(reasoning)
                content = message.get("content")
                if content:
                    yield content
                _record_usage()
                return
            if isinstance(e, httpx.TimeoutException):
                raise ResponseError(f"Response generation timed out: {e}") from e
            raise ResponseError(f"Failed to generate response: {e}") from e
        except json.JSONDecodeError as e:
            raise ResponseError(f"Invalid response from Ollama: {e}") from e


async def aiter_stream(stream: Iterator[str]) -> AsyncIterator[str]:
    """Consume a blocking token iterator from a worker thread.

    Iterating ``generate_response_stream`` directly inside an ``async``
    generator blocks the event loop on every socket read, freezing every other
    request for the whole generation. When the consumer stops early (client
    disconnect, ``aclose``), the worker stops pulling tokens and closes the
    iterator in its own thread, which closes the Ollama connection so the
    model stops generating.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()
    end = object()

    def _put(item: tuple) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:  # event loop already closed
            pass

    def _pump() -> None:
        try:
            for token in stream:
                if stop.is_set():
                    break
                _put((None, token))
        except Exception as e:  # noqa: BLE001 - re-raised in the consumer
            _put((e, None))
            return
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
        _put((None, end))

    threading.Thread(target=_pump, name="llm-stream", daemon=True).start()
    try:
        while True:
            err, token = await queue.get()
            if err is not None:
                raise err
            if token is end:
                return
            yield token
    finally:
        stop.set()


def generate_response(stream: Iterator[str]) -> str:
    """Collect a token stream into a single answer string."""
    return "".join(stream)
