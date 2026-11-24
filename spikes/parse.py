"""Spike: structured parse with a Pydantic model (anthropic SDK). Needs ANTHROPIC_API_KEY to run live."""
import inspect, os
from anthropic import Anthropic
from pydantic import BaseModel

class Mini(BaseModel):
    position: str
    budget_eur: int
    target_league: str | None

sig = inspect.signature(Anthropic(api_key="x").messages.parse)
print("parse params:", [p for p in sig.parameters if p in ("output_format", "output_config", "model", "max_tokens", "system", "messages")])
if os.environ.get("ANTHROPIC_API_KEY"):
    c = Anthropic()
    r = c.messages.parse(model="claude-sonnet-5-5", max_tokens=1024, output_format=Mini,
        messages=[{"role": "user", "content": "left back under 3M who fits LaLiga (ES1)"}])
    print(r.parsed_output, r.usage)
