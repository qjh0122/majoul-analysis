# 雀魂对局分析台

抓自己的雀魂牌谱，跑 [Mortal](https://github.com/Equim-chan/mortal) 评分，生成一份可以离线打开的分析报表。

![总览](docs/images/report-overview.png)

纯本地运行：没有服务端、没有账号系统。产物是一个约 2 MB 的 HTML 文件，双击就能开，也可以直接发给别人。

## 功能

六个视图，顶部的时间与房间筛选联动生效（段位分走势、当前刻度与自查报告固定使用全量对局）：

- **总览**：对局数、平均顺位、一位/四位率、Rating 中位数、牌风与四维短板摘要条；牌效率卡（基础 / 立直 / 和铳含亲家 vs 子家对照 / 副露后四页签）、段位基准对照（支持切换更高目标段位对比）、顺位分布与各顺位均点、近 20 局滚动均位、近期顺位 × Rating 色块条与最近对局
- **趋势**：Rating 与一致率走势，附和了率/放铳率滚动趋势、月度对局量、一致率分布与分房间对比
- **段位**：逐段 pt 走势、掉段标记、当前小段升段进度、安定段位
- **对局**：全部对局表（含段位 / pt），可排序、搜索，直达牌谱 / 评分报告 / 逐手复盘（手机端自动精简列）
- **复盘**：全局恶手榜（按 Q 值损失排序 Top 30）、按对局查看与**盲测练习**三页签，支持按何切 / 副露 / 立直 / 防守筛选；纯 CSS 渲染门清手牌与右侧副露/暗杠牌姿，展示宝牌指示牌、余牌/振听、他家立直状态以及 Top 3 候选概率分布与 ΔQ
- **诊断**：四维决策画像（一致率、恶手率、副露/立直方向倾向与 50 局滑动走势，点击直达恶手榜对应分类）、过程 × 结果四象限、Rating 分布、偏离率随巡目、过程与结果背离（一键跳复盘）、坐席顺位对照、自查报告

| 段位 | 手机 |
|---|---|
| ![段位](docs/images/report-rank.png) | ![手机](docs/images/report-mobile.png) |

说明文字收在标题旁的 `?` 和侧栏「指标口径说明」抽屉里，卡片底部只留一行数字，避免说明把页面撑开。

另有**三麻**：段位与四麻互相独立。数据来自牌谱屋聚合接口与姊妹站点的对局列表，导航包含**总览**与**段位**两页——对局数、平均顺位、顺位分布、牌效率四页签、段位基准对照（支持目标段位切换）、安定段位、当前段位刻度，以及按逐局清单画出的段位分阶梯。Mortal 只收四麻半庄，因此三麻没有 Rating 与逐手复盘。桌面侧栏与手机工具栏均支持「四麻 / 三麻」与「浅色 / 深色模式」切换。

项目同时内置本地 stdio **MCP 服务**（`python -m majoul mcp`），提供总览、查局、单局复盘、全局恶手榜、诊断与同步编排等 9 个工具，可供 AI 助手直接对话式复盘。

## 快速开始（不需要真实数据）

先看报表长什么样：

```bash
python -m venv .venv
.venv/Scripts/pip install -e .        # Linux / macOS: .venv/bin/pip install -e .

python -m majoul sample                                       # 240 局合成数据
python -m majoul dataset --data-dir data/sample                # → build/dataset-sample.json
python -m majoul report --dataset build/dataset-sample.json    # → report.html
```

打开 `report.html` 即可。合成数据由固定随机种子生成，形状与真实数据一致，只是 `uuid` 以 `sample-` 开头、没有报告链接。

## 跑自己的数据

```bash
cp .env.example .env      # 填 SAPK_PLAYER_ID 与 YESCAPTCHA_KEY
python -m majoul sync     # 抓取 → 评分 → 回填 → 出报表 → 对账
```

`sync` 串起 `crawl → batch → 单遍回填（reports + decisions）→ dataset → report → audit`；中断后重跑同一条命令就能续上。加 `--auto-modes` 自动探测有新增对局的房间（跳过空房间），加 `--with-3p` 顺带增量同步三麻并重建索引；只想补评分加 `--no-crawl`。换人跑不用改 `.env`：`python -m majoul sync --player-id <ID> --auto-modes --with-3p`。各步细节与排错见 [docs/runbook.md](docs/runbook.md)。

三麻另跑两条，先抓逐局清单再生成数据集：

```bash
python -m majoul crawl --player-id <ID> --modes 22,24   # 三麻金南 / 玉南逐局清单
python -m majoul three --player-id <ID>                 # → web/data/dataset-3p-<ID>.json
python -m majoul datasets                               # 重建索引，页面上出现「四麻 / 三麻」切换
```

## 多份数据集

主数据集由 `web/data/default.json` 指定（`{"4p": "dataset-xxx.json", "3p": "..."}`，该文件不入库）；其余放成 `web/data/dataset-<名字>.json`，再跑 `python -m majoul datasets` 重建索引，页面上会出现切换器。没配置时退回 `dataset.json`。

## 限制

- 四麻与三麻的**南场与东场**（东风战有单独的房间加算，段位曲线两场合着算）；牌谱屋本身不收银/铜之间的对局，低段位抓不到数据
- 三麻没有 Mortal 评分：mjai 只收四麻半庄，所以没有 Rating、牌效率评分与逐手复盘
- **仓库不含任何对局数据**：`data/`、`web/data/*.json` 都在 `.gitignore` 里，clone 下来是空的
- 抓取与跑评分都要用自己的凭据；评分约 ¥0.03/局（500 局约 ¥15）
- 并发默认 2 路、上限 4 路。mjai 是公益服务，多开只对自己快一点，代价是别人排队

## 许可

MIT，见 [LICENSE](LICENSE)。
