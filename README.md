# 指数基金 · 份额追踪看板

一个部署在 GitHub Pages 上的纯静态「指数基金份额追踪看板」。前端不含任何自有后端，
所有行情和份额数据均由 GitHub Actions 定时抓取并生成同源 JSON 文件，前端通过 `fetch`
读取展示。

## 项目结构

```text
/
├── index.html              # 页面结构
├── styles.css               # 暗色主题样式
├── app.js                   # 前端逻辑（数据加载、渲染、图表、交互）
├── data/
│   ├── funds-meta.json      # 基金池基础信息
│   ├── latest.json          # 最新快照（价格/涨跌幅/份额/份额变动）
│   └── history/
│       └── {code}.json      # 单只基金历史序列（价格 + 份额）
├── scripts/
│   ├── fetch_data.py        # 数据抓取脚本（本地可运行，CI 中定时运行）
│   ├── add_fund.py          # 一条命令添加新基金（识别代码 → 抓数 → 写入 data/）
│   └── extra_funds.json     # 可选：不修改代码即可扩充基金池
├── .github/workflows/
│   └── update-data.yml      # GitHub Actions 定时任务
└── README.md
```

## 本地预览

项目是纯静态站点，但由于使用了 `fetch` 加载 JSON，需要通过 HTTP 服务器打开（不能直接
双击 `index.html` 用 `file://` 协议打开，否则浏览器会拦截本地文件请求）。

在项目根目录运行任意一种静态服务器：

```bash
# 方式一：Python 自带
python3 -m http.server 8080

# 方式二：Node.js（需要先全局安装 serve）
npx serve -l 8080
```

然后浏览器打开 `http://localhost:8080` 即可。

## 数据抓取脚本

> 依赖 `ashare-data-lite` 要求 **Python ≥ 3.10**。macOS 自带的 `python3` 是 3.9，
> 直接 `pip install` 会报 `Could not find a version that satisfies the requirement
> ashare-data-lite`（实际原因是 Requires-Python 不匹配）。请用 3.10+ 的 Python，
> 推荐建虚拟环境：

```bash
# 方式一：uv（推荐，会自动下载 3.12）
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python akshare ashare-data-lite pandas
.venv/bin/python scripts/fetch_data.py

# 方式二：系统已有 python3.12
python3.12 -m venv .venv
.venv/bin/pip install akshare ashare-data-lite pandas
.venv/bin/python scripts/fetch_data.py
```

脚本会：

1. 遍历基金池（`scripts/fetch_data.py` 内置 24 只 + `scripts/extra_funds.json` 追加的基金，当前共 26 只宽基 / 行业指数 ETF）。
2. 价格日线：优先使用 `akshare` 的 `fund_etf_hist_em`，失败时降级到 `ashare-data-lite`
   的 `get_etf_history`。
3. 份额数据：
   - 上交所 ETF（代码以 `51` 开头）：使用 `ashare-data-lite` 的 `get_sse_etf_shares`
     获取历史份额序列（该接口 0.1.x 版本按**单个统计日**返回当日全部 ETF 份额，
     脚本按价格序列中的交易日逐日抓取，并按日缓存，多只 ETF 共享同一次请求；首次
     回溯约 250 个交易日需要 1~2 分钟）。
   - 深交所 ETF（代码以 `15`/`16` 开头）：使用 akshare 的 `fund_scale_daily_szse`
     获取官方日频份额（可回溯约一年，按 170 天分段请求并缓存），接口失败时退回现货快照
     `fund_etf_spot_em` 的最新份额。`funds-meta.json` 中会记录 `share_start_date`，
     前端在详情页标注“份额历史自 YYYY-MM-DD 起”。
4. 生成/更新 `data/funds-meta.json`、`data/latest.json`、`data/history/{code}.json`。
5. 任意单只基金或单个数据源抓取失败都不会中断整体流程，也不会清空或破坏该基金已有的
   历史 JSON 文件——失败时直接保留上一次成功抓取的数据。

> 注意：`fundgz.1234567.com.cn` 的 JSONP 估值接口已下线，本项目不使用该接口。

## GitHub Pages 部署步骤

1. 将本项目 push 到 GitHub 仓库的 `main` 分支（根目录即项目根目录，无需 `dist` 等
   构建产物目录，因为本项目不使用构建工具）。
2. 打开仓库 **Settings → Pages**。
3. 在 **Build and deployment** 下，Source 选择 **Deploy from a branch**。
4. Branch 选择 `main`，目录选择 `/ (root)`，保存。
5. 几分钟后即可通过 `https://<你的用户名>.github.io/<仓库名>/` 访问。

### GitHub Actions 权限配置

`.github/workflows/update-data.yml` 需要向仓库写入 `data/` 目录的变更，因此：

