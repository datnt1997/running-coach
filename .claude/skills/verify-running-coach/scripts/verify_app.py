"""Verification-only ASGI entry point: the real app with the AI boundary faked.

Run via launch.sh (cwd = repo root). The AIClient, the production boundary to
Anthropic/Gemini, is faked, so verification costs nothing and is deterministic,
and GET /verify/sign-in stands in for Google sign-in. The other routes, DB,
migrations and SPA serving are all the real ones. Every AI dependency is
overridden; launch.sh also blanks the real keys.
"""
import json
import os
import re
import tempfile

from fastapi.responses import RedirectResponse

from app.ai.client import AIResponse, ToolCall, TokenUsage
from app.ai.factory import get_ai_client_dep, get_chat_ai_client_dep, get_plan_edit_ai_client_dep
from app.api.fitness_chat import _SYSTEM_PROMPT as FITNESS_PROMPT
from app.auth import SESSION_COOKIE, allowed_emails, make_session_token
from app.main import app

SIGNALS = {"race_distance": "10k", "race_time": "52:00",
           "weekly_km": 40, "longest_run_km": 18}
# (day, type, note): the days the Goal form selects by default. A quarter of the week's Weekly volume each,
# so the week adds up and no run is over the Long run limit (a detailed week with one is refused).
RUNS = [("Mon", "easy", "VERIFY easy"), ("Wed", "easy", "VERIFY steady"),
        ("Fri", "easy", "VERIFY short"), ("Sat", "long", "VERIFY long")]

# `touch` this file to make the next Run comment calls fail; remove it to let them succeed again.
VERIFY_FAIL_FILE = os.path.join(tempfile.gettempdir(), "running-coach-verify", "fail-comment")


def _detail_arguments(prompt: str) -> dict:
    """The weeks the prompt lists under 'Weeks to detail now', each filled from its Weekly volume."""
    section = prompt.split("Weeks to detail now:", 1)[1].split("\n\n", 1)[0]
    weeks = []
    for number, volume in re.findall(r"- Week (\d+) .*?weekly volume ([\d.]+) km", section):
        workouts = []
        for day, kind, note in RUNS:
            km = int(float(volume) / len(RUNS) * 10) / 10  # rounded down, to stay under the limit
            workouts.append({"day": day, "type": kind, "distance_km": km, "pace_zone": "Z2",
                             "notes": note, "segments": [{"intensity": "E", "km": km}]})
        weeks.append({"week_number": int(number), "workouts": workouts})
    return {"summary": "VERIFY-FAKE-PLAN", "weeks": weeks}


class VerifyFakeAI:
    comments = 0

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        usage = TokenUsage(input_tokens=1, output_tokens=1)
        names = {t["name"] for t in tools or []}
        call = None
        if "detail_plan_weeks" in names:  # Goal call, lazy week detailing and redo
            call = ToolCall(name="detail_plan_weeks", arguments=_detail_arguments(messages[1]["content"]))
        elif "comment_run" in names:  # Run comment; VERIFY_FAIL_FILE makes it fail while that file exists
            if os.path.exists(VERIFY_FAIL_FILE):
                raise RuntimeError("VERIFY: forced AI failure")
            VerifyFakeAI.comments += 1
            answer = {"comment": f"**VERIFY comment** #{VerifyFakeAI.comments}", "pace_adherence": "on_target",
                      "hr_adherence": "on_target", "load_adherence": "on_target"}
            asked = tools[0]["parameters"]["properties"]
            call = ToolCall(name="comment_run", arguments={k: v for k, v in answer.items() if k in asked})
        if call:
            return AIResponse(content="", usage=usage, tool_calls=[call])
        if tools:  # plan edit, or a tool this fake does not know: no tool call
            return AIResponse(content="", usage=usage)
        if not messages[0]["content"].startswith(FITNESS_PROMPT):  # Plan chat and summaries
            return AIResponse(content="VERIFY chat reply", usage=usage)
        # Fitness chat: first user turn is the distance answer, the second ends the chat.
        if sum(1 for m in messages if m["role"] == "user") < 2:
            return AIResponse(content="Thời gian thi đấu gần nhất của bạn là bao nhiêu?", usage=usage)
        return AIResponse(content="Tuyệt vời!\n\n```json\n" + json.dumps(SIGNALS) + "\n```", usage=usage)


for dependency in (get_ai_client_dep, get_chat_ai_client_dep, get_plan_edit_ai_client_dep):
    app.dependency_overrides[dependency] = VerifyFakeAI


# Exists only in this entry point, never in app.main: it signs anyone in without a credential.
@app.get("/verify/sign-in", include_in_schema=False)
def verify_sign_in() -> RedirectResponse:
    response = RedirectResponse("/app")
    response.set_cookie(SESSION_COOKIE, make_session_token(min(allowed_emails())),
                        httponly=True, samesite="lax", path="/")
    return response
