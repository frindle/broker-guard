"""Site drift is reported to the job queue as a shape (tag and attribute names), never as text. All data is FAKE."""
import json

from broker_guard import escalate, recipe_check, search_forms

PAGE = """<html lang="en"><body><h1>Results for Testy Mctestface in Springfield</h1>
<form id="f1" action="https://example.com/s?q=testy.mctestface@example.invalid"><input name="q" value="Testy Mctestface">
<p>Call +1-555-0100 about $12.50</p></form></body></html>"""
LEAKS = ("Testy", "Mctestface", "Springfield", "555", "example", "12.50", "invalid")


class FakePage:
    def __init__(self, html=PAGE, present=()):
        self.html, self.present = html, set(present)

    def goto(self, url, wait_until=None):
        pass

    def wait_for_timeout(self, ms):
        pass

    def inner_text(self, sel):
        return "search results"

    def title(self):
        return "Search"

    def query_selector_all(self, sel):
        return [object()] if sel in self.present else []

    def content(self):
        return self.html

    def close(self):
        pass


class Recorder:
    def __init__(self, status=200):
        self.status, self.bodies = status, []

    def __call__(self, url, headers, body, timeout):
        if self.status == "boom":
            raise RuntimeError("queue down")
        self.bodies.append(json.loads(body))
        return self.status


def _recipes():
    return {k: search_forms.RECIPES[k] for k in sorted(search_forms.RECIPES)[:1]}


def _run(page):
    return recipe_check.check_all(lambda: page, search_recipes=_recipes(), optout_recipes={})


def _wire(monkeypatch, post):
    rep = escalate.Reporter("example/repo", "search-form-drift", "http://queue.example.com", "tok", post=post)
    monkeypatch.setattr(recipe_check, "_reporter", lambda component: rep)


def test_drift_reports_a_shape_with_no_text_content(monkeypatch):
    rec = Recorder()
    _wire(monkeypatch, rec)
    reports = _run(FakePage())
    assert reports[0]["status"] == "drift"
    body = rec.bodies[0]
    assert (body["component"], body["error_class"], body["signal"]) == ("search-form-drift", "selector", "selector-drift")
    assert body["fixture"]["text"].startswith("html @lang")
    assert set(body["fields"]) == {"shape", "leg", "broker_id", "step", "missing", "ambiguous"}
    assert body["fields"]["leg"] == "search"
    blob = json.dumps({k: v for k, v in body.items() if k != "repo"})
    for leak in LEAKS:
        assert leak not in blob


def test_no_call_when_the_selectors_still_match(monkeypatch):
    rec = Recorder()
    _wire(monkeypatch, rec)
    recipe = next(iter(_recipes().values()))
    page = FakePage(present={sel for sel, _ in recipe_check.selectors_for_search(recipe)})
    assert _run(page)[0]["status"] == "ok"
    assert rec.bodies == []


def test_off_unless_all_three_env_vars_are_set(monkeypatch):
    recipe_check._REPORTERS.clear()
    for name in ("ESCALATION_QUEUE_URL", "ESCALATION_QUEUE_TOKEN", "ESCALATION_REPO"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ESCALATION_QUEUE_URL", "http://queue.example.com")
    monkeypatch.setenv("ESCALATION_REPO", "example/repo")  # token missing
    calls = []
    monkeypatch.setattr(escalate, "_default_post", lambda *a: calls.append(a) or 200)
    assert recipe_check._reporter("search-form-drift") is None
    assert _run(FakePage())[0]["status"] == "drift"
    assert calls == []
    recipe_check._REPORTERS.clear()


def test_a_failing_reporter_never_breaks_the_check(monkeypatch):
    _wire(monkeypatch, Recorder("boom"))
    assert _run(FakePage())[0]["status"] == "drift"

    def explode(component):
        raise RuntimeError("reporter bug")
    monkeypatch.setattr(recipe_check, "_reporter", explode)
    assert _run(FakePage())[0]["status"] == "drift"

    class NoContent(FakePage):
        def content(self):
            raise RuntimeError("page gone")
    _wire(monkeypatch, Recorder())
    assert _run(NoContent())[0]["status"] == "drift"


def test_a_blocked_page_is_not_reported(monkeypatch):
    rec = Recorder()
    _wire(monkeypatch, rec)
    page = FakePage()
    page.inner_text = lambda sel: "Verify you are human. Just a moment..."
    page.title = lambda: "Just a moment..."
    assert _run(page)[0]["status"] != "drift"
    assert rec.bodies == []


def test_the_default_post_refuses_a_non_http_url():
    import pytest
    for url in ("file:///etc/hostname", "ftp://queue.example.com/x", "queue.example.com/x"):
        with pytest.raises(ValueError):
            escalate._default_post(url, {}, b"{}", 1)
