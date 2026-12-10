# 秒存视频 · AI 万能视频下载总结平台

> 基于 FastAPI + Vue 3 + Vite + yt-dlp + OpenAI 兼容 LLM（默认 DeepSeek）的全栈 AI 工具产品：从任意视频链接（或分享口令）到「下载 + 双 SSE 流式 AI 总结与对话 + 思维导图 + 三格式字幕 + 历史云端同步」一站式完成。

## ✨ 核心功能

| 模块 | 说明 |
|---|---|
| 多平台视频下载 | 基于 `yt-dlp` 支持 1800+ 平台解析与多清晰度下载，支持直接粘贴含中文标题的分享口令自动提取链接；内置单文件大小上限与 SSRF 公网 URL 校验 |
| 抖音专用解析 | Playwright 无头浏览器实现免 Cookie 捕获无水印源（支持长链接与 `v.douyin.com` 短链），内置并发信号量防 OOM |
| 多模型 LLM 抽象 | 原生支持 DeepSeek 与任意 OpenAI 兼容接口（`llm_base_url` / `llm_model` / `llm_api_key`），自动按模型决定是否关闭 `thinking` 字段，内置 429/5xx 指数退避重试 |
| AI 视频总结（真 SSE） | `POST /api/summarize/stream` 实时流式推送，短视频直出 + 长视频分段 Map-Reduce 汇总，1 小时规范化缓存命中秒出，按需懒加载 ByteMD 渲染 |
| 交互式思维导图 | AI 生成 Markdown 大纲 → 按需懒加载 `markmap` 渲染，支持缩放/拖拽/全屏/高清 PNG 与 `.md` 导出（登录可用，免费用户每日 5 次，VIP 无限） |
| AI 视频问答（真 SSE） | `POST /api/chat/stream` 流式多轮对话追问（VIP 权益），支持快捷追问芯片、停止生成、安全 Markdown 渲染与一键复制 |
| 字幕体系 | 统一有界 `SUBTITLE_CACHE`（提取/总结/导图/对话共享，不重复拉取），支持在线检索、B 站/YouTube 时间戳跳播与 **SRT / VTT / TXT 三格式导出** |
| 历史记录与体验 | 登录后自动同步历史记录与已生成总结到 SQLite（支持删除），未登录本机保存；支持浅色/深色模式切换、`Ctrl/⌘+K` 聚焦、`Esc` 关闭弹窗 |
| 账号与会员支付 | bcrypt + JWT 注册登录，免费用户每日 3 次 AI 总结（单事务原子扣费 + 失败退还），VIP 会员通过 Stripe Checkout + Webhook 验签幂等开通 |
| 安全、限流与可观测 | SSRF 内网/云元数据拦截、CORS/支付回跳白名单、滑动窗口限流、`/api/cookies/*` 本机/令牌与 Nginx 纵深隔离、`X-Request-ID` 链路日志与 `/api/health` 缓存指标 |
| SEO / GEO | TDK、JSON-LD 结构化数据、`sitemap.xml`、`robots.txt`、`<noscript>` 爬虫兜底正文，支持构建期环境变量注入真实域名 |

## 🏗 架构

```
浏览器 (Vue 3 + Vite 代码分割 + 原生响应式浅/深色 CSS)
   │
   ▼
Nginx（静态资源 + 反向代理 + 封堵 /api/cookies/* + SSE 无缓冲）
   ├── /        → 前端静态产物 dist/（首屏入口 ~125 kB，ByteMD/Markmap 按需加载）
   └── /api/    → 反向代理后端 FastAPI (uvicorn + lifespan + Request-ID)
                    ├── routers/media.py   解析 / 下载 / 任务查询 / 健康与缓存指标
                    ├── routers/ai.py      SSE 流式总结 / 流式对话 / 三格式字幕 / 导图 / 历史
                    ├── routers/auth.py    JWT 账号 / 额度 / Stripe Checkout + Webhook
                    ├── routers/cookies.py 运营者 cookies.txt 管理（限本机或 Admin Token）
                    ├── services/media.py  yt-dlp + ffmpeg + 分享口令提取 + 代理适配 + 清理
                    ├── douyin_fallback.py Playwright Chromium 抖音免 Cookie 解析（含短链）
                    ├── summarizer.py      统一字幕缓存 / SRT·VTT·TXT 构建 / 多模型 SSE & Map-Reduce
                    ├── security.py        SSRF 校验 / 缓存键规范化 / 滑动窗口限流
                    └── db.py              SQLite WAL（users / orders / usage / history）
```

## 📦 目录结构

