# DeepSeek API Console

DeepSeek API 实时监控控制台 — 本地代理拦截原始 API 流量，Chart.js 可视化仪表盘。

## 原理

```
你的客户端 (ST/CherryStudio/curl)
  → localhost:9876 (DS Console 代理)
  → api.deepseek.com (DeepSeek API)
       ↓
  浏览器仪表盘 http://localhost:9876/dashboard
```

代理直接读取 DeepSeek 原始 SSE 流，逐 chunk 累加 `usage` 字段（含 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`）。不经过任何中间件标准化，缓存数据 100% 完整。

## 快速开始

### 方式一：Python 运行

```bash
# 1. 安装依赖（仅 aiohttp，一次性的）
pip install aiohttp

# 2. 启动代理
python server.py
```

### 方式二：exe 运行（Windows）

下载 [Release](https://github.com/rskzayton/ds-console/releases) 中的 `ds-console.exe`，双击运行。首次启动会弹出 Windows 防火墙提示，点击「允许访问」。

> 打包方式：`pip install pyinstaller && pyinstaller --onefile --name ds-console server.py --add-data "dashboard.html;."`

### 方式三：源码安装

```bash
git clone https://github.com/rskzayton/ds-console.git
cd ds-console
pip install -r requirements.txt
python server.py
```

启动后终端显示：

```
╔══════════════════════════════════════════════════╗
║        DeepSeek API Console v1.0                 ║
╠══════════════════════════════════════════════════╣
║  代理: http://127.0.0.1:9876                     ║
║  仪表盘: http://127.0.0.1:9876/dashboard          ║
╚══════════════════════════════════════════════════╝
```

## 配置客户端

将你的 AI 客户端中 DeepSeek 的 **Base URL** 改为：

```
http://127.0.0.1:9876
```

| 客户端 | 配置路径 |
|---|---|
| SillyTavern | 设置 → API → DeepSeek → Base URL |
| Cherry Studio | 设置 → Provider → DeepSeek → API 地址 |
| 其他工具 | 将 `api.deepseek.com` 替换为 `127.0.0.1:9876` |

> API Key **不需要修改**，代理会原样转发。

## 仪表盘

浏览器打开 **http://127.0.0.1:9876/dashboard**

### 实时显示内容

| 区域 | 内容 |
|---|---|
| **统计卡片** | 输入/输出/缓存命中/缓存未命中 tokens、累计费用、已节省金额 |
| **缓存效率仪表** | 半圆规 0-100%，绿色(≥70%) / 黄色(≥30%) / 红色(<30%) |
| **最近请求** | 上次请求的详细输入/输出/命中/费率/费用/模型 |
| **Token 趋势图** | 最近 30 次请求的输入/输出/缓存命中折线 |
| **缓存命中率图** | 每次请求的命中率百分比趋势 |
| **费用累计图** | 累计费用阶梯增长 |
| **模型分布图** | 各模型的费用占比饼图 |
| **请求历史表** | 最近 30 条请求的时间/模型/输入/输出/缓存/费用明细 |

仪表盘通过 SSE 推送实时更新，无需手动刷新。

## 命令行参数

```bash
python server.py --port 8080              # 自定义端口
python server.py --host 0.0.0.0           # 局域网可访问仪表盘
python server.py --upstream https://api.deepseek.com/beta  # 自定义上游地址
```

## 文件结构

```
ds-console/
├── server.py          # 代理服务器（aiohttp）
├── dashboard.html     # Chart.js 可视化仪表盘
├── requirements.txt   # Python 依赖
└── README.md
```

## 打包为 exe

```bash
pip install pyinstaller
pyinstaller --onefile --name ds-console --add-data "dashboard.html;." server.py
# 输出在 dist/ds-console.exe
```

## 常见问题

### 仪表盘没有数据？

- 确认代理正在运行（命令行窗口保持开着）
- 确认客户端 DeepSeek Base URL 已改为 `http://127.0.0.1:9876`
- 发送一条消息触发 API 请求后查看

### 端口被占用？

```bash
python server.py --port 9877
# 客户端也改为 http://127.0.0.1:9877
```

### 缓存命中始终为 0？

- 首次请求必然 MISS，缓存需要前 2-3 条同角色消息建立
- DeepSeek Context Caching 需要连续请求的前缀匹配
- 确认模型支持缓存（V3/R1/V4+）

## 许可证

MIT
