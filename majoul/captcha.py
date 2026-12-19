"""验证码代解（YesCaptcha）。

mjai 的提交表单由验证码保护，服务端会二次校验令牌：不带令牌直接 POST
``/review`` 返回 403 ``invalid captcha response``，伪造令牌同样被拒。
也就是说前端绕不过去，要么人工点，要么让机器解。

站点在 2026-12 把 hCaptcha 换成了 Cloudflare Turnstile，两种都要能解：

* ``HCaptchaTaskProxyless``：返回校验令牌，由调用方写回 ``h-captcha-response``。
* ``TurnstileTaskProxyless``：返回的令牌写回 ``cf-turnstile-response``。

命名注意 ``Proxyless`` 是小写 l，写成 ``ProxyLess`` 会被服务端判为任务类型不正确。
"""

from __future__ import annotations

import time

import requests

API_BASE = "https://api.yescaptcha.com"
TASK_TYPE = "HCaptchaTaskProxyless"
TASK_TURNSTILE = "TurnstileTaskProxyless"


class CaptchaError(RuntimeError):
    """代解服务返回失败或超时。"""


class YesCaptcha:
    """最小客户端：查余额、解 hCaptcha 与 Turnstile。"""

    def __init__(self, client_key: str, *, timeout: int = 180, poll: float = 3.0):
        if not client_key:
            raise CaptchaError("缺少 YESCAPTCHA_KEY")
        self.client_key = client_key
        self.timeout = timeout
        self.poll = poll
        self.session = requests.Session()

    def _post(self, endpoint: str, payload: dict, *, retries: int = 2) -> dict:
        payload = {"clientKey": self.client_key, **payload}
        last_exc: Exception | None = None
        data = None
        for attempt in range(retries + 1):
            try:
                resp = self.session.post(f"{API_BASE}/{endpoint}", json=payload, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                break
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    # 遇到 SSL/连接池断连时重置 session，避免复用已坏的长连接
                    try:
                        self.session.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.session = requests.Session()
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise CaptchaError(f"请求 {endpoint} 失败：{exc}") from exc
            except ValueError as exc:
                raise CaptchaError(f"{endpoint} 返回的不是 JSON") from exc

        if data is None:
            raise CaptchaError(f"请求 {endpoint} 失败：{last_exc}")

        if data.get("errorId"):
            raise CaptchaError(
                f"{endpoint} 失败：{data.get('errorCode')} {data.get('errorDescription')}"
            )
        return data

    def balance(self) -> float:
        """剩余点数。1000 点 = 1 元，一次 Proxyless 解算消耗 30 点。"""
        return float(self._post("getBalance", {}).get("balance") or 0)

    def solve_hcaptcha(self, sitekey: str, url: str) -> str:
        """提交任务并轮询结果，返回可用于回填的令牌字符串。"""
        return self._solve({"type": TASK_TYPE, "websiteURL": url, "websiteKey": sitekey})

    def solve_turnstile(
        self, sitekey: str, url: str, *, action: str | None = None
    ) -> str:
        """Cloudflare Turnstile。``action`` 只在站点显式配置时才需要带。"""
        task = {"type": TASK_TURNSTILE, "websiteURL": url, "websiteKey": sitekey}
        if action:
            task["pageAction"] = action
        return self._solve(task)

    def _solve(self, task: dict) -> str:
        created = self._post("createTask", {"task": task})
        task_id = created.get("taskId")
        if not task_id:
            raise CaptchaError(f"创建任务未返回 taskId：{created}")

        deadline = time.time() + self.timeout
        while time.time() < deadline:
            time.sleep(self.poll)
            result = self._post("getTaskResult", {"taskId": task_id})
            if result.get("status") != "ready":
                continue
            solution = result.get("solution") or {}
            token = (
                solution.get("gRecaptchaResponse")
                or solution.get("token")
                or solution.get("captchaResponse")
            )
            if not token:
                raise CaptchaError(f"结果里没有令牌：{list(solution)}")
            return token

        raise CaptchaError(f"验证码 {self.timeout} 秒内未解出")
