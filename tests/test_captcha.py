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
