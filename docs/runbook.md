# 运行手册

> 全流程：抓取 → 跑评分 → 出报表。命令都在项目根执行。
> 已验证环境：Windows 11 + Edge + Python 3.13，Selenium 4.54。

## 一、准备

```bash
python -m venv .venv
.venv/Scripts/pip install -e .          # Linux / macOS：.venv/bin/pip install -e .
cp .env.example .env
```

`.env` 只有四项有意义：

| 项 | 说明 |
|---|---|
| `SAPK_PLAYER_ID` | 牌谱屋 ID，玩家页 URL 里的数字。**不是**雀魂好友 ID |
| `SAPK_PLAYER_NAME` | 目录名与报表显示名，留空则用 ID |
| `SAPK_MODES` | 抓取模式：四麻南 `16/12/9`（王座/玉/金）、东 `15/11/8`（王座东/玉东/金东） |
| `YESCAPTCHA_KEY` | 代解服务 clientKey，仅跑评分需要 |

牌谱屋不收录银/铜之间，低段位抓不到数据，见「已知限制」。

## 二、三步

### 0. 日常更新：一条命令

```bash
python -m majoul sync --player-id <ID> --auto-modes --with-3p --no-report
```

- `--player-id` 换人不用改 `.env`；数据目录按 ID 取 `data/<ID>`，显示名沿用已有数据集里的名字
- `--auto-modes` 会先免费查牌谱屋聚合接口，只抓远端局数大于本地清单的房间，省掉空房间超时；也可以用 `--modes 12,9` 手动指定
- `--with-3p` 在四麻同步完成后自动增量探测并同步三麻清单与数据集，最后重建索引
- 房间码跟着段位走：金南 `9`、玉南 `12`、王座 `16`；对应的东风战是 `8`、`11`、`15`。
  **东场不能省**：段位分是一条连续的曲线，漏了东场那几局，曲线会在原地多出几个点、甚至
  「超满点还没升段」（2026-12-10 用户就是这样发现的）。东场有单独的加算表（金东一位 40、
  南场 80），`rankpts.MODE_DELTA` 里已经按 `Gold East` 这类键存好
- **不要写死房间码**——升到玉之间后还只抓 `9`，段位趋势图会缺一整段（2026-12-09 踩过）。
  不确定就先查接口返回的 `count`，为 0 的码才省
- 产物自动落到 `web/data/dataset-<ID>.json`
- 页面默认打开哪一份由 `web/data/default.json` 决定：
  `{"4p": "dataset-<ID>.json", "3p": "dataset-3p-<ID>.json"}`。这份文件在 `.gitignore` 里，
  换主号只改它，不动代码——主号的文件名进代码就等于把牌谱屋 ID 提交进公开仓库。
  缺配置时退回 `dataset.json` / `dataset-3p.json`
- 只会抓新局、只评新局，已完成的跳过；回填与 dataset 全量重算（秒级）
- 跑完看末尾的 `audit`：四层覆盖与公式复算是否全对齐

剩下唯一需要手动的是发布（链接一发布就覆盖线上，不自动做）。

### 0.1 三麻：先抓逐局清单，再生成数据集

```bash
python -m majoul crawl --player-id <ID> --modes 22,24   # → paipu_list_3p.csv（浏览器）
python -m majoul three --player-id <ID>                 # → web/data/dataset-3p-<ID>.json
python -m majoul datasets                               # 重建索引
```

跳过 `crawl` 也能跑，只是没有段位分走势：`three` 会退回到只有聚合与安定段位的版本。

三麻的数据来自两处，各有分工：

- **聚合**：`pl3` 接口的 `player_stats` 与 `player_extended_stats`，免验证码。给局数、
  段位分、顺位率、各顺位平均终局点、和了率放铳率等九项。
- **逐局**：姊妹站点 `ikeda.sapk.ch` 的对局列表，走浏览器读已渲染的行。
  `pl3/player_records` 这条接口要 CAP 令牌（429 + `x-cap-token-required`），但页面自己
  会去 `/cap/.../redeem` 兑换令牌再把列表渲染出来——和四麻同一条路。**必须换域名**：
  主站 `amae-koromo.sapk.ch` 会把 21–26 这些模式码重定向到四麻的 12，看到的就不是三麻了。

