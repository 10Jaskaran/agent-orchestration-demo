"""Original, offline orchestration demonstration. Not production code."""
from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol


class Rejected(Exception):
    """Invalid or unauthorized plan/output; do not retry."""


class BudgetExceeded(Exception):
    pass


class TransientError(Exception):
    """Adapter explicitly declares a temporary failure."""


@dataclass(frozen=True)
class Limits:
    max_steps: int = 8
    max_attempts: int = 12  # Includes planning and failed tool calls.
    max_tokens: int = 4000  # Conservative model reservations, not measured usage.
    max_cost_units: int = 100  # Integer accounting units, not dollars.
    max_retries: int = 2  # Additional attempts per idempotent tool.
    timeout_seconds: float = 2.0
    run_seconds: float = 10.0
    min_confidence: float = 0.8

    def __post_init__(self):
        for field in ('max_steps', 'max_attempts', 'max_tokens', 'max_cost_units', 'max_retries'):
            value = getattr(self, field)
            if type(value) is not int or value < 0:
                raise ValueError(f'{field} must be a nonnegative integer')
        for field in ('timeout_seconds', 'run_seconds'):
            value = getattr(self, field)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{field} must be finite and positive')
        if type(self.min_confidence) not in (int, float) or not math.isfinite(self.min_confidence) or not 0 <= self.min_confidence <= 1:
            raise ValueError('min_confidence must be in [0, 1]')


@dataclass
class Budget:
    limits: Limits
    attempts: int = 0
    tokens: int = 0
    cost_units: int = 0

    def reserve(self, *, tokens: int = 0, cost: int = 0):
        if type(tokens) is not int or type(cost) is not int or min(tokens, cost) < 0:
            raise ValueError('Reservations must be nonnegative integers')
        if (self.attempts + 1 > self.limits.max_attempts
                or self.tokens + tokens > self.limits.max_tokens
                or self.cost_units + cost > self.limits.max_cost_units):
            raise BudgetExceeded('Attempt, token, or cost budget exhausted')
        self.attempts += 1
        self.tokens += tokens
        self.cost_units += cost  # No refund on failure: conservative accounting.


Validator = Callable[[Any], None]


@dataclass(frozen=True)
class Tool:
    run: Callable[[dict, dict], Awaitable[Any]]
    validate_args: Validator
    validate_output: Validator
    cost_units: int = 1
    idempotent: bool = False

    def __post_init__(self):
        if type(self.cost_units) is not int or self.cost_units < 0:
            raise ValueError('Tool cost must be a nonnegative integer')


class Planner(Protocol):
    async def plan(self, request: str, *, token_cap: int) -> str:
        """Return JSON. Adapter must enforce cap on total input + output tokens."""


def exact_object(value: Any, keys: set[str]):
    if type(value) is not dict or set(value) != keys:
        raise Rejected('Unexpected object fields')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected('Duplicate JSON key')
        result[key] = value
    return result


def parse_plan(raw: str, registry: dict[str, Tool], allowed: frozenset[str], limits: Limits):
    if type(raw) is not str or len(raw.encode('utf-8')) > 32768:
        raise Rejected('Plan must be bounded JSON text')
    try:
        plan = json.loads(raw, object_pairs_hook=_unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(Rejected('Nonfinite JSON')))
    except (ValueError, RecursionError) as exc:
        raise Rejected('Malformed JSON') from exc
    exact_object(plan, {'steps'})
    steps = plan['steps']
    if type(steps) is not list or not 1 <= len(steps) <= limits.max_steps:
        raise Rejected('Invalid step count')
    seen = set()
    for step in steps:
        exact_object(step, {'id', 'tool', 'args'})
        sid, name = step['id'], step['tool']
        if type(sid) is not str or not sid.isascii() or not sid.isidentifier() or len(sid) > 64 or sid in seen:
            raise Rejected('Invalid or duplicate step ID')
        seen.add(sid)
        if type(name) is not str or name not in allowed or name not in registry:
            raise Rejected('Tool is not authorized')
        if type(step['args']) is not dict:
            raise Rejected('Arguments must be an object')
        registry[name].validate_args(step['args'])
    return steps


class Executor:
    def __init__(self, planner: Planner, tools: dict[str, Tool], allowed: frozenset[str],
                 limits: Limits = Limits(), *, planning_tokens: int = 1000,
                 planning_cost: int = 10):
        for value in (planning_tokens, planning_cost):
            if type(value) is not int or value < 0:
                raise ValueError('Planning reservations must be nonnegative integers')
        self.planner, self.tools, self.allowed = planner, dict(tools), frozenset(allowed)
        self.limits = limits
        self.planning_tokens, self.planning_cost = planning_tokens, planning_cost

    async def run(self, request: str) -> dict:
        if type(request) is not str or not request.strip() or len(request) > 8000:
            raise Rejected('Request must be nonempty bounded text')
        budget = Budget(self.limits)  # Per-run state, safe from cross-run leakage.
        events, outputs = [], {}
        status = 'completed'
        try:
            async with asyncio.timeout(self.limits.run_seconds):
                budget.reserve(tokens=self.planning_tokens, cost=self.planning_cost)
                async with asyncio.timeout(self.limits.timeout_seconds):
                    raw = await self.planner.plan(request, token_cap=self.planning_tokens)
                steps = parse_plan(raw, self.tools, self.allowed, self.limits)
                # Validate the whole plan before executing any tool.
                for step in steps:
                    tool = self.tools[step['tool']]
                    for attempt in range(self.limits.max_retries + 1):
                        budget.reserve(cost=tool.cost_units)
                        events.append({'step': step['id'], 'attempt': attempt + 1})
                        try:
                            async with asyncio.timeout(self.limits.timeout_seconds):
                                # JSON copy prevents accidental mutation of earlier outputs.
                                value = await tool.run(json.loads(json.dumps(step['args'])),
                                                       json.loads(json.dumps(outputs)))
                            exact_object(value, {'data', 'confidence'})
                            confidence = value['confidence']
                            if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
                                raise Rejected('Invalid confidence')
                            tool.validate_output(value['data'])
                            try:
                                encoded = json.dumps(value, allow_nan=False)
                            except (ValueError, TypeError, RecursionError) as exc:
                                raise Rejected('Non-JSON output') from exc
                            if len(encoded.encode('utf-8')) > 32768:
                                raise Rejected('Output too large')
                            if confidence < self.limits.min_confidence:
                                raise Rejected('Human review required')
                            outputs[step['id']] = json.loads(encoded)
                            break
                        except (TransientError, TimeoutError):
                            if not tool.idempotent or attempt == self.limits.max_retries:
                                raise
                            await asyncio.sleep(min(0.01 * 2 ** attempt, 0.2))
        except Rejected:
            status = 'review_required'
        except BudgetExceeded:
            status = 'budget_exceeded'
        except TimeoutError:
            status = 'timed_out'
        except Exception:
            # Do not expose provider errors, prompts, arguments or secrets in events.
            status = 'failed'
        return {'status': status, 'outputs': outputs, 'events': events,
                'usage': {'attempts': budget.attempts, 'reserved_tokens': budget.tokens,
                          'reserved_cost_units': budget.cost_units}}
