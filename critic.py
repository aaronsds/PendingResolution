"""Critic pass and yes/no calibration, shared by the live bot and the replay tools.

Critic: after the bot's forecasts on a yes/no question, one more call reads the
question, the research and the forecasters' reasoning, argues against them in
both directions, and gives its own probability. The Summer 2026 winner (laertes)
used a critic loop; we use a single pass because Ember answers one request at a
time and MiniBench questions are open only about 3 hours.

Calibration: a small shift in log-odds fitted on our resolved yes/no questions
(BOT_LOGIT_SHIFT). Positive moves every forecast toward Yes.
"""

import math
import os
import re
from datetime import datetime

CRITIC_PROMPT = """You are the critic on a forecasting team. Your teammates have each forecast the yes/no question below. Your job is to find where they are wrong, in either direction, and then give your own probability.

Question: {title}

{details}

Research the team used, and their reasoning:
{reasoning}

Their probabilities of Yes: {probs}

Today is {today}.

Work through these, briefly:
1. Which kind of event is this? A routine or scheduled thing that usually happens (an extension, a regular data release, a count passing a low bar, an institution doing what it normally does), or a one-off outcome that needs many parties to agree or act, which usually slips or fails?
2. What exactly must happen for Yes under the resolution criteria, and by when? Is the team's "status quo" really the status quo?
3. The strongest argument that the team is too high, and the strongest that it is too low. Which is better supported by the research (not by your own assumptions)?
4. Did the team over-weight a single report, a rumour, or an insider saying something is "expected"?

Do not move far from the team unless one of these points clearly applies.
The last thing you write is your final answer as: "Probability: ZZ%", 0-100"""


def critic_prompt(title: str, details: str, reasoning: str, probs: list[float]) -> str:
    return CRITIC_PROMPT.format(
        title=title,
        details=details.strip()[:6000],
        reasoning=reasoning.strip()[:24000],
        probs=", ".join(f"{p:.0%}" for p in probs),
        today=datetime.now().strftime("%Y-%m-%d"),
    )


def parse_probability(text: str) -> float | None:
    found = re.findall(r"Probability:\s*\**\s*([0-9]+(?:\.[0-9]+)?)\s*%", text or "")
    if not found:
        return None
    return max(0.0, min(1.0, float(found[-1]) / 100))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def shift(p: float, delta: float | None = None) -> float:
    """Apply the fitted yes/no calibration shift (log-odds)."""
    if delta is None:
        delta = float(os.getenv("BOT_LOGIT_SHIFT") or 0.0)
    if not delta:
        return p
    return 1 / (1 + math.exp(-(logit(p) + delta)))


def combine(team: list[float], critic: float | None, mode: str | None = None) -> float:
    """How the critic's number is used. 'mean' = average of team median and critic."""
    team = sorted(team)
    n = len(team)
    median = team[n // 2] if n % 2 else (team[n // 2 - 1] + team[n // 2]) / 2
    if critic is None:
        return median
    mode = mode or os.getenv("BOT_CRITIC_MODE") or "mean"
    if mode == "replace":
        return critic
    if mode == "off":
        return median
    return (median + critic) / 2
