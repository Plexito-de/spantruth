"""The app calls LlamaIndex's OpenAI or Anthropic LLM with `api_base` / `base_url` at the mock."""

import asyncio


def _llm(sc, base_url):
    if sc.provider == "openai":
        from llama_index.llms.openai import OpenAI

        return OpenAI(
            model=sc.request_model,
            api_base=base_url,
            api_key="wt-test",
            max_retries=sc.retries,
            timeout=10,
        )
    from llama_index.llms.anthropic import Anthropic

    return Anthropic(
        model=sc.request_model,
        base_url=base_url,
        api_key="wt-test",
        max_tokens=1024,
        max_retries=sc.retries,
        timeout=10,
    )


def _messages():
    from llama_index.core.llms import ChatMessage

    return [ChatMessage(role="user", content="What is the capital of France?")]


def _plain_usage(usage):
    if usage is None:
        return None
    if hasattr(usage, "model_dump"):
        return usage.model_dump()
    return dict(usage)


def _record_response(resp, seen):
    seen.text = resp.message.content or ""
    raw = resp.raw
    if isinstance(raw, dict):
        seen.response_id = raw.get("id")
        seen.usage = _plain_usage(raw.get("usage"))
    elif raw is not None:
        seen.response_id = getattr(raw, "id", None)
        seen.usage = _plain_usage(getattr(raw, "usage", None))


def _record_chunk(chunk, sc, seen):
    seen.events += 1
    if chunk.delta:
        seen.text += chunk.delta
    raw = chunk.raw
    if isinstance(raw, dict):
        seen.response_id = raw.get("id") or seen.response_id
        if raw.get("usage"):
            seen.usage = _plain_usage(raw["usage"])
    elif raw is not None:
        seen.response_id = getattr(raw, "id", None) or seen.response_id
        usage = getattr(raw, "usage", None)
        if usage is not None:
            seen.usage = _plain_usage(usage)
    return sc.read_events is not None and seen.events >= sc.read_events


def run(sc, base_url, seen):
    if sc.asynchronous:
        asyncio.run(_run_async(sc, base_url, seen))
        return
    llm = _llm(sc, base_url)
    messages = _messages()
    if not sc.stream:
        _record_response(llm.chat(messages), seen)
        return
    stream = llm.stream_chat(messages)
    for chunk in stream:
        if _record_chunk(chunk, sc, seen):
            break
    close = getattr(stream, "close", None)
    if callable(close):
        close()


async def _run_async(sc, base_url, seen):
    llm = _llm(sc, base_url)
    messages = _messages()
    if not sc.stream:
        _record_response(await llm.achat(messages), seen)
        return
    stream = await llm.astream_chat(messages)
    async for chunk in stream:
        if _record_chunk(chunk, sc, seen):
            break
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        await aclose()
