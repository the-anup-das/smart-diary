"""The JSON schema that is sent with a request allows the answer that is asked for. Many servers let a model write nothing else."""
import ast
from pathlib import Path

import pytest
from pydantic import BaseModel, Field

import llm_router as lr
from routers.analyze import DailyIntentionsSchema, FeedbackReportSchema
from routers.calm import ResetPlanSchema
from routers.insights import WeeklyReviewSchema
from skills.decision_agent import OrchestratorOutput, PathEvaluationModel, SynthesisOutputModel
from tests.test_ai_contracts import _good_report

BACKEND = Path(__file__).resolve().parent.parent


def _full_report():
    """With something in every list."""
    report = _good_report().model_dump()
    report["energyAnalysis"].update(controllables=[{"item": "Bedtime", "reframe": "Sleep early"}], uncontrollables=[{"item": "Weather", "reframe": "It passes"}])
    report["stimulation"]["behaviours"] = [{"behaviour": "gaming", "category": "gaming", "trigger": "boredom", "timeOfDay": "night", "lostControl": True}]
    return FeedbackReportSchema(**{
        **report, "detectedDecision": "Whether to move", "grammarFixes": [{"original": "i goes", "correction": "I go", "explanation": "Agreement"}],
        "cognitiveReframes": [{"negativeThought": "I always fail", "reframe": "Today was hard"}]})


ANSWERS = [
    _good_report(),
    _full_report(),
    DailyIntentionsSchema(intentions=["What matters today?"]),
    WeeklyReviewSchema(narrative="A week", winsOfTheWeek=["A run"], challenges=[], recurringThemes=["work"], moodArc="It rose", nextWeekFocus="Rest"),
    ResetPlanSchema(loopThought="You replay it", ruminationType="mixed", acknowledgement="It is heavy", letGo="The past", whatMatters="Sleep",
                    visualisation=["You walk"] * 4, affirmations=["I am calm"] * 3, lessonQuestion="What does it teach?"),
    OrchestratorOutput(paths=["Stay", "Go"], factors=[{"name": "Money", "description": "It has to last"}]),
    PathEvaluationModel(factors=[{"factor_name": "Money", "positive_impact": "More", "negative_impact": "None"}]),
    SynthesisOutputModel(summary="Two ways", blindspots=["Sleep"], recommendation="Go"),
    lr._Probe(ok=True),
]
KNOWN = {"type", "properties", "required", "additionalProperties", "items", "anyOf", "enum", "const", "$ref", "$defs", "default", "minItems", "maxItems"}


def problems(value, schema, definitions, where="answer"):
    """What a server that enforces the schema finds wrong with an answer."""
    assert set(schema) <= KNOWN, (where, set(schema) - KNOWN)
    if "$ref" in schema:
        return problems(value, definitions[schema["$ref"].removeprefix("#/$defs/")], definitions, where)
    if "anyOf" in schema:
        found = [problems(value, part, definitions, where) for part in schema["anyOf"]]
        return [] if [] in found else sum(found, [])
    if "const" in schema or "enum" in schema:
        return [] if value in schema.get("enum", [schema.get("const")]) else [f"{where}: {value!r} is not allowed"]
    kind = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "null": type(None), "array": list, "object": dict}[schema["type"]]
    if not isinstance(value, kind) or isinstance(value, bool) and schema["type"] != "boolean":
        return [f"{where} is not of type {schema['type']}"]
    if schema["type"] == "array":
        return [problem for item in value for problem in problems(item, schema["items"], definitions, f"{where}[]")]
    if schema["type"] != "object":
        return []
    fields = schema.get("properties", {})
    found = [f"{where}.{name} is missing" for name in schema.get("required", []) if name not in value]
    found += [f"{where}.{name} is not in the schema" for name in value if name not in fields and schema.get("additionalProperties") is False]
    return found + [problem for name in value if name in fields for problem in problems(value[name], fields[name], definitions, f"{where}.{name}")]


def objects(schema):
    """Every object that the schema describes, at any depth."""
    if isinstance(schema, dict):
        if "properties" in schema and schema.get("type") == "object":
            yield schema
        for part in schema.values():
            yield from objects(part)
    elif isinstance(schema, list):
        for part in schema:
            yield from objects(part)


@pytest.mark.parametrize("answer", ANSWERS, ids=lambda answer: type(answer).__name__)
def test_a_complete_answer_fits_the_schema_that_is_sent(answer):
    model = type(answer)
    sent = lr.lean_json_schema(model)
    assert problems(answer.model_dump(mode="json"), sent, sent.get("$defs", {})) == []
    for part in objects(sent):
        assert set(part.get("required", [])) <= set(part["properties"]), part
    whole = {name for part in objects(model.model_json_schema()) for name in part["properties"]}
    assert {name for part in objects(sent) for name in part["properties"]} == whole


class Tricky(BaseModel):
    """Fields that are called like the words that are left out of a schema."""
    class Part(BaseModel):
        title: str = Field(description="A title", examples=["One"])
        examples: list[str]

    description: str = Field(description="What it is", min_length=1)
    minimum: int = Field(ge=1, le=5)
    properties: dict[str, "Tricky.Part"] | None = None
    type: Part


def test_only_what_describes_a_field_is_left_out():
    sent = lr.lean_json_schema(Tricky)
    assert set(sent["properties"]) == {"description", "minimum", "properties", "type"}
    assert set(sent["$defs"]["Part"]["properties"]) == {"title", "examples"}
    assert sent["properties"]["minimum"] == {"type": "integer"} and sent["$defs"]["Part"]["properties"]["title"] == {"type": "string"}
    assert sent["additionalProperties"] is sent["$defs"]["Part"]["additionalProperties"] is False


def test_every_schema_the_app_sends_is_tried():
    """If this fails, a new kind of answer is asked for: add one to ANSWERS."""
    asked = set()
    for path in [BACKEND / "llm_router.py", *(BACKEND / "routers").glob("*.py"), *(BACKEND / "skills").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] in ("structured", "_ask", "lean_json_schema"):
                asked |= {part.id for part in node.args if isinstance(part, ast.Name) and part.id[0] in "_ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    assert asked == {type(answer).__name__ for answer in ANSWERS}