有了逐局清单，三麻的导航包含「总览」与「段位」（内含段位分走势）两页。仍然没有的是复盘与诊断：
Mortal 只收四麻半庄，三麻没有 Rating 与逐手复盘（总览页的牌效率来自牌谱屋聚合接口）。「总览」与「段位」之外的
四个四麻视图在导航里直接裁掉，不留点进去只有空态的入口。

抓取顺序：先 `crawl --modes 22,24` 落一份 `paipu_list_3p.csv`，再 `three` 生成数据集。
清单缺失时 `three` 仍能出聚合与安定段位，只是没有走势——`capabilities` 里不含 `trend`，
页面显示的是「还没有三麻逐局清单」而不是一张空图。

**末端对齐**：逐局 pt 是按公式反推的，个别局会差几分。生成时把最后一段的末端对齐到
牌谱屋的聚合段位分，残差按段内局数匀摊（每局几分），保证走势图末端和同一页「当前段位
刻度」上的数字一致。终端会打印这次摊了多少。

三麻的段位走势与当前段位刻度固定使用全量逐局并做末端对齐：末端以最近一局所在房间的
牌谱屋聚合分为准，确保走势图末端与刻度一致。

走势图的 tooltip 按**分数**而不是段界判断：每段只有最后一局可能是升段战（过满点）或
掉段战（下一段更低），其余才是「距升段 N」。超满点那一局的 `dan` 仍记旧段位，
只看段界会把升段局写成「距升段 -23」，读起来像数据错了。

三麻支持按房间筛选（全部 / 三金南 / 三玉南 / 三金东等）；总览页只保留房间筛选，段位页
额外放开时间筛选（仅作用于安定段位，走势与刻度固定全量）。「全部」的顺位率与平均顺位在有
逐局清单时由清单计算，牌效率聚合项按局数加权（次数类求和、最大番数取最大值）。

「段位」页不是空壳：`player_stats` 带 `rank_rates` 与 `rank_avg_score`，安定段位
走的是和四麻同一条逐级搜索（`rankpts.search_stable_agg`，`variant="3p"`），
只换一套常量——基准点 35000、顺位差 `[15, 0, −15]`、房间加算只加一位、
罚分 `PENALTY_3` 更重。算出的结果与四麻不可比：三麻段位是独立体系。
走势图与四麻共用 `build_segments`，只把 variant 换成 `3p`。

主账号的三麻默认数据集由 `web/data/default.json` 指定（缺配置时退回 `dataset-3p.json`）。


### 1. 抓牌谱清单

```bash
python -m majoul crawl
```

- 弹出一个真实的 Edge 窗口并自动滚动，500 局约 5–10 分钟
- 产物：`data/<名字>/paipu_list.csv`
- 页面显示的总局数通常比抓到的多几局（虚拟表格的滚动边界损耗），重跑一次可补齐

### 2. 跑 Mortal 评分

```bash
python -m majoul review --limit 1     # 先验一局：链接被接受、结果能取到
python -m majoul batch                # 并发补齐 + 自动重试
```

- 单局约 25 秒（代解 10–15 秒 + 提交与出报告）；2 路并发约 4–5 局/分
- 产物：`mortal_results.csv` + 分片 `mortal_results_w{0..n}.csv`，跑完自动合并
- 按 uuid 追加写，**中断可续跑**；失败局不写盘，下一轮自动重排
- 余额：`python -m majoul review --check-key`（不消耗额度）

### 2.5 回填牌效率（可选，不花钱）

```bash
python -m majoul reports
```

- 产物：`mortal_stats.csv`（和了 / 放铳 / 自摸 / 流局 / 立直 / 副露次数与点数，含 `houjuu_hands`、`reach_declare_houjuu` 与亲/子家拆分 `oya_*`；新增可选列时原地升级表头，不删除过期 404 历史行）
- 走的是结果页里 `?data=` 指向的**静态**报告 JSON，不用过验证、不消耗额度，500 局约 1 分钟
- `sync` 中会与 `decisions` 合并成单遍下载（`_backfill`），每局只取一次报告 JSON 并每 50 局落盘；单独跑 `reports` / `decisions` 时仍支持断点续跑
- 每局都会用重建的终局分数与顺位和牌谱屋记录对一次；顺位必须完全一致，不一致会打印警告
- 中断可续跑：已取过的 uuid 会跳过

