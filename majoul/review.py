"""向 mjai.ekyu.moe 提交牌谱，取回 Mortal 评分。

流程：填牌谱链接 → 选 Mortal 引擎 → 解验证码 → 回填令牌并触发站点回调
→ 等提交按钮可用 → 点提交 → 从结果页的 ``?data=`` 取 JSON。

两处细节容易踩：

* 仅回填令牌不够。按钮的启用绑在站点的 ``setReviewSubmitEnabled()`` 回调上
  （由 widget 的 ``data-callback`` 指定），不调用它，按钮永远是灰的。
* 按钮元素不能提前取一次反复查 ``is_enabled()``：页面状态一变引用就失效，
  会一直返回 False。这里每次重新读 DOM。

验证码种类按页面探测：站点在 2026-12 把 hCaptcha 换成了 Cloudflare Turnstile，
两种 widget 与令牌字段都要认（``.h-captcha`` / ``.cf-turnstile``）。
"""

from __future__ import annotations

import argparse
import csv
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from selenium import webdriver
from selenium.common.exceptions import (
    InvalidSessionIdException,
    NoSuchWindowException,
    UnexpectedAlertPresentException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from .browser import close_quietly, make_driver
from .captcha import YesCaptcha

BASE_URL = "https://mjai.ekyu.moe/zh-cn.html"
ORIGIN = "https://mjai.ekyu.moe"

# 结果 CSV 的列顺序，与 dataset 层约定一致
FIELDS = [
    "uuid", "start_time", "score", "rank", "room",
    "rating", "match_rate", "matches", "total", "paipu_url", "report_url",
]


class ReviewError(RuntimeError):
    """提交或取结果失败。"""


@dataclass
class ReviewResult:
    rating: float | None = None
    match_rate: float | None = None
    matches: int | None = None
    total: int | None = None
    report_url: str = ""

    def as_row(self) -> dict:
        return {
            "rating": self.rating,
            "match_rate": self.match_rate,
            "matches": self.matches,
            "total": self.total,
            "report_url": self.report_url,
        }


_TOKEN_FIELDS = (
    "textarea[name='h-captcha-response']",
    "input[name='h-captcha-response']",
    "textarea[name='cf-turnstile-response']",
    "input[name='cf-turnstile-response']",
)

_FORM_STATE_JS = """
const form = document.querySelector("form[name='reviewForm']");
if (!form) return {found: false, enabled: false, token: 0};
const btn = form.querySelector("button[name='submitBtn']");
const field = form.querySelector(
  "textarea[name='h-captcha-response'], input[name='h-captcha-response'],"
  + " textarea[name='cf-turnstile-response'], input[name='cf-turnstile-response']"
);
return {
  found: true,
  enabled: Boolean(btn) && !btn.disabled,
  token: field ? (field.value || "").length : 0
};
"""

_INJECT_JS = """
const token = arguments[0], callback = arguments[1], sels = arguments[2];
for (const sel of sels) {
  const el = document.querySelector(sel);
  if (!el) continue;
  el.value = token;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
}
if (typeof window[callback] === 'function') { window[callback](); }
"""

_PAGE_DIAG_JS = """
const title = (document.title || "").trim();
const bodyText = (document.body && document.body.innerText ? document.body.innerText : "").trim();
const hasForm = Boolean(document.querySelector("form[name='reviewForm'], [name='log-url']"));
const hasRating = /Rating|Matches\\/total/i.test(bodyText);
return {
  url: location.href || "",
  title: title.slice(0, 160),
  head: bodyText.slice(0, 500),
  len: bodyText.length,
  hasForm,
  hasRating
};
"""


def classify_page_error(diag: dict | None) -> tuple[str, bool] | None:
    """识别浏览器是否停在 403/429/5xx/Cloudflare/验证码报错等阻塞页。

    返回 ``(错误标签, 是否值得自动刷新重试)``；正常页面返回 ``None``。
    """
    if not diag or diag.get("hasRating"):
        return None
    url = (diag.get("url") or "").lower()
    title = (diag.get("title") or "").strip()
    head = (diag.get("head") or "").strip()
    text = f"{title}\n{head}".lower()
    body_len = int(diag.get("len") or 0)

    if "invalid captcha" in text or "captcha verification failed" in text:
        return ("invalid captcha", False)

    if diag.get("hasForm"):
        return None

    if url.startswith("chrome-error://") or any(
        code in text
        for code in (
            "err_connection",
            "err_timed_out",
            "err_ssl",
            "err_empty_response",
            "err_http2",
            "err_network_changed",
        )
    ):
        return ("浏览器网络错误", True)

    if body_len < 2500:
        if re.search(r"\b403\b|forbidden", text):
            return ("HTTP 403", True)
        if re.search(r"\b429\b|too many requests", text):
            return ("HTTP 429", True)
        if re.search(r"\b502\b|bad gateway", text):
            return ("HTTP 502", True)
        if re.search(r"\b503\b|service unavailable", text):
            return ("HTTP 503", True)
        if re.search(r"\b504\b|gateway timeout", text):
            return ("HTTP 504", True)
        if re.search(r"\b500\b|internal server error", text):
            return ("HTTP 500", True)
        if any(
            k in text
            for k in ("just a moment", "attention required", "checking your browser", "verify you are human")
        ):
            return ("Cloudflare 拦截页", True)

    return None


def validate_paipu_url(url: str) -> str:
    """只做最基本的形状校验：必须是 http(s) 且带 paipu 查询参数。

    不限定域名，因为国服（mahjongsoul.game.yo-star.com）与国际服
    （game.maj-soul.com）mjai 都接受。
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ReviewError(f"牌谱链接不是 http(s)：{url!r}")
    if "paipu" not in parse_qs(parsed.query):
        raise ReviewError(f"牌谱链接缺少 paipu 参数：{url!r}")
    return url.strip()


class MortalReviewer:
    """一个实例对应一个浏览器进程；批量跑时每个 worker 一个。"""

    def __init__(
        self,
        *,
        profile: str = "review",
        headless: bool = False,
        solver: YesCaptcha | None = None,
        manual: bool = False,
        submit_timeout: int = 90,
        manual_timeout: int = 900,
    ):
        self.profile = profile
        self.headless = headless
        self.solver = solver
        self.manual = manual
        self.submit_timeout = submit_timeout
        self.manual_timeout = manual_timeout
        self.driver: webdriver.Edge | None = None
        self._http = requests.Session()
        self._sitekey = ""
        self._kind = "hcaptcha"
        self._action = ""

    # ── 生命周期 ────────────────────────────────────────────

    def _page_diag(self) -> dict:
        try:
            return self.driver.execute_script(_PAGE_DIAG_JS) or {}
        except UnexpectedAlertPresentException:
            try:
                self.driver.switch_to.alert.accept()
            except Exception:  # noqa: BLE001
                pass
            return {}
        except Exception:  # noqa: BLE001
            return {}

    def _load_form_page(self, *, retries: int = 2) -> None:
        last_err = ""
        for attempt in range(retries + 1):
            self.driver.get(BASE_URL)
            deadline = time.time() + 25
            while time.time() < deadline:
                if self.driver.find_elements(By.NAME, "log-url"):
                    return
                err = classify_page_error(self._page_diag())
                if err:
                    label, _ = err
                    last_err = label
                    if attempt < retries:
                        print(
                            f"  ⚠ 表单页返回 {label}，等待 2.5s 自动刷新 ({attempt + 1}/{retries})",
                            flush=True,
                        )
                        time.sleep(2.5)
                        break
                    raise ReviewError(f"打开表单页持续返回 {label}")
                time.sleep(0.5)
            else:
                last_err = "表单加载超时"
                if attempt < retries:
                    print(f"  ⚠ 表单页加载超时，自动刷新 ({attempt + 1}/{retries})", flush=True)
                    time.sleep(2.0)
        raise ReviewError(f"打开表单页失败：{last_err}")

    def open(self) -> None:
        if self.driver is None:
            self.driver = make_driver(self.profile, headless=self.headless, eager=False)
        self._load_form_page()

    def close(self) -> None:
        close_quietly(self.driver)
        self.driver = None

    def __enter__(self) -> "MortalReviewer":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ── 表单 ────────────────────────────────────────────────

    def _form_state(self) -> dict:
        return self.driver.execute_script(_FORM_STATE_JS)

    def _fill_form(self, paipu_url: str) -> str:
        """填链接、选引擎，返回验证回调名。"""
        box = self.driver.find_element(By.NAME, "log-url")
        box.clear()
        box.send_keys(paipu_url)
        Select(self.driver.find_element(By.NAME, "engine")).select_by_value("mortal")

        # 勾上“显示 Rating”，否则结果页不渲染评分表；老版本页面没有这个开关
        try:
            toggle = self.driver.find_element(By.NAME, "show-rating")
            if not toggle.is_selected():
                toggle.click()
        except Exception:  # noqa: BLE001
            pass

        widget = self.driver.find_elements(
            By.CSS_SELECTOR, ".h-captcha[data-callback='setReviewSubmitEnabled']"
        ) or self.driver.find_elements(By.CSS_SELECTOR, ".cf-turnstile")
        if not widget:
            raise ReviewError("页面上找不到验证码组件（hCaptcha / Turnstile），站点结构可能已变化")

        el = widget[0]
        self._kind = "turnstile" if "cf-turnstile" in (el.get_attribute("class") or "") else "hcaptcha"
        self._sitekey = el.get_attribute("data-sitekey")
        self._action = el.get_attribute("data-action") or ""
        return el.get_attribute("data-callback") or "setReviewSubmitEnabled"

    def _inject_token(self, token: str, callback: str) -> None:
        self.driver.execute_script(_INJECT_JS, token, callback, list(_TOKEN_FIELDS))

    def _wait_manual(self) -> None:
        """人工过验证：只等按钮变可点，不做任何绕过。"""
        self.driver.execute_script(
            "const f = document.querySelector(\"form[name='reviewForm']\");"
            "if (f) f.scrollIntoView({block: 'start'});"
        )
        print("  ⏳ 请在浏览器窗口完成人机验证（复选框/选图），完成后自动继续", flush=True)
        deadline = time.time() + self.manual_timeout
        last_note = 0.0
        while time.time() < deadline:
            state = self._form_state()
            if state["enabled"]:
                print("  ✓ 提交按钮已启用", flush=True)
                return
            if state["token"] > 0:
                print(f"  ✓ 检测到令牌（{state['token']} 字符），触发启用回调", flush=True)
                self.driver.execute_script(
                    "if (typeof window.setReviewSubmitEnabled === 'function')"
                    " { window.setReviewSubmitEnabled(); }"
                )
                time.sleep(1.5)
                return
            if time.time() - last_note > 20:
                last_note = time.time()
                print(f"  … 等待验证中（{int(deadline - time.time())} 秒后超时）", flush=True)
            time.sleep(2)
        raise ReviewError("等待人工验证超时")

    def _wait_enabled(self, timeout: int = 15) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._form_state()["enabled"]:
                return
            time.sleep(0.5)

        # 令牌已注入但站点回调没生效时，直接解除 disabled 兜底
        print("  ⚠ 按钮仍未启用，强制解除 disabled", flush=True)
        self.driver.execute_script(
            "const b = document.querySelector(\"button[name='submitBtn']\");"
            "if (b) b.removeAttribute('disabled');"
        )

    # ── 主流程 ──────────────────────────────────────────────

    def submit(self, paipu_url: str, *, dry_run: bool = False) -> ReviewResult:
        """提交一局并返回评分。``dry_run`` 只填表不提交，用于校验选择器。"""
        paipu_url = validate_paipu_url(paipu_url)
        if self.driver is None:
            self.open()
        else:
            self._load_form_page()

        callback = self._fill_form(paipu_url)

        if dry_run:
            state = self._form_state()
            print(
                f"  [dry-run] 表单已填，{self._kind} sitekey={self._sitekey}，"
                f"回调={callback}，按钮可用={state['enabled']}",
                flush=True,
            )
            return ReviewResult()

        if self.manual:
            self._wait_manual()
        else:
            if self.solver is None:
                raise ReviewError("未配置代解服务，且未开启 --manual")
            if self._kind == "turnstile":
                token = self.solver.solve_turnstile(
                    self._sitekey, self.driver.current_url, action=self._action or None
                )
            else:
                token = self.solver.solve_hcaptcha(self._sitekey, self.driver.current_url)
            print(f"  ✓ 验证码已解（{self._kind}，令牌 {len(token)} 字符）", flush=True)
            self._inject_token(token, callback)

        self._wait_enabled()

        print("  提交中…", flush=True)
        self.driver.execute_script(
            "const b = document.querySelector(\"button[name='submitBtn']\"); if (b) b.click();"
        )
        self._wait_for_report()

        time.sleep(1.5)
        return self.extract_result()

    def _wait_for_report(self, *, max_refreshes: int = 2) -> None:
        """等待跳转至 /report/；若中途遇到 403/5xx/Cloudflare 等错误页，自动刷新或快速失败。"""
        deadline = time.time() + self.submit_timeout
        refreshes = 0
        # 提交瞬间表单还在原页，先给 1.5s 让浏览器发起导航
        time.sleep(1.5)
        while time.time() < deadline:
            try:
                cur_url = self.driver.current_url or ""
            except UnexpectedAlertPresentException:
                try:
                    self.driver.switch_to.alert.accept()
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.0)
                continue

            diag = self._page_diag()
            err = classify_page_error(diag)

            if "/report/" in cur_url:
                if err:
                    label, retryable = err
                    if retryable and refreshes < max_refreshes:
                        refreshes += 1
                        print(
                            f"  ⚠ 结果页返回 {label}，等待 2.5s 自动刷新 ({refreshes}/{max_refreshes})",
                            flush=True,
                        )
                        time.sleep(2.5)
                        self.driver.refresh()
                        continue
                    raise ReviewError(f"结果页持续返回 {label}")
                return

            if err:
                label, retryable = err
                if not retryable:
                    raise ReviewError(f"站点拒绝提交（{label}）")
                if refreshes < max_refreshes:
                    refreshes += 1
                    print(
                        f"  ⚠ 提交后页面返回 {label}，等待 2.5s 自动刷新 ({refreshes}/{max_refreshes})",
                        flush=True,
                    )
                    time.sleep(2.5)
                    self.driver.refresh()
                    continue
                raise ReviewError(f"提交后持续返回 {label}，刷新 {max_refreshes} 次未恢复")

            if refreshes > 0 and diag.get("hasForm"):
                raise ReviewError("自动刷新后回到表单页，交由下轮重试")

            time.sleep(1.0)

        raise ReviewError("等待结果页超时，可能是无效牌谱或站点繁忙")

    def extract_result(self) -> ReviewResult:
        """优先读结果 JSON；读不到时退回解析页面文本。"""
        url = self.driver.current_url
        result = ReviewResult(report_url=url)

        data_param = (parse_qs(urlparse(url).query).get("data") or [""])[0]
        if data_param:
            json_url = data_param if data_param.startswith("http") else urljoin(ORIGIN, data_param)
            for attempt in range(3):
                try:
                    resp = self._http.get(json_url, timeout=15)
                    if resp.ok:
                        review = (resp.json() or {}).get("review", {})
                        if review.get("rating") is not None:
                            result.rating = round(float(review["rating"]) * 100, 2)
                        result.matches = review.get("total_matches")
                        result.total = review.get("total_reviewed")
                        if result.matches is not None and result.total:
                            result.match_rate = round(result.matches / result.total * 100, 2)
                        if result.rating is not None:
                            return result
                        break
                    if resp.status_code in (403, 429, 500, 502, 503, 504) and attempt < 2:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    break
                except (requests.RequestException, ValueError):
                    if attempt < 2:
                        try:
                            self._http.close()
                        except Exception:  # noqa: BLE001
                            pass
                        self._http = requests.Session()
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    break

        html = self.driver.page_source
        m = re.search(r"<td>Rating</td><td>([0-9.]+)</td>", html)
        if m:
            result.rating = float(m.group(1))
        m = re.search(r"<td>Matches/total</td><td>(\d+)/(\d+)\s*=\s*([0-9.]+)%</td>", html)
        if m:
            result.matches, result.total, result.match_rate = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return result


def read_done(path) -> set[str]:
    """已完成的 uuid（以是否落到文件为准，失败局不写盘，下一轮自然重排）。"""
    done: set[str] = set()
    p = Path(path)
    if not p.exists():
        return done
    with p.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("uuid") and row.get("rating"):
                done.add(row["uuid"])
    return done


def append_row(path, row: dict) -> None:
    """追加写：中断不丢已完成的对局。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    new_file = not p.exists()
    with p.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerow({k: row.get(k) for k in FIELDS})


def run(
    settings,
    *,
    todo: list[dict],
    out: Path,
    solver: YesCaptcha | None,
    manual: bool,
    profile: str,
    sleep: float,
    dry_run: bool = False,
) -> int:
    """逐局提交。返回失败局数。"""
    reviewer = MortalReviewer(
        profile=profile,
        headless=settings.headless,
        solver=solver,
        manual=manual,
    )
    ok = fail = 0
    started = time.time()

    try:
        reviewer.open()
        if dry_run:
            reviewer.submit(todo[0]["paipu_url"], dry_run=True)
            print("dry-run 完成，未提交、未消耗代解额度", flush=True)
            return 0

        for index, row in enumerate(todo, 1):
            print(
                f"\n[{index}/{len(todo)}] {row['uuid']}  {row.get('room')} {row.get('rank')}位",
                flush=True,
            )
            try:
                result = reviewer.submit(row["paipu_url"])
                if result.rating is None:
                    raise ReviewError("结果页没有 rating")
                append_row(out, {**row, **result.as_row()})
                ok += 1
                elapsed = time.time() - started
                eta = elapsed / index * (len(todo) - index) / 60
                print(
                    f"  ✓ Rating {result.rating}  一致率 {result.match_rate}%  剩余约 {eta:.0f} 分",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001
                fail += 1
                msg = str(exc)
                print(f"  ✗ 失败：{msg[:140]}", flush=True)
                # 浏览器会话崩溃/窗口被关时重置 driver，避免拖垮同 worker 后续所有对局
                if isinstance(exc, (InvalidSessionIdException, NoSuchWindowException)) or (
                    isinstance(exc, WebDriverException)
                    and any(
                        k in msg.lower()
                        for k in ("invalid session", "not reachable", "disconnected", "target window already closed")
                    )
                ):
                    print("  ⚠ 浏览器会话异常，重置浏览器供下一局继续", flush=True)
                    reviewer.close()
            time.sleep(sleep)
    finally:
        reviewer.close()

    print(f"\n完成：成功 {ok} 失败 {fail} → {out}", flush=True)
    return fail


def main(argv: list[str] | None = None) -> int:
    from .config import Settings

    ap = argparse.ArgumentParser(prog="python -m majoul review", description="跑 Mortal 评分")
    ap.add_argument("--limit", type=int, default=0, help="最多跑多少局，0 为全部待跑")
    ap.add_argument("--input", type=Path, default=None, help="牌谱清单 CSV")
    ap.add_argument("--out", type=Path, default=None, help="结果 CSV（追加写入）")
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--profile", default="review", help="浏览器配置目录名")
    ap.add_argument("--sleep", type=float, default=1.0, help="两局之间的间隔秒数")
    ap.add_argument("--manual", action="store_true", help="人工过验证码，不调用代解服务")
    ap.add_argument("--dry-run", action="store_true", help="只填表不提交，用于校验页面选择器")
    ap.add_argument("--check-key", action="store_true", help="只查代解余额")
    args = ap.parse_args(argv)

    settings = Settings.load(data_dir=args.data_dir)
    solver = None

    if args.check_key:
        if not settings.captcha_key:
            print("未配置 YESCAPTCHA_KEY")
            return 2
        try:
            balance = YesCaptcha(settings.captcha_key).balance()
        except Exception as exc:  # noqa: BLE001
            print(f"校验失败：{exc}")
            return 1
        print(f"YesCaptcha 余额 {balance:.0f} 点（约 {balance / 30:.0f} 局）")
        return 0

    if not args.manual and not args.dry_run:
        if not settings.captcha_key:
            print("缺少 YESCAPTCHA_KEY。填 .env，或加 --manual 手动过验证码。")
            return 2
        solver = YesCaptcha(settings.captcha_key)

    source = args.input or settings.paipu_list
    target = args.out or settings.results
    if not source.exists():
        raise SystemExit(f"找不到牌谱清单：{source}")

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if r.get("uuid")]
    rows.sort(key=lambda r: r.get("start_time", ""), reverse=True)

    done = read_done(target)
    todo = [r for r in rows if r["uuid"] not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"总牌谱 {len(rows)}  已完成 {len(done)}  本次待跑 {len(todo)}", flush=True)
    if not todo:
        return 0

    return 1 if run(
        settings,
        todo=todo,
        out=target,
        solver=solver,
        manual=args.manual,
        profile=args.profile,
        sleep=args.sleep,
        dry_run=args.dry_run,
    ) else 0

