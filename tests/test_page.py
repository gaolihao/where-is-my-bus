"""The page in a real browser, with the made-up city."""

import hashlib
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from bus import app as server
from bus.rules import Rules

from .conftest import NOON

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def address(schedule, tmp_path, monkeypatch):
    import uvicorn

    source = schedule.db.execute("PRAGMA database_list").fetchone()[2]
    (tmp_path / "schedule.db").write_bytes(Path(source).read_bytes())
    Rules([]).save(tmp_path / "rules.json")

    async def nothing(app):
        return

    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "watch", nothing)
    monkeypatch.setattr(server, "renew", nothing)
    monkeypatch.setattr("bus.assistant.time.time", lambda: NOON)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(server.app, port=port, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    for _ in range(100):
        if running.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    running.should_exit = True
    thread.join(5)


@pytest.fixture
def page(address):
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except playwright.Error:
            try:
                browser = p.chromium.launch(channel="chrome")
            except playwright.Error:
                if "CI" in os.environ:  # on GitHub it must run, not quietly skip
                    raise
                pytest.skip("There's no browser here.")
        page = browser.new_page(timezone_id="Asia/Tokyo")  # times are always Toronto's
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(address)
        yield page
        browser.close()
        assert errors == []


def ask(page, text):
    page.fill("#text", text)
    page.keyboard.press("Enter")


def test_a_trip_is_drawn_with_its_steps(page):
    ask(page, "queen and bathurst to queen and university")
    page.wait_for_selector(".steps .route")
    said = page.inner_text("#answer")
    assert "12:05 pm to 12:15 pm" in said and "10 min" in said
    assert page.inner_text(".steps .route") == "501"
    page.click(".when")


def test_a_question_back_and_its_answer(page):
    ask(page, "how do i get to queen and university")
    page.wait_for_function("document.body.innerText.includes('Where are you starting from?')")
    ask(page, "queen and bathurst")
    page.wait_for_selector(".steps .route")


def test_the_last_one(page):
    ask(page, "last 501 at queen and spadina")
    page.wait_for_selector(".board li")
    assert "12:30 am" in page.inner_text(".board")


def test_a_question_carries_the_fingerprint_that_amazon_checks(page):
    with page.expect_request("**/ask") as sent:
        ask(page, "last 501 at queen and spadina")
    body = sent.value.post_data_buffer
    assert sent.value.headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest()
