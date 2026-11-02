"""Bounded delta coalescing and cancellation-safe durable background writes."""
import asyncio
from contextlib import aclosing


async def durable(function, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            # Repeated cancellation must not detach a still-committing thread.
            cancelled = True
    if cancelled: raise asyncio.CancelledError()
    return result


async def coalesce(source, *, interval=.04, max_chars=512):
    queue = asyncio.Queue(maxsize=16)
    ended = object()
    async def pump():
        try:
            async with aclosing(source):
                async for event in source: await queue.put(event)
        except Exception as exc: await queue.put(exc)
        finally:
            if not asyncio.current_task().cancelling(): await queue.put(ended)
    producer = asyncio.create_task(pump())
    parts, size, sample, deadline = [], 0, {}, None
    try:
        while True:
            try:
                if parts:
                    event = await asyncio.wait_for(queue.get(), max(0, deadline - asyncio.get_running_loop().time()))
                else: event = await queue.get()
            except TimeoutError:
                yield {**sample, 'text': ''.join(parts)}
                parts, size, deadline = [], 0, None
                continue
            if isinstance(event, dict) and event.get('type') == 'delta':
                if not parts: deadline = asyncio.get_running_loop().time() + interval
                sample = event; parts.append(event['text']); size += len(event['text'])
                if size >= max_chars:
                    yield {**sample, 'text': ''.join(parts)}
                    parts, size, deadline = [], 0, None
                continue
            if parts:
                yield {**sample, 'text': ''.join(parts)}
                parts, size, deadline = [], 0, None
            if event is ended: return
            if isinstance(event, Exception): raise event
            yield event
    finally:
        producer.cancel()
        try: await producer
        except asyncio.CancelledError: pass
