# 巨蟒橄榄球范特西联盟 · 周报站与数据链路

JFFL（巨蟒橄榄球范特西联盟）周报静态站及 ESPN / NFLverse 数据同步链路。本项目为**独立非官方**的范特西竞技社群项目，与 National Football League (NFL)、ESPN 及 nflverse 项目无任何隶属、授权、赞助或背书关系。

---

## 1. 项目结构

```
JFFL-Fantasy-Web/
├── preview-fusion/              静态站（部署根目录）
│   ├── index.html               页面入口（双皮肤：荣耀版 / 经典版）
│   ├── *.js / *.css             前端逻辑与样式
│   ├── assets/                  Logo、队标、手册 PDF、二维码
│   ├── data/                    已生成的联盟数据（站点直接读取）
│   │   ├── league.json          联盟快照：球队、阵容、积分、赛果、预计分
│   │   ├── pbp-snapshot.json    逐档胜率曲线与关键事件
│   │   ├── pbp-manifest.json    快照哈希门禁
│   │   ├── friend-report.json   红黑榜
│   │   └── bye-weeks.json       轮空周配置
│   ├── build-long.cjs           周报长图增量构建入口
│   ├── longreport.cjs           长图 DOM 渲染模板
│   └── 周报长图.png             成品长图
├── fetch_espn_auto.py           ESPN 六检查点抓取（凭据只从环境变量读取）
├── build_league_from_raw.py     把 ESPN 原始响应转换为 league.json
├── odds_model.py                季后赛概率与预计战绩模型
├── pbp_refresh.py               NFLverse parquet → PBP 快照编排
├── release_check.py             发布前一致性校验
├── _pack_deploy.py              生成腾讯云部署 zip
├── _s5_check/pbp_export.py      NFLverse parquet → 胜率曲线的确定性导出器
├── espn_raw/                    ESPN 原始响应存档（最近一次）
├── requirements.txt             Python 依赖
├── .env.example                 环境变量清单（需设置的密钥）
└── COLLABORATION.md             协作与权限说明（含如何授予协作者权限）
```

---

## 2. 快速开始

### 2.1 仅预览网页（无需密钥）

```bash
cd preview-fusion
python -m http.server 8765 --bind 127.0.0.1
# 浏览器打开 http://127.0.0.1:8765/
```

站点直接读取 `preview-fusion/data/` 中已生成的数据，无需联网或凭据。

### 2.2 同步最新 ESPN 数据（需要凭据）

**凭据**：私有联盟需要两个 Cookie 值，作为**运行环境级环境变量**提供：

- `ESPN_SWID`
- `ESPN_S2`

详见 `.env.example`。脚本不会自动加载 `.env`，也不会打印、写入或缓存这些值。

```bash
# 0. 安装依赖
pip install -r requirements.txt

# 1. 自检凭据（只报状态，不显示值）
python fetch_espn_auto.py --check-credentials

# 2. 在检查点窗口抓取 ESPN 原始响应
python fetch_espn_auto.py --root . --season 2026 --week 13

# 3. 转换为 league.json 并重算模型 / 红黑榜
python build_league_from_raw.py --root . --checkpoint <A|B|C|D|E|F>
python odds_model.py --root .

# 4. 刷新 PBP / 逐档曲线快照（需要网络下载 nflverse parquet）
python pbp_refresh.py --root . --season 2026 --week 13

# 5. 重建周报长图
node preview-fusion/build-long.cjs --root preview-fusion --force

# 6. 生成部署包
python _pack_deploy.py
```

发布前建议运行 `python release_check.py` 做一致性校验。

---

## 3. 数据来源与许可

| 内容 | 来源 | 许可 / 权利 |
| --- | --- | --- |
| 赛程、比分、战绩、排名、球员资料与头像/队徽 | ESPN（ESPN Fantasy、ESPN CDN） | 专有数据源；权利归 ESPN 及相应权利人所有。本站仅作非商业性信息整理与展示。 |
| 逐档比赛与胜率曲线（Play-by-Play / Win Probability） | nflverse-data 开放数据仓库 | 数据依 **CC BY 4.0** 使用：<https://github.com/nflverse/nflverse-data> |
| nflverse 软件包 | nflverse 项目 | 源代码依 **MIT License** 开源：<https://github.com/nflverse/nflverse> |
| 概率模型、胜率估计、图表与站内前端 | 本联盟自行开发 | 见下方「权利与免责」 |

**本项目代码未附带开源许可证**：保留所有权利。协作者可在授权范围内参与开发，但不因协作而自动获得再分发或商用授权。第三方数据仍受其各自许可约束。

---

## 4. 权利与免责

1. 本项目为**独立、非官方**的范特西竞技社群项目，与 NFL、ESPN、nflverse 无任何隶属、授权、赞助或背书关系。球队与球员名称、标识仅用于赛事信息呈现。
2. 本站全部内容仅供范特西竞技研究与个人信息参考，**不构成任何投注建议、投资意见或投注协议**，亦不保证数据的完整性与实时性。
3. 任何依据本站信息作出的决策，其后果由使用者自行承担。
4. ESPN Cookie 属于个人凭据，请仅在你自己的运行环境中配置，切勿提交到版本库或分享给他人。

---

## 5. 协作

如何把协作者加入仓库并授予权限，见 [COLLABORATION.md](COLLABORATION.md)。
