import asyncio
from contextlib import aclosing
import threading
import unittest
from engine.stream_buffer import coalesce, durable


class StreamBufferTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_complete_and_coalescing(self):
        async def source():
            for _ in range(2000): yield {'type': 'delta', 'text': '字'}
            yield {'type': 'completed'}
        result = [e async for e in coalesce(source())]
        self.assertEqual(''.join(e.get('text', '') for e in result), '字' * 2000)
        self.assertLess(len(result), 10)
        self.assertEqual(result[-1], {'type': 'completed'})

    async def test_backpressure_close_stops_producer(self):
        produced, closed = [], []
        async def source():
            try:
                for i in range(1000):
                    produced.append(i)
                    yield {'type': 'delta', 'text': str(i)}
            finally: closed.append(True)
        async with aclosing(coalesce(source(), max_chars=1)) as stream:
            await anext(stream)
            await asyncio.sleep(.02)
            self.assertLessEqual(len(produced), 18)
        self.assertEqual(closed, [True])

    async def test_slow_write_keeps_loop_responsive_and_cancel_waits_for_commit(self):
        started, release, written = threading.Event(), threading.Event(), []
        def write():
            started.set(); release.wait(3); written.append('committed')
        task = asyncio.create_task(durable(write))
        try:
            for _ in range(100):
                if started.is_set(): break
                await asyncio.sleep(.002)
            self.assertTrue(started.is_set())
            task.cancel(); await asyncio.sleep(.02)
            self.assertFalse(task.done())
            task.cancel(); await asyncio.sleep(.01)
            self.assertFalse(task.done())
        finally: release.set()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(written, ['committed'])

    async def test_partial_output_is_flushed_before_error(self):
        async def source():
            yield {'type': 'delta', 'text': '保留'}
            raise ValueError('broken')
        async with aclosing(coalesce(source())) as stream:
            self.assertEqual((await anext(stream))['text'], '保留')
            with self.assertRaises(ValueError): await anext(stream)
