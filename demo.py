"""Fictional acquisition → insight → report workflow; no network or LLM calls."""
import asyncio
import json
from executor import Executor, Rejected, Tool, exact_object


class DemoPlanner:
    async def plan(self, request, *, token_cap):
        return json.dumps({'steps': [
            {'id': 'research', 'tool': 'collect', 'args': {}},
            {'id': 'insights', 'tool': 'analyze', 'args': {}},
            {'id': 'report', 'tool': 'report', 'args': {}},
        ]})


def no_args(value):
    exact_object(value, set())


def records(value):
    if type(value) is not list or not 1 <= len(value) <= 20:
        raise Rejected('Expected bounded records')
    for item in value:
        exact_object(item, {'source', 'mentions'})
        if type(item['source']) is not str or type(item['mentions']) is not int or item['mentions'] < 0:
            raise Rejected('Invalid record')


def insight(value):
    exact_object(value, {'total_mentions', 'source_count'})
    if any(type(v) is not int or v < 0 for v in value.values()):
        raise Rejected('Invalid insight')


def report_text(value):
    if type(value) is not str or not 1 <= len(value) <= 2000:
        raise Rejected('Invalid report')


async def collect(args, context):
    return {'data': [{'source': 'fictional-news', 'mentions': 12},
                     {'source': 'fictional-survey', 'mentions': 8}], 'confidence': 1.0}


async def analyze(args, context):
    data = context['research']['data']
    return {'data': {'total_mentions': sum(r['mentions'] for r in data),
                     'source_count': len(data)}, 'confidence': 1.0}


async def report(args, context):
    data = context['insights']['data']
    return {'data': f"DEMO ONLY: {data['total_mentions']} fictional mentions across "
                    f"{data['source_count']} synthetic sources.", 'confidence': 1.0}


def make_executor():
    tools = {'collect': Tool(collect, no_args, records, idempotent=True),
             'analyze': Tool(analyze, no_args, insight, idempotent=True),
             'report': Tool(report, no_args, report_text, idempotent=True)}
    return Executor(DemoPlanner(), tools, frozenset(tools))


if __name__ == '__main__':
    print(json.dumps(asyncio.run(make_executor().run('Summarize fictional research')), indent=2))
