"""Audit probe: the eval's _ModelCalls counter on a provider whose answer() delegates to stream_answer()."""
import asyncio
from app.evaluation.assistant_eval import _ModelCalls
from app.adapters.ai.claude_cli import ClaudeCodeCLIProvider

worker_runs = 0
class Fake(ClaudeCodeCLIProvider):
    def __init__(self):  # no config: only the delegation structure of the real class is used
        self._max_context_chars, self._timeout, self._config_problem = 10_000, 5.0, None
        self._instructions = type("I", (), {"for_task": staticmethod(lambda t: "")})()
    async def _run(self, system_prompt, prompt, timeout):  # one model request = one worker /v1/run
        global worker_runs
        worker_runs += 1
        yield {"type": "result", "text": "ok"}

p = Fake()
c = _ModelCalls(p)
from app.adapters.ai.base import AnswerOptions
asyncio.run(p.answer("q", [], AnswerOptions(terms=[])))
print("worker runs:", worker_runs, "counted model calls:", c.count)
