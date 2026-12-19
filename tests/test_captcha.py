"""代解任务构造：站点换验证码厂商时，这里保证任务类型与字段名跟着走。"""

from majoul import captcha, review


class _Fake(captcha.YesCaptcha):
    """不发网络请求，只记录 createTask 的负载。"""

    def __init__(self, solution=None):
        self.client_key = "k"
        self.timeout = 5
        self.poll = 0.0
        self.calls: list[tuple[str, dict]] = []
        self._solution = solution or {"token": "tok"}

    def _post(self, endpoint: str, payload: dict) -> dict:
        self.calls.append((endpoint, payload))
        if endpoint == "createTask":
            return {"taskId": "t1"}
        return {"status": "ready", "solution": self._solution}


def test_hcaptcha_task_type():
    fake = _Fake({"gRecaptchaResponse": "P1_abc"})
    token = fake.solve_hcaptcha("site-key", "https://example.test/")

    assert token == "P1_abc"
    task = fake.calls[0][1]["task"]
    assert task["type"] == "HCaptchaTaskProxyless"  # 小写 l，写成 ProxyLess 会被拒
    assert task["websiteKey"] == "site-key"


def test_turnstile_task_type_and_action():
    fake = _Fake({"token": "0.abc"})
    token = fake.solve_turnstile("0xSITEKEY", "https://example.test/", action="review")

    assert token == "0.abc"
    task = fake.calls[0][1]["task"]
    assert task["type"] == "TurnstileTaskProxyless"
    assert task["websiteKey"] == "0xSITEKEY"
    assert task["pageAction"] == "review"


def test_turnstile_omits_action_when_absent():
    fake = _Fake()
    fake.solve_turnstile("0xSITEKEY", "https://example.test/")
    assert "pageAction" not in fake.calls[0][1]["task"]


def test_token_fields_cover_both_vendors():
    """回填要同时认 hCaptcha 与 Turnstile 的字段名，否则换厂商后令牌写不进去。"""
    joined = " ".join(review._TOKEN_FIELDS)
    assert "h-captcha-response" in joined
    assert "cf-turnstile-response" in joined


def test_classify_page_error_and_auto_refresh_recovery(monkeypatch):
    import pytest

    assert review.classify_page_error({"title": "403 Forbidden", "head": "nginx", "len": 20, "hasForm": False, "hasRating": False}) == ("HTTP 403", True)
    assert review.classify_page_error({"title": "502 Bad Gateway", "head": "", "len": 15, "hasForm": False, "hasRating": False}) == ("HTTP 502", True)
    assert review.classify_page_error({"title": "Just a moment...", "head": "Checking your browser", "len": 40, "hasForm": False, "hasRating": False}) == ("Cloudflare 拦截页", True)
    assert review.classify_page_error({"title": "Error", "head": "invalid captcha response", "len": 30, "hasForm": False, "hasRating": False}) == ("invalid captcha", False)
    assert review.classify_page_error({"title": "Mortal", "head": "Rating 95.0", "len": 80, "hasForm": False, "hasRating": True}) is None
    assert review.classify_page_error({"title": "Review", "head": "403", "len": 50, "hasForm": True, "hasRating": False}) is None

    # 模拟提交后首次 403，自动刷新后恢复到 /report/
    class _FakeDriver:
        def __init__(self):
            self.refreshes = 0
            self.current_url = "https://mjai.ekyu.moe/review"

        def execute_script(self, script):
            if self.refreshes == 0:
                return {"url": self.current_url, "title": "403 Forbidden", "head": "403", "len": 20, "hasForm": False, "hasRating": False}
            return {"url": self.current_url, "title": "Report", "head": "Rating 95.1", "len": 100, "hasForm": False, "hasRating": True}

        def refresh(self):
            self.refreshes += 1
            self.current_url = "https://mjai.ekyu.moe/killerducky/?data=/report/abc.json"

    monkeypatch.setattr(review.time, "sleep", lambda _: None)
    r = review.MortalReviewer(submit_timeout=10)
    r.driver = _FakeDriver()
    r._wait_for_report(max_refreshes=2)
    assert r.driver.refreshes == 1

    # 模拟 invalid captcha 秒级快速失败（不刷新）
    class _BadCaptchaDriver:
        refreshes = 0
        current_url = "https://mjai.ekyu.moe/review"

        def execute_script(self, script):
            return {"url": self.current_url, "title": "Error", "head": "invalid captcha response", "len": 30, "hasForm": False, "hasRating": False}

        def refresh(self):
            self.refreshes += 1

    r2 = review.MortalReviewer(submit_timeout=10)
    r2.driver = _BadCaptchaDriver()
    with pytest.raises(review.ReviewError, match="invalid captcha"):
        r2._wait_for_report(max_refreshes=2)
    assert r2.driver.refreshes == 0


def test_yescaptcha_post_retries_on_transient_ssl(monkeypatch):
    import requests

    calls = {"n": 0}

    class _OkResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"errorId": 0, "balance": 1234}

    class _FlakySession:
        def post(self, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise requests.exceptions.SSLError("SSLEOFError")
            return _OkResp()

        def close(self):
            pass

    monkeypatch.setattr(captcha.time, "sleep", lambda _: None)
    monkeypatch.setattr(captcha.requests, "Session", _FlakySession)
    yc = captcha.YesCaptcha("dummy-key")
    assert yc.balance() == 1234.0
    assert calls["n"] == 2
