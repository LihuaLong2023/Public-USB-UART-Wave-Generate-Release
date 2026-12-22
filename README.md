# my-project-andy

stock-china-recap-studio

## A股每日快照

生成 A 股每日市场快照（市场概览、涨跌幅分布、主要指数、涨停梯队、跌停股、行业板块、个股榜单、模型验证），输出 Markdown、JSON 与 PNG 情绪看板到 `reports/` 目录。

PNG 情绪看板布局：顶部半圆情绪仪表（外圈为整体市场情绪色，内部分上证/创业板/科创板三个扇形，含涨跌幅与成交额）→ 最强板块 / 最热板块横杠（涨跌幅、换手率）→ 适合仓位 → 整体市场预测（未来一周/1个月/1季度/1年四段）→ 颜色说明（绿色悲观到红色乐观）→ 免责声明。

同时生成同款美股每日快照：`reports/snapshot_us_YYYY-MM-DD.md/.json/.png`，使用标普500 / 纳指100 / 道琼斯三大指数；指数成交额按成分股成交额汇总（S&P 500 与道琼斯取 SPDR 持仓、纳指100取 slickcharts 成分表，失败时回退到 SPY/QQQ/DIA 成交额代理），行业板块用 11 只 SPDR 行业 ETF 代理（含涨跌幅、成交额、换手率），模型按指数动量与板块广度计算；美股配色采用绿涨红跌（乐观绿色、悲观红色），报告与图片使用中英文双语。

### 安装依赖

```powershell
pip install -r requirements.txt
```

### 运行

```powershell
python stock_snapshot.py
python stock_snapshot.py --out-dir reports
python stock_snapshot.py --a-strategy 逆势 --us-strategy 顺势
```

运行时默认弹出窗口，分别选择 A股、美股的“顺势”或“逆势”策略：顺势使用模型原始结果；逆势仅将适合仓位和未来一周得分取反（100 - 原值），其余结果不变。也可用 `--a-strategy` / `--us-strategy` 命令行参数跳过弹窗。

输出文件：`reports/snapshot_YYYY-MM-DD.md`、`reports/snapshot_YYYY-MM-DD.json` 和 `reports/snapshot_YYYY-MM-DD.png`。

数据来源：新浪财经（全市场个股、行业板块）、腾讯行情（主要指数）、东方财富（涨停/跌停/炸板池）。盘中运行得到实时快照，收盘后运行即为当日收盘快照。
