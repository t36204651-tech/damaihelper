<div align="center">

# 🎟️ DamaiHelper

**大麦 App 半自动抢票助手 · 手机 ADB + 网页控制台**

先说清楚：这是一个**开放实验的初期项目**，用来把「手机端自动化的边界能走到哪」跑通并记录下来。
好用的地方欢迎用，坑的地方欢迎提 Issue —— 建议和批评都比 Star 有用。

<br/>

![stage](https://img.shields.io/badge/阶段-初期实验-orange)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![ui](https://img.shields.io/badge/控制台-React%20%2B%20antd-1677ff)
![license](https://img.shields.io/badge/license-AGPL--3.0-green)

<br/>

[小白版（3 分钟上手）](#-小白版3-分钟上手) · [专业版](#-专业版) · [常见问题](#-常见问题) · [参与共建](#-参与共建)

</div>

---

## ⚠️ 先看这里

- **半自动**：脚本只做「到点连点 + 读界面」，抢到了会停在支付页，**付款永远由你手动完成**。
- **不绕验证**：遇到滑块/点选验证码立即停手，等你人工处理，不做任何绕过。
- **不注入不改包**：只通过 ADB 读界面、点坐标，不改大麦 App、不伪造请求。
- **有风险**：任何自动化都可能违反平台规则，可能导致订单取消或账号受限。请自行评估，本仓库不承担后果。
- **仅用于个人学习与自动化技术研究**，请勿用于代抢、倒卖等用途。

---

## 🧑‍💻 小白版（3 分钟上手）

> 不需要懂代码，跟着做就行。

**准备**

1. 电脑装 Python 3.10+（安装时勾选 *Add Python to PATH*）
2. 手机打开「开发者选项 → USB 调试」，用数据线连电脑
3. 手机装好大麦 App，登录，并**提前把票档、观演人选好**

**三步跑起来**

1. 双击 `win一键运行.bat`（Mac 用 `mac_一键运行.sh`），等它装完依赖
2. 浏览器打开 **http://127.0.0.1:8765**
3. 进「设置」：填演出链接、想买的票价（可写多个）、开售时间 → 保存；再回「开始抢票」

**开抢时**

- 常规开售：手机停在该演出的**详情页** → 点「开始抢票」
- 已售罄想捡回流票：手机停在**售罄演出详情页** → 点「盯回流票」，按钮从灰色变可买的那一下它会立刻出手
- 到支付页它就停，**你自己点付款**

**出问题先看这几条**

| 现象 | 怎么办 |
| --- | --- |
| 提示找不到手机 | 换根能传数据的线；手机弹「允许 USB 调试」要点允许；`adb devices` 能看到设备 |
| 扫描不到票档/日期 | 先确认手机停在票档页；「预约想看」页的日期价格是图片，只能按顺序显示第 1~N 档，售后重扫即可读到文字 |
| 停在验证码不动了 | 正常，这是刻意设计：脚本不绕验证，手动滑完再点开始 |
| 一直排队 | 保持前台、别锁屏、网络别断，脚本会继续等 |

---

## 🧠 专业版

### 架构

```
网页控制台（React + antd，vite 构建）
        │  HTTP / JSON（只监听 127.0.0.1:8765）
        ▼
web_server.py（Python 标准库 ThreadingHTTPServer：静态资源 + REST）
        │
        ├── scripts/task_runner.py     任务编排 / 停止 / 一键清除
        ├── scripts/mobile/grab.py     抢票主流程（ADB 读界面 + 连点 + 选票档）
        ├── scripts/mobile/ui.py       界面树解析（uiautomator dump）
        ├── scripts/mobile/vision.py   截图识别主按钮颜色（监控模式用）
        ├── scripts/mobile_options.py  从手机当前页扫描场次/票档/观演人
        ├── scripts/time_sync.py       NTP 校时 + 阶梯重同步
        └── scripts/notify.py          提示音 / 企微 / 钉钉 / Server酱 / Bark
```

### 快速开始（开发态）

```bash
# 后端（Python 3.10+，仅标准库 + 可选 Pillow/numpy）
python web_server.py            # 默认 http://127.0.0.1:8765

# 前端（Node 20+）
cd web-ui && npm install && npm run dev     # 开发
cd web-ui && npm run build                  # 构建到 dist/，后端直接托管

# 单独调试抢票流程
python -m scripts.mobile.grab --dry         # 只识别不点击
python -m scripts.mobile.grab --now         # 立即开始
python -m scripts.mobile.grab --at 20:00:00 # 指定开售时刻
```

### 关键配置（`config/config.json`，可从 `config/demo_config.json` 复制）

| 字段 | 说明 |
| --- | --- |
| `mobile.adb` | adb 路径，留 `adb` 表示用 PATH；仓库不带二进制，首次运行会自动下载到 `tools/platform-tools/` |
| `mobile.serial` | 目标设备序列号，留空则取第一台 |
| `mobile.sale_time` | 开售时间 `YYYY-MM-DD HH:MM:SS`，为空表示立即可抢 |
| `mobile.session_priority` | 场次优先级：`2027-01-09 19:30` 或 `第2场` |
| `mobile.tier_priority` | 票档优先级：`688` 或 `第3档`（按屏幕顺序） |
| `mobile.attendee_priority` | 观演人优先级（按姓名匹配） |
| `mobile.auto_submit` | 是否自动提交订单（到支付页必停，不会付款） |
| `mobile.max_attempts` | 抢票轮询最多尝试多少次（默认 600） |
| `mobile.attempt_interval` | 每轮之间额外等待秒数（默认 0.15；单轮耗时主要花在抓界面上） |
| `mobile.submit_max_tries` | 订单页最多点几次「立即提交」，超了就停手（默认 2；连点太多易触发滑块） |
| `mobile.submit_verify_seconds` | 提交后等多久确认是否真的进了支付页（默认 1.2） |
| `mobile.monitor_interval` | 盯回流票时看按钮的间隔秒数（默认 0.4） |
| `mobile.preheat_seconds` | 开售前多少秒预热、记住购买按钮坐标（默认 30） |
| `mobile.lead_ms` | 提前量（毫秒），默认 250 |
| `mobile.preheat_seconds` | 开售前预热秒数，用来记住主按钮坐标 |
| `mobile.vision.enabled` | 是否启用截图识别（缺 Pillow/numpy 会自动降级为界面树识别） |

> 仓库里 `config/config.json` 已被 `.gitignore` 排除，避免把本机路径、手机序列号、通知密钥推到公开仓库。

### 主要 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/ticket/start` | 开始抢票（`dry_run` / `mobile.monitor` 等字段按需覆盖配置，深合并） |
| POST | `/api/ticket/stop` | 安全停止 |
| POST | `/api/ticket/reset` | 一键清除：停下任务并把状态/进度/日志清回空闲 |
| GET | `/api/ticket/logs?offset=0` | 增量日志 + 状态 + `meta`（阶段、剩余秒数、下次刷新） |
| POST | `/api/options/scan` | 从手机当前页扫描场次/票档/观演人（附卡片截图） |
| POST | `/api/options/saletime` | 从详情页倒计时识别开售时间 |
| GET/POST | `/api/config` | 读写配置 |
| POST | `/api/env/check` | 环境体检（Python 依赖、adb、设备、对时） |
| GET | `/api/time/status` · POST `/api/time/sync` | 校时状态 / 立即校时 |

### 设计取舍（踩过的坑）

- **监控模式不走界面树**：真机 `uiautomator dump` 单次要 ~10s，会直接错过出手窗口；所以盯「灰色售罄 → 可买」用的是截图 + 按钮区域比例坐标（`buy_region_ratio`），约 0.6s 一轮。
- **到点就点，不信文案**：预售场次「已预约」和开售后的「立即购买」在同一个坐标，所以到点直接点该位置，不等文案变化。
- **选座与扫描共用一份卡片解析**：`Grabber.sku_cards()` 同时供扫描与抢票使用，`第N档` 在两处指向同一格。
- **NTP 多源 + 缓存**：全部超时则沿用最近一次有效结果（7 天内），避免按本机慢时钟出手。
- **不自动付款**：这是硬约束，代码里没有付款路径。

### 已知限制

- 「预约想看」页的日期/价格是 App 自绘图片，界面树读不到文字，只能按顺序列出并附卡片截图。
- 部分机型需要手动允许 USB 调试授权，脚本不会尝试绕过系统授权。
- 前端构建产物不入库，需自行 `npm run build`。

---

## ❓ 常见问题

- **会不会自动付款？** 不会，也没有这个开关。
- **支持 iOS / 模拟器吗？** 目前只针对 Android 真机 + ADB。
- **会被检测吗？** 只做正常点击，但自动化本身有风险，请自行判断。
- **为什么仓库里没有实测日志和截图？** 那些内容涉及个人设备与订单，已从公开仓库移除。

---

## 🤝 参与共建

这是初期阶段的项目，非常欢迎：

- 提交 Issue 说清「机型 + 系统版本 + 卡在哪里 + 日志片段」
- 提 PR 改识别、改适配、改文档都行
- 觉得哪里对小白不友好，直接说，我改

如果这个项目帮到你，点个 Star 就是最好的鼓励 ⭐

---

## 🙏 致谢

- 早期思路与部分实现移植自 Gitee [henryyyu/damai-ticket-helper](https://gitee.com/henryyyu/damai-ticket-helper)
- 功能设计参考了 [mikumifa/biliTickerBuy](https://github.com/mikumifa/biliTickerBuy) 的工程化做法
- 感谢所有提建议、报问题的人

**联系方式**：作者 疯狂赛车手（Gitee [@henryyyu](https://gitee.com/henryyyu)）· 邮箱 3239967044@qq.com

## 📄 License

[AGPL-3.0](LICENSE)
