import asyncio
import json
import unittest
from dataclasses import replace

from demo import make_executor, no_args, report_text
from executor import Budget, BudgetExceeded, Executor, Limits, Tool, TransientError


class Planner:
    def __init__(self, raw=None):
        self.raw = raw or json.dumps({'steps': [{'id': 'one', 'tool': 'safe', 'args': {}}]})

    async def plan(self, request, *, token_cap):
        return self.raw


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    def build(self, function=None, *, limits=Limits(), raw=None, allowed=frozenset({'safe'}), idempotent=True):
        self.calls = 0

        async def good(args, context):
            self.calls += 1
            return {'data': 'ok', 'confidence': 1.0}

        return Executor(Planner(raw), {'safe': Tool(function or good, no_args, report_text,
                                                    cost_units=2, idempotent=idempotent)}, allowed, limits)

    async def test_complete_workflow(self):
        result = await make_executor().run('Research')
        self.assertEqual(result['status'], 'completed')
        self.assertIn('20 fictional mentions', result['outputs']['report']['data'])
        self.assertEqual(result['usage']['attempts'], 4)

    async def test_invalid_plans_never_execute(self):
        step = {'id': 'one', 'tool': 'safe', 'args': {}}
        invalid = ['no JSON', '{"steps":[],"steps":[]}', '{"steps":NaN}',
                   json.dumps({'steps': [step, {**step, 'id': 'two', 'tool': 'shell'}]}),
                   json.dumps({'steps': [step, step]}),
                   json.dumps({'steps': [{**step, 'args': {'command': 'secret'}}]}),
                   json.dumps({'steps': [{**step, 'extra': True}]}),
                   json.dumps({'steps': []}), ' ' * 32769]
        for raw in invalid:
            with self.subTest(raw=raw[:100]):
                result = await self.build(raw=raw).run('Research')
                self.assertEqual(result['status'], 'review_required')
                self.assertEqual(self.calls, 0)

    async def test_registered_tool_still_needs_allowlist(self):
        result = await self.build(allowed=frozenset()).run('Research')
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual(self.calls, 0)

    async def test_transient_retry_success_and_charge(self):
        calls = 0
        async def flaky(args, context):
            nonlocal calls
            calls += 1
            if calls < 3:
                raise TransientError('private provider details')
            return {'data': 'ok', 'confidence': 1.0}
        result = await self.build(flaky).run('Research')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(calls, 3)
        self.assertEqual(result['usage']['reserved_cost_units'], 16)
        self.assertNotIn('private', json.dumps(result))

    async def test_retry_exhaustion_and_nonidempotent(self):
        async def unavailable(args, context):
            raise TransientError()
        for idempotent, expected in [(True, 3), (False, 1)]:
            result = await self.build(unavailable, idempotent=idempotent).run('Research')
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(len(result['events']), expected)

    async def test_invalid_or_low_confidence_output_not_retried(self):
        for value in [{'data': 'ok', 'confidence': 0.2},
                      {'data': 'ok', 'confidence': float('nan')},
                      {'data': 'ok', 'confidence': True},
                      {'data': 123, 'confidence': 1}, {'data': 'missing confidence'}]:
            async def bad(args, context):
                return value
            result = await self.build(bad).run('Research')
            self.assertEqual(result['status'], 'review_required')
            self.assertEqual(result['outputs'], {})
            self.assertEqual(len(result['events']), 1)

    async def test_each_budget_blocks_before_tool_call(self):
        for limits in [replace(Limits(), max_attempts=1), replace(Limits(), max_tokens=999),
                       replace(Limits(), max_cost_units=11)]:
            result = await self.build(limits=limits).run('Research')
            self.assertEqual(result['status'], 'budget_exceeded')
            self.assertEqual(self.calls, 0)

    async def test_retry_obeys_global_budget(self):
        async def unavailable(args, context):
            raise TransientError()
        result = await self.build(unavailable, limits=replace(Limits(), max_attempts=2)).run('Research')
        self.assertEqual(result['status'], 'budget_exceeded')
        self.assertEqual(len(result['events']), 1)

    async def test_tool_timeout(self):
        async def slow(args, context):
            await asyncio.sleep(1)
        result = await self.build(slow, limits=replace(Limits(), timeout_seconds=.01, max_retries=0)).run('Research')
        self.assertEqual(result['status'], 'timed_out')

    async def test_global_deadline(self):
        async def slow(args, context):
            await asyncio.sleep(1)
        result = await self.build(slow, limits=replace(Limits(), run_seconds=.01)).run('Research')
        self.assertEqual(result['status'], 'timed_out')
        self.assertEqual(len(result['events']), 1)

    async def test_planner_timeout_and_exception_redaction(self):
        executor = self.build()
        class Slow:
            async def plan(self, request, *, token_cap):
                await asyncio.sleep(1)
        executor.planner = Slow()
        executor.limits = replace(Limits(), timeout_seconds=.01)
        self.assertEqual((await executor.run('Research'))['status'], 'timed_out')
        async def broken(args, context):
            raise RuntimeError('SECRET')
        result = await self.build(broken).run('Research')
        self.assertEqual(result['status'], 'failed')
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertEqual(len(result['events']), 1)

    async def test_run_isolation(self):
        executor = make_executor()
        a, b = await asyncio.gather(executor.run('A'), executor.run('B'))
        self.assertEqual(a, b)
        self.assertEqual(a['usage']['attempts'], 4)

    async def test_cancellation_propagates(self):
        async def cancelled(args, context):
            raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.build(cancelled).run('Research')


class ConfigurationTests(unittest.TestCase):
    def test_invalid_configuration(self):
        for kwargs in [{'max_retries': -1}, {'max_tokens': True}, {'run_seconds': float('inf')},
                       {'min_confidence': float('nan')}]:
            with self.assertRaises(ValueError):
                Limits(**kwargs)

    def test_reservation_is_atomic(self):
        budget = Budget(replace(Limits(), max_tokens=1))
        with self.assertRaises(BudgetExceeded):
            budget.reserve(tokens=2)
        self.assertEqual((budget.attempts, budget.tokens, budget.cost_units), (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
