"""Model providers. The offline planner needs no key; Claude is used when ANTHROPIC_API_KEY is set."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .planner import OfflinePlanner, PlanError
from .repair import heuristic_fix


@dataclass
class Context:
    schema_text: str
    dialect: str
    glossary: dict = field(default_factory=dict)
    examples: list[dict] = field(default_factory=list)
    planner: OfflinePlanner | None = None


class LLMError(Exception):
    pass


class OfflineLLM:
    name = "offline"

    def generate(self, question: str, ctx: Context) -> str:
        try:
            return ctx.planner.plan(question)
        except PlanError as e:
            raise LLMError(str(e)) from e

    def repair(self, question: str, sql: str, error: str, ctx: Context) -> str:
        fixed = heuristic_fix(sql, error, ctx.planner.s if ctx.planner else None)
        if fixed == sql:
            raise LLMError(f"offline mode can't fix this error: {error}")
        return fixed


RULES = """You write one SQL query for the {dialect} database described below.
Rules:
- Reply with a single read-only SELECT (CTEs allowed) inside one ```sql block, and nothing after it.
- Use only tables and columns that appear in the schema. Qualify columns when joining.
- Use the business glossary definitions exactly when the question uses those terms.
- Give result columns short readable aliases. Order results when ranking.
- If the question cannot be answered from this schema, reply with: CANNOT_ANSWER: <reason>"""


class ClaudeLLM:
    """Uses the official Anthropic SDK. Model and effort come from the environment."""
    name = "claude"

    def __init__(self, model: str | None = None):
        import anthropic  # optional dependency: pip install querent[claude]
        self.client = anthropic.Anthropic()
        self.model = model or os.environ.get("QUERENT_MODEL", "claude-opus-5-6")
        self.effort = os.environ.get("QUERENT_EFFORT", "medium")

    def _prompt(self, ctx: Context) -> str:
        gl = "\n".join(f"- {k}: {v['sql']}" + (f" WHERE {v['filter']}" if v.get("filter") else "") + f" ({v.get('means', '')})"
                       for k, v in ctx.glossary.items())
        ex = "\n\n".join(f"Q: {e['question']}\n```sql\n{e['sql']}\n```" for e in ctx.examples)
        return (RULES.format(dialect=ctx.dialect) + f"\n\n## Schema\n{ctx.schema_text}"
                + (f"\n\n## Business glossary\n{gl}" if gl else "") + (f"\n\n## Worked examples\n{ex}" if ex else ""))

    def _ask(self, system: str, user: str) -> str:
        resp = self.client.beta.messages.create(
            model=self.model, max_tokens=4000, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise LLMError("the model declined this question")
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if "CANNOT_ANSWER" in text:
            raise LLMError(text.split("CANNOT_ANSWER:", 1)[-1].strip() or "the schema can't answer this")
        m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
        sql = (m.group(1) if m else text).strip()
        if not sql:
            raise LLMError("the model returned no SQL")
        return sql

    def generate(self, question: str, ctx: Context) -> str:
        return self._ask(self._prompt(ctx), question)

    def repair(self, question: str, sql: str, error: str, ctx: Context) -> str:
        return self._ask(self._prompt(ctx), f"Question: {question}\n\nThis query failed:\n```sql\n{sql}\n```\nError: {error}\n\nWrite a corrected query.")


def make_llm(name: str | None = None):
    name = (name or os.environ.get("QUERENT_LLM") or ("claude" if os.environ.get("ANTHROPIC_API_KEY") else "offline")).lower()
    return ClaudeLLM() if name == "claude" else OfflineLLM()