1. 打开仓库 **Settings → Actions → General**。
2. 找到 **Workflow permissions**，选择 **Read and write permissions**。
3. 保存。否则 Actions 中的 `git push` 步骤会因权限不足失败。

工作流本身也在 YAML 中声明了 `permissions: contents: write`，两者需要同时满足。

### 定时任务说明

- `schedule` 触发：cron 表达式为 `30 15 * * *`（UTC），对应**北京时间每日 23:30**，
  避开当日收盘后数据尚未落库的时间段。
- 同时支持 `workflow_dispatch` 手动触发，方便在仓库的 Actions 页面手动运行一次。
- 若本次抓取后 `data/` 目录内容与上次相比无变化（`git diff` 为空），则跳过 commit，
  避免产生空提交。

## 数据源说明与限制

| 数据类型 | 数据源 | 说明 |
|---|---|---|
| 价格日线 | akshare `fund_etf_hist_em`（主）/ ashare-data-lite `get_etf_history`（备） | 均为免费、无需 Token |
| 上交所份额历史 | ashare-data-lite `get_sse_etf_shares` | 按交易日查询，可完整回溯 |
| 深交所份额历史 | akshare `fund_scale_daily_szse`（主）/ 现货快照 `fund_etf_spot_em`（备） | 官方日频数据，按 170 天分段回溯（接口单次上限 6 个月） |

**深市 ETF 份额历史**：优先使用深交所官方日频接口 `fund_scale_daily_szse`
（`基金份额`，单位份，换算为亿份），可回溯约一年的历史。该接口单次查询不超过 6 个月，
脚本按 170 天分段请求并按区间缓存，多只深市 ETF 共用同一次请求；已有较多历史时每次只补
最近 30 天（留 10 天重叠，防止数据修订）。若官方接口失败，会退回 akshare 现货快照
（`最新份额`，只有最新一天），此时曲线从首次运行当天开始累积。上交所 ETF 使用
`get_sse_etf_shares` 按交易日抓取，同样可完整回溯。

## 交互说明

- 左侧观察列表支持**拖拽排序**：把基金行拖到同分类的另一行上方/下方即可调整顺序，
  调整结果保存在 `localStorage`，刷新后仍然生效。
- 排序只作用于同一分类（宽基 / 行业）内部，两个分组的位置和顺序固定；拖到另一分类的行上
  不会触发排序。
- 键盘操作：聚焦某一行后按 `Alt + ↑/↓` 可在当前分类内上移/下移一位。
- 「添加基金」弹窗列出基金池中的全部基金，已在观察列表里的会置灰并标注「已添加」。
  若搜索的是基金池外的代码（如 `563350`），会提示需要先加入 `FUND_POOL` 并重跑脚本。

### 增加基金池以外的基金

本项目是纯静态站点，前端只能读取已经抓好的 JSON，**不能临时抓取任意代码**。加新基金推荐用一条命令：

```bash
.venv/bin/python scripts/add_fund.py 563300
# 多个代码一起加
.venv/bin/python scripts/add_fund.py 563300,512100
# 推断不准时可以手动覆盖
.venv/bin/python scripts/add_fund.py 516160 --cat industry --index 中证新能源指数
# 只登记、暂不抓数据
.venv/bin/python scripts/add_fund.py 516160 --no-fetch
```

脚本会自动完成全部步骤：

1. 通过 `ashare-data-lite` 的 ETF 目录识别代码对应的名称；
2. 按名称推断跟踪指数、宽基/行业分类，按代码前缀推断交易所（`51/56/58` → 上交所）；
3. 写入 `scripts/extra_funds.json`（与内置 `FUND_POOL` 合并、按代码去重）；
4. **只抓这一只基金**的价格与份额，增量更新 `data/funds-meta.json`、`data/latest.json`、`data/history/{code}.json`。

上交所 ETF 首次需要回填约 250 个交易日的份额，约 1~2 分钟；深交所只有最新份额快照，几秒完成。

**不想在本地跑？** 在 GitHub 仓库页操作即可：

`Actions` → `Update ETF Data` → `Run workflow` → 在 `codes` 里填 `563300,512100` → 运行。
Action 会调用 `scripts/add_fund.py` 抓数并自动提交，Pages 随后自动更新。

如果确实要手写配置，也可以直接编辑 `scripts/extra_funds.json`：

```json
[
  { "code": "512100", "name": "中证1000ETF南方", "cat": "broad", "index": "中证1000指数", "exchange": "sse" }
]
```

只有 `code` 必填，`cat` 默认 `broad`，`exchange` 按前缀推断；改完运行 `python scripts/fetch_data.py` 即可。

## 隐私与安全

- 前端不包含任何 API Key、Token 或密钥。
- 所有数据抓取仅在 GitHub Actions 的运行环境中执行，前端只读取已生成的静态 JSON 文件。
- 用户的自选基金列表只保存在浏览器的 `localStorage` 中，不会上传到任何服务器。
