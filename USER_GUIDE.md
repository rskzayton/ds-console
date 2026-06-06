# DeepSeek Console 使用指南

> 版本 1.0 · 2026-06-06

---

## 目录

1. [这是什么？](#1-这是什么)
2. [工作原理（一句话版）](#2-工作原理一句话版)
3. [系统要求](#3-系统要求)
4. [启动程序](#4-启动程序)
5. [配置你的应用](#5-配置你的应用)
6. [GUI 界面详解](#6-gui-界面详解)
7. [TUI 界面详解](#7-tui-界面详解)
8. [功能操作](#8-功能操作)
9. [文件说明与数据持久化](#9-文件说明与数据持久化)
10. [定价参考](#10-定价参考)
11. [常见问题排查](#11-常见问题排查)
12. [进阶：命令行参数](#12-进阶命令行参数)

---

## 1. 这是什么？

**DeepSeek Console** 是一个桌面程序，用来**实时监控你使用 DeepSeek API 的 token 消耗和费用**。

它会在你的电脑上启动一个本地代理服务器，你平时用的任何 DeepSeek 客户端（如 SillyTavern、Cursor、自己写的脚本）只要把 API 地址指向这个代理，每一笔请求的 token 用量、缓存命中率、花费就会实时显示在界面上——同时带有**折线图**和**饼图**。

---

## 2. 工作原理（一句话版）

```
你的应用  →  http://localhost:8080  →  https://api.deepseek.com
              ↑                              ↑
          Console 代理                   DeepSeek 官方 API
         （截获数据，显示仪表盘）
```

你把应用的 **API 地址** 改成 `http://localhost:8080`，Console 收到请求后转发给 DeepSeek，拿到回复后再原样返回给你的应用。**中间零延时、数据零改动**，只不过 Console 顺便记下了 token/cache/cost 信息，画成图表给你看。

---

## 3. 系统要求

| 项目       | 要求                        |
|------------|----------------------------|
| 操作系统   | Windows 10 / 11（64 位）    |
| 其他依赖   | **不需要**装 Python 或任何库 |
| 磁盘空间   | ~20 MB（单个 EXE 文件）     |
| 网络       | 能访问 `api.deepseek.com`  |

> **注意**：如果你用的是 macOS 或 Linux，请用 Python 源码运行（`python deepseek_gui.py`），EXE 文件目前只支持 Windows。

---

## 4. 启动程序

`code/` 目录下有两个 EXE 文件：

| 文件名 | 界面类型 | 什么时候用 |
|--------|---------|-----------|
| `deepseek-console-gui.exe` | **图形窗口**（推荐） | 日常使用，最直观 |
| `deepseek-console.exe` | 终端命令行（TUI） | 远程服务器、没有桌面的环境 |

### 4.1 GUI 版（推荐）

1. 在 `code/` 文件夹里找到 `deepseek-console-gui.exe`
2. **双击**运行
3. 出现一个暗色窗口，标题栏显示 **"● DeepSeek Console"**
4. 窗口保持打开状态即为正常运行

> 首次运行可能被 Windows Defender 拦截，点「更多信息」→「仍要运行」即可。

### 4.2 命令行版（TUI）

1. 打开 PowerShell 或命令提示符
2. 进入 `code/` 目录：
   ```
   cd D:\Deepseek_TUI\code
   ```
3. 运行：
   ```
   .\deepseek-console.exe
   ```
4. 终端里会显示类似仪表盘界面，按 `Q` 可退出。

### 4.3 纯代理模式（无界面）

如果你只需要代理功能、不需要看图表：
```
.\deepseek-console-gui.exe --no-tui
```
程序将在后台运行，不打开任何窗口，按 `Ctrl+C` 停止。

---

## 5. 配置你的应用

**关键一步**：你需要把正在使用的 DeepSeek 客户端的 API 地址改为代理地址。

### 通用原理

无论你用的是什么应用，找它的 **API 设置** 或 **Base URL** 配置项，把地址从：
```
https://api.deepseek.com
```
改为：
```
http://localhost:8080
```

### 5.1 SillyTavern 配置

1. 打开 SillyTavern
2. 点击顶部菜单 **API Connections**（插头图标）
3. 在 **API** 下拉框里选择 **Text Completion** 或 **Chat Completion**
4. 找到 **Custom Endpoint** 输入框（通常在 **Advanced** 区域）
5. 填写：
   ```
   http://localhost:8080/v1
   ```
6. 向下的 **DeepSeek** 部分，填入你的 **API Key**
7. 点击 **Connect** 按钮

> 如果不用 Custom Endpoint，也可以直接在 SillyTavern 的 DeepSeek 预设中把 Server URL 改成 `http://localhost:8080`。

### 5.2 Cursor / 其他 IDE

1. 打开 Cursor 设置 → **Models**
2. 找到 DeepSeek 配置部分
3. 修改 **Base URL** 为：
   ```
   http://localhost:8080
   ```
4. API Key 保持不变

### 5.3 自己写的 Python 脚本

```python
import openai

client = openai.OpenAI(
    base_url="http://localhost:8080/v1",   # ← 改这里
    api_key="你的 DeepSeek API Key",
)

response = client.chat.completions.create(
    model="deepseek-chat",
    messages=[{"role": "user", "content": "你好"}],
)
print(response)
```

### 5.4 验证配置是否生效

配置完成后，向 DeepSeek 发一条消息。如果 GUI 界面上的 **"Last Request"** 区域出现了数字，就说明配置成功。

---

## 6. GUI 界面详解

打开 `deepseek-console-gui.exe` 后，你会看到如下布局：

```
┌──────────────────────────────────────────────────────────────────┐
│  ● DeepSeek Console                   模型选择 ▾   DeepSeek V4 Flash │  ← 顶栏
├──────────────────────────────────────────────────────────────────┤
│ ┌── Server Status ────┐ ┌── Session Totals ─────────────────────┐ │
│ │ Proxy: ● Running    │ │ Requests: 0    Total Tokens: 0       │ │  ← 状态卡片
│ │ Upstream: api...    │ │ Total Cost: $0.00                     │ │
│ │ Port: 127.0.0.1:8080│ │ Cache Efficiency: N/A                │ │
│ └─────────────────────┘ └──────────────────────────────────────┘ │
│ ┌── Last Request ──────────────────────────────────────────────┐ │
│ │ Prompt: --  Completion: --  Total: --  Cache: --  Cost: --  │ │  ← 最新请求
│ └──────────────────────────────────────────────────────────────┘ │
│ ┌── Token Trend ───────────┐ ┌── Cache Breakdown ──────────────┐ │
│ │     [折线图]              │ │     [饼图]                      │ │  ← 图表区
│ └──────────────────────────┘ └─────────────────────────────────┘ │
│ ┌── Request Log ───────────────────────────────────────────────┐ │
│ │ Time        Tokens           Cache   Cost       Model  Status│ │  ← 请求日志
│ │ 12:34:56    1,234+567       72%     $0.0012    ds...  ok   │ │
│ └──────────────────────────────────────────────────────────────┘ │
│ [⟳ Reset]  [⇓ Export CSV]  [⚙ Settings]           Proxy: ● Running│  ← 底栏
└──────────────────────────────────────────────────────────────────┘
```

### 6.1 顶栏

| 元素 | 说明 |
|------|------|
| **● DeepSeek Console** | 标题 + 代理运行状态（绿点 = 运行中，红点 = 已停止） |
| **请求计数** | 标题右侧显示当前累积接收了多少次请求 |
| **模型下拉框** | 右上角，选择计费模型（V4 Pro / V4 Flash / V3），影响费用计算 |

### 6.2 Server Status 卡片

| 字段 | 说明 |
|------|------|
| **Proxy** | 代理服务器状态。绿色 = 正在监听，红色 = 未启动 |
| **Upstream** | 上游地址，默认 `https://api.deepseek.com` |
| **Port** | 代理监听的地址和端口，默认 `127.0.0.1:8080` |
| **Uptime** | 代理已运行多长时间 |

### 6.3 Session Totals 卡片

| 字段 | 说明 |
|------|------|
| **Requests** | 本次启动以来处理的请求总数 |
| **Total Tokens** | Prompt tokens + Completion tokens 的总和 |
| **Cache Efficiency** | 缓存在全部输入 token 中的占比（越高越省钱） |
| **Total Cost** | 本次启动以来累计的估算费用 |

### 6.4 Last Request 面板

显示最近一次请求的详细信息：

| 字段 | 说明 |
|------|------|
| **Prompt** | 这次请求消耗的输入 token 数 |
| **Completion** | 这次请求生成的输出 token 数 |
| **Total** | Prompt + Completion |
| **Cache** | 缓存命中率（本次请求中缓存命中的 token 占比） |
| **Cost** | 本次请求的估算费用 |

### 6.5 图表区

- **Token Trend（左）**：折线图，显示最近 30 次请求的 Prompt token 数量趋势
- **Cache Breakdown（右）**：饼图，显示全部请求的缓存命中（绿色）vs 未命中（红色）分布

### 6.6 请求日志

表格，展示最近 30 条请求的摘要：

| 列 | 说明 |
|----|------|
| Time | 请求时间（精确到秒） |
| Tokens | `Prompt数+Completion数` |
| Cache | 缓存命中率 |
| Cost | 请求费用 |
| Model | 模型名称 |
| Status | 状态（`ok` = 正常，`err-401` = 鉴权失败，`err-502` = 上游错误） |

---

## 7. TUI 界面详解

命令行版仪表盘使用键盘快捷键：

| 快捷键 | 功能 |
|--------|------|
| **Q** | 退出程序 |
| **R** | 重置统计 |
| **E** | 导出 CSV 到桌面 |
| **H** | 显示当前状态 |

界面布局与 GUI 版类似，包含：
- Stats 面板（最新请求 + Session 统计）
- Charts 面板（Token 趋势图 + 缓存命中率柱状图）
- Request Log（滚动日志）

---

## 8. 功能操作

### 8.1 导出数据

1. 点击 GUI 底部 **「⇓ Export CSV」** 按钮
2. 或按快捷键（TUI 版按 `E`）
3. 一个 `deepseek_export_xxxxx.csv` 文件会出现在你的**桌面**上

CSV 文件可用 Excel、WPS 打开，包含所有历史请求的详细信息。

### 8.2 重置统计

- GUI：点击 **「⟳ Reset」** 按钮
- TUI：按 **R** 键

这会清空 Session Totals 和请求日志，但不会删除磁盘上的历史记录文件。

### 8.3 切换计费模型

- GUI：顶栏右侧的下拉框，选择 **DeepSeek V4 Pro / V4 Flash / V3**
- TUI：需要编辑 `config.json` 文件

切换后，所有请求的**新**费用计算都会使用对应模型的价格，但**历史记录中的费用不会重新计算**。

### 8.4 开机自启动

1. 点击 GUI 底部 **「⚙ Settings」** 按钮
2. 在设置窗口中，将 **「Launch on system startup」** 开关打开
3. 设置即时生效，开关关闭即可取消

> 原理：在 Windows 注册表 `HKCU\...\Run` 中添加/删除 `DeepSeekConsole` 条目。
> 仅限 EXE 版本，Python 源码运行时该功能不可用。

---

## 9. 文件说明与数据持久化

### 9.1 核心文件

| 文件 | 类型 | 说明 |
|------|------|------|
| `deepseek-console-gui.exe` | 可执行文件 | GUI 版主程序 |
| `deepseek-console.exe` | 可执行文件 | 命令行版主程序 |
| `deepseek_console.py` | Python 源码 | 核心逻辑（代理 + 数据模型 + 持久化） |
| `deepseek_gui.py` | Python 源码 | GUI 界面代码 |
| `requirements.txt` | 配置文件 | Python 依赖列表（不用于 EXE） |

### 9.2 自动生成的文件

首次运行 EXE 后，程序所在目录会自动创建：

| 文件/目录 | 作用 |
|-----------|------|
| `config.json` | 配置文件（端口、上游地址、计费模型等） |
| `data/stats.json` | 会话累计统计（每 30 秒自动保存，关闭时也会保存） |
| `data/history.jsonl` | 历史请求记录（每条请求一行 JSON，关闭后不丢失） |

> 删除 `data/` 目录等于清除全部历史记录。删除 `config.json` 后下次启动会自动生成默认配置。

### 9.3 config.json 默认内容

```json
{
    "listen_host": "127.0.0.1",
    "listen_port": 8080,
    "proxy_host": "api.deepseek.com",
    "proxy_protocol": "https",
    "history_size": 100,
    "save_interval": 30,
    "cost_model": "ds-v4-flash",
    "theme": "dark"
}
```

| 字段 | 默认值 | 说明 |
|------|--------|------|
| `listen_host` | `127.0.0.1` | 代理监听地址（只改 `0.0.0.0` 可让局域网其他设备连接） |
| `listen_port` | `8080` | 代理监听端口（如果 8080 被占用可改成其他端口） |
| `proxy_host` | `api.deepseek.com` | 上游 DeepSeek API 地址 |
| `cost_model` | `ds-v4-flash` | 默认计费模型（`ds-v4-pro` / `ds-v4-flash` / `ds-v3`） |

修改后**需要重启**程序才能生效。

---

## 10. 定价参考

以下是程序内置的定价表（美元，每百万 token）：

| 模型 | Input ($/M) | Cache Hit ($/M) | Output ($/M) |
|------|------------|-----------------|-------------|
| **DeepSeek V4 Pro** | $0.55 | $0.14 | $2.19 |
| **DeepSeek V4 Flash** | $0.14 | $0.0028 | $0.28 |
| **DeepSeek V3** | $0.27 | $0.07 | $1.10 |

- **Input**：每次请求的基础输入价格
- **Cache Hit**：命中 DeepSeek 前缀缓存时的输入价格（远低于普通 Input）
- **Output**：生成内容的价格

> 数据来源：DeepSeek API 官方文档，截至 2025 年 6 月。如果官方调价，你需要在 `deepseek_console.py` 源码的 `PRICING` 字典中手动更新。

---

## 11. 常见问题排查

### 问题 1：双击 EXE 没反应 / 窗口一闪而过

**原因**：可能是 8080 端口被占用。

**解决**：
1. 用记事本打开 `config.json`
2. 把 `"listen_port": 8080` 改成 `"listen_port": 9090`（或其他 1024–65535 之间的数字）
3. 保存，重新启动 EXE
4. 别忘了你应用的 API 地址也要从 `http://localhost:8080` 改成 `http://localhost:9090`

### 问题 2：配置了代理，但仪表盘没有任何数据

**检查清单**：
1. EXE 是否在运行？（GUI 窗口是否打开？标题栏是否是绿点？）
2. 应用的 API 地址**必须是** `http://localhost:8080`（**不是** `https://api.deepseek.com`）
3. 验证代理是否在监听：打开浏览器访问 `http://localhost:8080/health`，应该看到一段 JSON
4. 确认你已经向 DeepSeek 发送了一条消息（至少一次请求）

### 问题 3：费用显示为 $0.00000

**原因**：计费模型没选对，或请求没有消耗 token。

**检查**：
1. GUI 右上角的下拉框是否选对了你实际使用的模型？
2. 发一条实际的消息试试看

### 问题 4：Windows Defender 报毒 / SmartScreen 阻止

**原因**：PyInstaller 打包的 EXE 有时会被误报。

**解决**：
- 点击「更多信息」→「仍要运行」
- 或者把 `code/` 整个目录加入 Windows Defender 排除列表
- 也可以直接用 Python 源码运行：`python deepseek_gui.py`（需要先装依赖）

### 问题 5：怎么让局域网的其他设备也能用这个代理？

编辑 `config.json`，把 `"listen_host"` 从 `"127.0.0.1"` 改为 `"0.0.0.0"`，然后重启。其他设备用 `http://<你电脑的IP>:8080` 就能连上。

### 问题 6：所有请求都显示 err-401

**原因**：应用里没有正确配置 DeepSeek API Key，或者 Authorization Header 没有正确传递。

**解决**：检查你的应用的 API Key 设置，确保 Bearer Token 格式正确。（Console 只是转发，不会修改你的 API Key。）

### 问题 7：图表刷新很慢或卡顿

**原因**：Canvas 图表绘制需要一定计算量，数据量大时可能轻微延迟。

**说明**：图表每 1 秒刷新一次。如果积压了大量请求，可以点击「Reset」清空统计。

---

## 12. 进阶：命令行参数

如果你用的是命令行版（`deepseek-console.exe`），支持以下参数：

| 参数 | 作用 | 示例 |
|------|------|------|
| `--no-tui` | 纯代理模式，不显示界面 | `.\deepseek-console.exe --no-tui` |
| `--port=9090` | 自定义监听端口 | `.\deepseek-console.exe --port=9090` |
| `--host=0.0.0.0` | 自定义监听地址 | `.\deepseek-console.exe --host=0.0.0.0` |
| `--help` | 显示帮助信息 | `.\deepseek-console.exe --help` |

---

> **最后提醒**：这个程序是本地运行的代理 + 监控工具。它不会把你的数据发送到除了 DeepSeek 官方 API 以外的任何地方。你的 API Key 和对话内容始终只经过 `你电脑 → Console 代理 → api.deepseek.com` 这一条路。