### 2.6 逐手摘要（可选，不花钱）

```bash
python -m majoul decisions
```

- 从同一份报告 JSON 的 `review.kyokus[].entries` 提取**全量** `is_equal = false` 的偏离写入 `mortal_decisions.csv`（含真实 EV/Q 值损失 `q_loss`、四维分类 `kind`、场况上下文 `dora / jikaze / kyoku_rank / kyoku_score / opp_riichi` 以及副露牌姿 `fuuros`、余牌 `tiles_left`、振听 `furiten`、Top 3 候选 `candidates`），同时写入巡目统计 `mortal_junme.csv` 与四维决策画像 `mortal_skills.csv`（含恶手数 `blunders` 与副露/立直方向偏差 `over_act / under_act`）。
- 截断到每局 3 条（按 `q_loss` 优先排序）是在 `dataset` 阶段进前端载荷时做的，这样既控制载荷体积，又不影响全量巡目与四维画像统计口径。
- 中断可续跑；报告 JSON 结构变化时加 `--refresh` 安全合并重取即可（仅覆盖未过期的成功对局，保留 404 过期历史行），不消耗额度。

### 2.7 段位基准（可选，不花钱）

```bash
python -m majoul baseline
```

- 抓牌谱屋四麻（`amae-koromo.sapk.ch`）与三麻（`ikeda.sapk.ch`）`/statistics/data-by-rank` 的 Throne / Jade / Gold 南场表，
  写入 `web/data/baseline.json`（约 59 KB，含 `rooms` 与 `rooms3p`）。
- 全是**聚合值**，没有玩家 ID 或牌谱链接，因此不涉及他人隐私，也不用抓别人的对局。
- 报表默认按「主战房间 + 最近段位」对照，也可在卡片右上角切换更高目标段位对比；缺文件时该卡自动隐藏。

### 3. 出报表

```bash
python -m majoul dataset     # CSV → web/data/dataset.json（同时打印自查结论）
python -m majoul datasets    # 生成数据集索引（只有一份也会写，前端靠它判断）
python -m majoul audit       # 四层对账：uuid / 逐字段 / 巡目分母 / pt 复算
python -m majoul report      # → report.html，双击即开
```

`dataset` 的输出路径按数据目录推断，不需要手填：合成数据（目录名含 `sample`）→ `build/dataset-sample.json`，
别人的数据集 → `web/data/dataset-<ID>.json`，主账号 → `web/data/dataset.json`。
**合成数据永远不会写进 `web/data/`**——以前默认写那里，照 README 跑一遍样例就把线上主数据集盖掉了，
样例会带着 `.env` 里的真实 ID。

`audit` 不对齐会返回非 0，`sync` 末尾自动跑；单独跑一次适合在改过报告解析之后。

