"""雀魂对局分析台：抓取牌谱 → 跑 Mortal 评分 → 生成离线报表。

模块划分::

    config      路径、玩家标识、运行参数（.env + 环境变量 + 命令行）
    browser     Edge 驱动（去自动化标记、独立配置目录）
    crawl       牌谱屋前端滚动抓取
    captcha     YesCaptcha 代解 hCaptcha
    review      mjai 提交牌谱并抽取评分
    batch       多进程跑谱编排（分片 + 多轮重试）
    selfcheck   自查统计（变点 + 四维检验 + 方差门控）
    dataset     CSV → dataset.json（含派生统计）
    report      打包为单文件 report.html
    sample      生成合成数据集，便于在没有真实数据时跑通流程

命令行入口见 ``python -m majoul --help``。
"""

__version__ = "1.0.0"
