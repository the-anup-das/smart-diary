"""A local server that hangs, or answers with something else than a model does, has failed like one that is off: the fallback steps in."""
import httpx
import pytest

import llm_router as lr
from tests.test_choice_changes import CLOUD, KINDS, LOCAL, failing, once, world  # noqa: F401 - `world` is a fixture

HTML = {"Content-Type": "text/html"}
SSE = {"Content-Type": "text/event-stream"}


def hangs(request):
    raise httpx.ReadTimeout("timed out", request=request)


def stops_answering(request):
    """It sends the beginning of an answer, and then nothing."""
    def body():
        yield b": ping\n\n"
        raise httpx.ReadTimeout("timed out", request=request)
    return httpx.Response(200, headers=SSE, content=body())


NOT_AN_ANSWER = {
    "an error with status 200": lambda request: httpx.Response(200, json={"error": "Unexpected endpoint or method. (POST /chat/completions)"}),
    "a web page": lambda request: httpx.Response(200, text="<html>Router</html>", headers=HTML),
    "JSON that is broken": lambda request: httpx.Response(200, text="{", headers={"Content-Type": "application/json"}),
    "a list": lambda request: httpx.Response(200, json=["a"]),
    "no choices": lambda request: httpx.Response(200, json={"id": "1", "choices": []}),
    "no message": lambda request: httpx.Response(200, json={"id": "1", "choices": [{"index": 0}]}),
    "no text": lambda request: httpx.Response(200, json={"id": "1", "choices": [{"index": 0, "message": {"role": "assistant", "content": ""}}]}),
    "a stream without a word": lambda request: httpx.Response(200, headers=SSE, text='data: {"choices": [{"index": 0, "delta": {"role": "assistant"}}]}\n\ndata: [DONE]\n\n'),
}


@pytest.mark.parametrize("kind", KINDS)
def test_a_request_that_timed_out_is_not_repeated(world, kind):  # noqa: F811
    world.answers[LOCAL] = hangs
    KINDS[kind](world.router())
    assert world.hosts() == [LOCAL, CLOUD]

    world.asked.clear()
    world.answers[CLOUD] = hangs
    with pytest.raises(lr.LLMUnavailable):
        KINDS[kind](world.router())
    assert world.hosts() == [LOCAL, CLOUD]


@pytest.mark.parametrize("kind", KINDS)
def test_other_failures_are_tried_once_more(world, kind):  # noqa: F811
    world.choose(local_llm_fallback=False)
    for answer in (failing, lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused", request=request))):
        world.asked.clear()
        world.answers[LOCAL] = answer
        with pytest.raises(lr.LLMUnavailable):
            KINDS[kind](world.router())
        assert world.hosts() == [LOCAL, LOCAL]


def test_after_a_timeout_the_fallback_still_has_to_be_allowed(world):  # noqa: F811
    world.answers[LOCAL] = once(lambda: world.choose(local_llm_fallback=False), hangs)
    with pytest.raises(lr.LLMUnavailable):
        KINDS["text"](world.router())
    assert world.hosts() == [LOCAL]


def test_a_stream_that_stops_before_its_first_word_falls_back(world):  # noqa: F811
    world.answers[LOCAL] = stops_answering
    assert "7" in KINDS["stream"](world.router()) and world.hosts() == [LOCAL, CLOUD]


@pytest.mark.parametrize("what", NOT_AN_ANSWER)
@pytest.mark.parametrize("kind", KINDS)
def test_what_is_no_answer_is_a_failure(world, kind, what, capsys):  # noqa: F811
    world.answers[LOCAL] = NOT_AN_ANSWER[what]
    assert "7" in str(KINDS[kind](world.router())) and world.hosts()[-1] == CLOUD
    world.choose(local_llm_fallback=False)
    with pytest.raises(lr.LLMUnavailable):
        KINDS[kind](world.router())


@pytest.mark.parametrize("what", NOT_AN_ANSWER)
def test_the_same_from_openai_itself(world, monkeypatch, what):  # noqa: F811
    """OpenAI's library checks the answer there by itself, and fails in ways of its own."""
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    world.choose(ai_mode="cloud")
    world.answers["api.openai.com"] = NOT_AN_ANSWER[what]
    with pytest.raises(lr.LLMUnavailable):
        KINDS["structured"](world.router())