## 三、故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 抓取时表格 0 行，控制台 `CAP token required` / `redeem 403` | 浏览器暴露自动化标记被风控拦下 | 本项目的 `browser.make_driver` 已注入去标记脚本；若仍失败，删掉 `.cache/browser/<name>` 重试，或用有头模式 |
| 跑评分时提交按钮恒灰 | 验证码令牌为空，或站点回调没触发 | 已处理：探测 `.h-captcha` / `.cf-turnstile` 的 sitekey → 代解 → 写回对应字段 → 调 `setReviewSubmitEnabled()`；再不行会强制解除 `disabled` |
| `找不到验证码组件` | 站点换了验证码厂商，或页面没加载完 | 先看页面里有没有 `.h-captcha` / `.cf-turnstile`；换厂商时改 `review._fill_form` 的探测与 `review._TOKEN_FIELDS` 的字段名 |
| `任务类型不正确` | 代解任务名写错 | 小写 l 的 `HCaptchaTaskProxyless` / `TurnstileTaskProxyless`，不是 `ProxyLess` |
| 提交后无返回，该局记为失败 | mjai 偶发超时 | 已在下一轮自动重试；手动补跑直接重跑 `python -m majoul batch` |
| `找不到牌谱清单` | 没抓过，或 `SAPK_PLAYER_ID` 没填 | 先 `crawl`；或先用 `sample` 走合成数据 |
| 报表白屏 | 直接双击了 `web/index.html` | 它需要 http；双击的应该是根目录的 `report.html` |
| 改完前端，刷新看到的还是旧界面 | Chromium 对本地 `http.server` 的响应按 `Last-Modified` 猜新鲜期，`web/js/*.js` 整份走了磁盘缓存 | 验证脚本已调 `browser.disable_cache()`；手动看时按 Ctrl+F5，或加 `?v=时间戳` |
| 发布后只显示「数据集加载失败：Cannot set properties of null (setting 'onclick')」 | 浏览器留着上一版 `index.html`、脚本已是新版，旧骨架缺 `#statTabs` 一类节点，`initFilters` 抛错中断 | `boot()` 会带 `?v=` 自愈重载一次，仍不行按 Ctrl+F5。写绑定一律走 `main.js` 的 `on()`，`tests/test_frontend_bindings.py` 会拦住直接赋值 |

**成本**：1,000 点 = ¥1。hCaptcha 按价目 30 点/局；站点 2026-12 换成 Turnstile 后实测 13 局用掉 300 点，约 23 点/局（**¥0.023/局**）。500 局约 ¥12–15。

## 四、数据位置与清理

```
data/<ID>/
├─ paipu_list.csv       四麻清单：uuid / 链接 / 时间 / 终局点数 / 顺位 / 房间 / 段位 / 同桌段位
├─ paipu_list_3p.csv    三麻清单：字段同上（来自 ikeda.sapk.ch）
├─ mortal_results.csv   评分：rating / match_rate / 决策数 / 报告链接
├─ mortal_stats.csv     牌效率：局数 / 和了 / 放铳（次与小局）/ 自摸 / 立直 / 副露 / 点数
├─ mortal_decisions.csv 逐手偏离（全量）：巡目 / 手牌 / 副露 / 候选分布 / 余牌与振听 / Q 损 / 决策分类
├─ mortal_junme.csv     巡目统计：每局各巡决策数 / 偏离数
└─ mortal_skills.csv    四维决策画像：每局何切 / 副露 / 立直 / 防守决策数、一致数、Q 损和、恶手数与方向偏差
```

`data/`、`report.html`、`web/data/dataset.json` 都是本地产物，已被 `.gitignore` 排除。

浏览器配置在 `.cache/browser/`，每个数百 MB，随时可删，删后需重新过验证码：

```bash
rm -rf .cache/browser
```

## 五、页面文字纪律

页面上只放**数字**，不放方法论。三层分工，同一句话只出现一次：

| 层 | 位置 | 放什么 | 长度 |
|---|---|---|---|
| 图注 | 卡片底部 `.note` | 随筛选变化的样本、分位、断档数 | ≤ 60 字，一行 |
| 口径 | 卡片标题的 `?` | 这条口径为什么不这么算、会误读什么 | 2–3 句 |
| 全文 | 侧栏「指标口径说明」抽屉 | 完整定义、公式、已知限制 | 不限 |

改完跑一遍字数核查（超 60 字的图注会列出来并以非 0 退出）：

```bash
.venv/Scripts/python scripts/page_text_budget.py
```

## 六、改完必更的文档

任何改动合入前（不只是功能，调图注、改数字、删卡片也算），这几处必须跟着改：

| 改了什么 | 要更的地方 |
|---|---|
| 页面结构（视图 / 卡片 / 页签 / 表头） | `README.md`「功能」的视图清单；`scripts/demo_tabs.py` 补一条断言 |
| 指标口径、分母、公式 | 页面里的 `?`、侧栏抽屉、本手册；`tests/` 锁住（`README.md` 不再写口径） |
| 命令、产物、目录结构 | 本手册对应小节；`README.md` 只留主流程 |
| 改了界面 | 重拍 `docs/images/` 里被引用的那几张 |

