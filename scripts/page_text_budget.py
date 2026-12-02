"""量一遍页面上「正文说明」的篇幅：每块 note 的字数、整页合计。

口径说明挪进标题的 ? 之后，页面正文只该剩数字。这个脚本把每个视图的
note 文本打出来，用来在改版前后对比，也用来发现「又冒出一段解释」——
超过 60 字的 note 基本都该搬进 ? 或抽屉。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from majoul.browser import disable_cache, make_driver  # noqa: E402

PORT = 8971
VIEWS = ["overview", "trend", "rank", "games", "review", "diag"]

# 每条 note 的理想上限：够放「样本 · 分位 · 断档」这类数字，放不下一句解释
BUDGET = 60


def main() -> int:
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"],
        cwd=str(ROOT / "web"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)
    driver = make_driver("text-budget", headless=True, eager=False, window=(1440, 1200))
    # 不关缓存会读到上一版 js：改了文案却量出旧字数，等于没量
    disable_cache(driver)
    over = []
    try:
        driver.get(f"http://127.0.0.1:{PORT}/")
        deadline = time.time() + 25
        while time.time() < deadline:
            if driver.execute_script("return document.querySelectorAll('.kpi').length"):
                break
            time.sleep(0.5)

        total = 0
        for view in VIEWS:
            driver.execute_script(f"document.querySelector(`.nav-item[data-view='{view}']`).click()")
            time.sleep(0.9)
            rows = driver.execute_script(
                """const out=[];
                   document.querySelectorAll('.view.is-active .note, .view.is-active .sc-note, .view.is-active .sc-scope, .view.is-active .detail-note')
                     .forEach((el) => {
                       const t=(el.textContent||'').trim();
                       if (t) out.push({len:t.length, text:t});
                     });
                   return out;"""
            )
            print(f"[{view}] {len(rows)} 条")
            for r in rows:
                flag = "  << 超预算" if r["len"] > BUDGET else ""
                print(f"  {r['len']:3d}  {r['text']}{flag}")
                total += r["len"]
                if r["len"] > BUDGET:
                    over.append((view, r["text"]))
        print(f"\n合计 {total} 字，超预算 {len(over)} 条（预算 {BUDGET} 字/条）")
        print(json.dumps({"total": total, "over": len(over)}, ensure_ascii=False))
        return 0 if not over else 1
    finally:
        driver.quit()
        server.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
