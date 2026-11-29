# 跨资产广度 · 结构 · 风险偏好日报看板

基于「付鹏视角」美股收盘复盘框架的日更可视化看板：每日自动抓取公开行情，在 GitHub Pages 上更新一张静态仪表盘。

## 看板指标

| 分组 | 标的 | 代码 | 口径 |
|---|---|---|---|
| 广度 | SPY | SPY | 标普500 市值加权 ETF（巨头指数） |
| 广度 | RSP | RSP | 标普500 等权重 ETF（市场真实广度） |
| 结构 | SOXX | SOXX | 半导体 / AI 硬件周期 |
| 结构 | IGV | IGV | 科技软件 / 企业 IT 预算 |
| 消费 | XLY | XLY | 可选消费（风险偏好） |
| 消费 | XLP | XLP | 必需消费（防御 / 衰退定价） |
| 跨资产 | DXY | DX-Y.NYB | 美元指数 |
| 跨资产 | 黄金 | GC=F | 黄金期货 |
| 跨资产 | 白银 | SI=F | 白银期货 |
| 跨资产 | 铜 | HG=F | 铜期货（铜博士） |
| 跨资产 | 原油 | CL=F | WTI 原油 |
| 跨资产 | BTC | BTC-USD | 比特币 |

## 信号规则（机械归纳，不构成投资建议）

- **广度**：RSP 跑赢 SPY = 行情扩散、中小盘跟进；RSP 跑输 = 巨头拉指数、广度偏弱。
- **结构**：SOXX 与 IGV 同涨 = AI 产业链软硬同步进攻；分化时标注谁占优。
- **风险偏好**：XLY 跑赢 XLP = 风险偏好上升；XLP 跑赢 = 资金转向防御。
- **矛盾校验**：美元与金银铜同涨、油价背离、BTC 走弱时，并列提示"风险偏好与避险信号并存"。

## 目录结构

```
macro-dashboard/
├── index.html                  # 看板页面（读取 assets/data.json 渲染）
├── assets/
│   └── data.json               # 每日由脚本生成（快照 + 近 30 日序列 + 信号）
├── scripts/
│   └── fetch_data.py           # 行情抓取与信号生成（仅 Python 标准库）
├── .github/workflows/daily.yml # 定时抓取 + 提交数据 + Pages 部署
└── README.md
```

## 本地预览

```bash
# 1. 生成示例数据（不访问网络，用于看版式）
python scripts/fetch_data.py --out assets/data.json --sample

# 2. 起本地静态服务器（file:// 双击打开无法 fetch JSON）
python -m http.server 8000
# 浏览器访问 http://localhost:8000
```

## 部署到 GitHub Pages

1. 新建仓库并推送本目录全部文件（默认分支 `main`）。
2. 仓库 **Settings → Pages → Source** 选择 **GitHub Actions**。
3. 工作流每日 23:30 UTC（北京时间约 07:30）自动抓取行情、提交 `data.json` 并重新部署；也可在 Actions 页面对 `daily-market-dashboard` 手动触发。

## 数据源与限制

- 行情抓取直接请求 **Yahoo Finance v8 chart 公开 HTTP 接口**（未使用 yfinance Python 库；二者底层同源）；兜底 Stooq 历史 CSV；单标的失败不影响其余标的，缺失项在页面标注。
- **涨跌幅口径**：一律以序列内上一可得收盘价为前收计算（不采用接口返回的 `previousClose`，该字段与复权/合约序列基准可能不一致）。若序列存在交易日缺口，日涨跌会跨缺口合并，属数据源缺数所致。
- 期货（金/银/铜/油）取接口收盘/结算价口径，与交易所官方收盘价可能有小幅差异；数据为公开行情延时快照，以交易所官方数据为准。
- 免费公开接口可能限流或调整字段；如某标的持续缺失，可在 `scripts/fetch_data.py` 的 `INSTRUMENTS` 台账中替换代码或补充数据源。
- 页面涨跌配色遵循美股惯例：**绿涨红跌**。