**同一文件里不许出现两遍同名定义、同名小节或一字不差的段落。** 这类重复全是「往文件尾追加补丁」留下的——2026-12 一周内踩了三次：`reports.snake_to_camel` 定义两遍、`dataset.build` 里补 `danScore` 的五行连跑两遍、侧栏抽屉与本节各多出一整段。`python -m majoul.dupguard` 逐文件扫，`tests/test_dup_guard.py` 在 pytest 里跑同一条，红了就定位替换，别靠肉眼过 diff。

**`README.md` 只写「是什么、有什么功能、怎么用」，控制在 100 行内。** 口径、限制的推理过程、数字实测结论一律不进 README——放页面 `?`、侧栏抽屉或本手册。

**仓库与文档不出现真实账号信息**：昵称、牌谱屋 ID、真实对局数字（局数、比率、段位）都不写进 README、手册、提交信息。提交信息描述改动，不复述数据。`tests/test_privacy_guard.py` 会在本地动态读取 `.env`、`data/` 与 `web/data/index.json` 中的敏感标识并扫描全部跟踪文件与提交消息，配合本地 `.git/hooks/pre-commit` 与 `commit-msg` 钩子自动拦截。

截图用**合成数据**，不要用真实数据——仓库不放真实对局，截图也不放。一键重拍全部截图并刷新指纹：

```bash
.venv/Scripts/python scripts/update_screenshots.py
```

`tests/test_screenshots_fresh.py` 会在 pytest 与本地 `pre-commit` 钩子里比对 `web/` 源码指纹与 `docs/images/.manifest.json`，改了界面但忘了重拍截图会直接拦下提交。

推送前自查一句：`git diff --stat` 里有没有 `README.md` 与 `docs/`。没有的话，要么这次真的没改到文档，要么就是漏了。顺手过一遍 `git diff`，确认没带出真实昵称、ID 或真实数字。

## 七、已知限制

- **只收录金之间及以上**：牌谱屋不收银/铜之间的对局，低段位抓不到数据。
- **三麻没有 Mortal 评分**：mjai 只收四麻半庄。三麻有总览（牌效率来自牌谱屋聚合接口）、段位与段位分走势（逐局清单来自姊妹站点），但没有 Rating 与逐手复盘。
- **评分不跨模型版本比较**：rating 的量纲由 Q 值偏差缩放得到，没有跨版本校准。
- **判定在服务端**：验证码（现为 Cloudflare Turnstile，2026-12 前是 hCaptcha）由 mjai 服务端校验，绕不过去；免费的全自动路径实测不存在（直连提交 403、纯等待不放行、无自动化标记的独立浏览器也不放行）。要么代解，要么 `--manual` 人工点。

## 八、自查判定的分级

门控：一致率方差必须在变点后显著下降（`p < 0.05` 且方差比 > 1.3），否则一律判「自然进步 / 性质不明」。门控通过后，四个维度的 p 值用 Fisher 合并，**按合并 p 分级**：

| 合并 p | 结论 |
|---|---|
| ≥ 0.05 | △ 存在异常信号（不判疑似） |
| 0.01 – 0.05 | 轻微异常 |
| 0.001 – 0.01 | 高度疑似 |
| < 0.001 | 极高置信 |

**不要改回「1 − 合并 p 当置信度」。** 只有一个维度显著、其余接近 1 时，合并 p 可能明显不显著，而 1 − p 看起来却像「高置信」，分级阈值一套上去就判「高度疑似」。2026-12-07 就是这样：样本只多了几局、一致率几乎没有变化，结论却从「轻微异常」跳到「高度疑似」，实际只有方差一项显著，合并后仍不显著。

描述里的「N/4 维度显著」用 BH 校正后的 q 值计数，回答「哪几个维度单独成立」；它与整体检验不叠加，避免对同一批数据惩罚两次。`tests/test_selfcheck.py` 锁住了这三条：合并 p 直接返回、单信号在四维里校正后不成立、门控通过但 p ≥ 0.05 时不许出现「疑似」。