```
├── .github/workflows/ci.yml   GitHub Actions（后端 pytest + 前端构建与 SEO 校验）
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI 入口装配、lifespan、Request-ID 与结构化日志
│   │   ├── state.py           共享运行时状态（有界缓存 / 字幕共享缓存 / 任务与信号量）
│   │   ├── settings.py        配置加载与业务常量（多模型 LLM / CORS 白名单 / 额度）
│   │   ├── security.py        SSRF 校验 / 追踪参数清洗 / 限流器
│   │   ├── db.py              SQLite 数据层（原子预扣额度 / 幂等订单状态机 / 历史持久化）
│   │   ├── auth.py            bcrypt 密码 + JWT 签发校验
│   │   ├── payments.py        Stripe Checkout + Webhook 验签与激活
│   │   ├── summarizer.py      统一字幕缓存 / 三格式构建 / 多模型流式与分段总结
│   │   ├── douyin_fallback.py Playwright 抖音无头浏览器解析（长链与 v.douyin.com 短链）
│   │   ├── routers/           media / ai / auth / cookies 路由模块
│   │   └── services/          media 解析下载、口令提取与定时清理服务
│   ├── scripts/
│   │   └── healthcheck.py     依赖、配置键、cookies 过期与数据库体检 CLI
│   ├── tests/                 pytest 自动化安全、缓存、并发与流式接口测试套件
│   ├── Dockerfile
│   ├── requirements.txt
│   └── requirements-dev.txt
├── frontend/
│   ├── src/
│   │   ├── App.vue            工作台主容器（浅/深色主题、快捷键、状态协调）
│   │   ├── api/client.js      鉴权请求头与 SSE 流消费器
│   │   ├── utils/             subtitle.js（三格式与跳播）/ markdown.js / url.js（口令提取）
│   │   ├── components/        Navbar / RecentHistory / BatchDownload / VideoInfoCard / SummaryTab / SubtitleTab / MindmapTab / ChatTab / LandingSections / AuthModal / CookiesModal
│   │   └── style.css          浅色与深色响应式样式系统
│   ├── public/                SEO 站点文件（robots / sitemap / manifest / 图标）
│   ├── vite.config.js         含构建期 SEO 域名与站长验证码注入插件
│   └── Dockerfile
├── deploy/
│   └── nginx.conf             生产 Nginx 配置（含 SSE 无缓冲与 /api/cookies/ 403 拦截）
├── docker-compose.yml         前后端一键容器编排
└── docs/                      需求分析 / 方案设计 / 项目总结 / 部署上线
```

## 🚀 本地启动

```bash
# 1. 后端
cd backend
python -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python -m playwright install chromium
cp config.example.json config.json   # 填入 LLM / Stripe / JWT 配置
venv/bin/python -m uvicorn app.main:app --reload --port 8000

# 2. 前端
cd frontend && npm install && npm run dev   # http://localhost:5173
```

## 🐳 Docker Compose 一键部署

```bash
# 准备后端配置（从模板复制并填入真实密钥）
cp backend/config.example.json backend/config.json
touch backend/cookies.txt backend/app.db

# 注入生产域名并启动（构建期自动替换 SEO 中的 localhost 占位）
VITE_SITE_URL=https://your-domain.com \
ALLOWED_ORIGINS=https://your-domain.com \
APP_PORT=8080 \
docker compose up -d --build
```

## 🧪 测试与运维体检

```bash
# 运行后端自动化测试
pip install -r backend/requirements-dev.txt
python -m pytest backend/tests -v

# 运行运维体检脚本（检测 yt-dlp 版本、配置完整性、cookies 过期与 VIP 到期情况）
python backend/scripts/healthcheck.py
```

## 📚 来源声明

本项目基于编程导航课程《Python 全栈 | AI 万能视频下载总结器项目教程》（作者：程序员鱼皮，开源原型：[liyupi/free-video-downloader](https://github.com/liyupi/free-video-downloader)）学习起步，在其基础上独立完成了以下扩展与工程落地：

- 字幕在线检索与时间戳跳播 + SRT/VTT/TXT 三格式导出、分享口令自动提取、批量下载队列、思维导图全屏/PNG/Markdown 导出
- 双 SSE 流式体验（AI 总结 + VIP 对话追问）、统一字幕共享缓存、多 OpenAI 兼容模型支持、历史记录云端同步、浅/深色模式、代码分割
- JWT 账号 + 原子每日免费配额 + VIP 会员体系 + Stripe 支付闭环（Checkout / Webhook 验签幂等）
- SSRF/开放重定向/限流/Cookies 接口纵深安全加固、前后端模块化拆分、Docker 化、GitHub Actions CI 与全量自动化测试
- SEO/GEO 静态增强与构建期环境变量注入、阿里云大陆服务器生产上线实践（详见 `docs/部署上线.md`）
