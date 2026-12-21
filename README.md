# my-project-andy

stock-china-recap-studio

## A股市场每日快照

生成 A 股每日市场快照（市场概览、涨跌幅分布、主要指数、涨停梯队、跌停股、行业板块、个股榜单），输出 Markdown、JSON 与 PNG 图片到 `reports/` 目录。

### 安装依赖

```powershell
pip install -r requirements.txt
```

### 运行

```powershell
python stock_snapshot.py
python stock_snapshot.py --out-dir reports
```

输出文件：`reports/snapshot_YYYY-MM-DD.md`、`reports/snapshot_YYYY-MM-DD.json` 和 `reports/snapshot_YYYY-MM-DD.png`。

数据来源：新浪财经（全市场个股、行业板块）、腾讯行情（主要指数）、东方财富（涨停/跌停/炸板池）。盘中运行得到实时快照，收盘后运行即为当日收盘快照。
