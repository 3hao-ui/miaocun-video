# 秒存视频 · AI 万能视频下载总结平台

> 基于 FastAPI + Vue 3 + yt-dlp + DeepSeek 的全栈 AI 工具产品：从任意视频链接到「下载 + AI 总结 + 思维导图 + 视频问答」一站式完成。
>
> 在线演示：https://47.120.34.207:18080 （自签 HTTPS 证书，首次打开请在浏览器提示处点击「高级 → 继续前往」）

## ✨ 核心功能

| 模块 | 说明 |
|---|---|
| 多平台视频下载 | 基于 yt-dlp 支持 1800+ 平台解析与多清晰度下载，ffmpeg 自动合并音视频流 |
| 抖音专用解析 | Playwright 无头浏览器实现免 Cookie 解析，直接粘贴分享链接获取无水印源 |
| AI 视频总结 | DeepSeek 基于字幕生成结构化摘要，SSE 流式推送打字机效果，长视频 30 秒get要点 |
| 交互式思维导图 | AI 生成 Markdown 大纲 → markmap 渲染，支持缩放/拖拽/全屏/高清 PNG 导出 |
| AI 视频问答 | 基于字幕上下文的多轮对话追问，辅助深度学习 |
| 字幕体系 | B 站等平台字幕提取，在线阅读 + SRT/VTT/TXT 三格式导出 |
| 批量下载队列 | 多链接排队解析下载 |
| 账号与会员 | JWT 注册登录，免费用户每日 3 次 AI 配额，VIP 不限次（Stripe Checkout + Webhook 支付闭环） |
| SEO/GEO | TDK、JSON-LD 结构化数据、sitemap、noscript 爬虫兜底 |

## 🏗 架构

```
浏览器 (Vue 3 + Vite + Tailwind CSS)
   │
   ▼
Nginx（宝塔站点，HTTPS）
   ├── /        → 前端静态产物 dist/
   └── /api/    → 反向代理 127.0.0.1:8000 (FastAPI, uvicorn)
                    ├── yt-dlp + ffmpeg     解析/下载/合并
                    ├── Playwright Chromium 抖音免 Cookie 解析
                    ├── DeepSeek API        总结/导图/问答（SSE 流式）
                    ├── SQLite              users / orders / usage
                    ├── Stripe              Checkout + Webhook 验签 + 幂等
                    └── Supervisor          进程守护
```

- 后端仅监听 127.0.0.1，公网只暴露 Nginx
- 敏感配置（API Key / JWT 密钥 / cookies / 数据库）全部 gitignore，运行时经 `config.json` 注入

## 📦 目录结构

```
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI 入口 + 全部 API 路由
│   │   ├── summarizer.py      字幕获取 + DeepSeek 总结/导图 + SSE
│   │   ├── douyin_fallback.py Playwright 抖音无 Cookie 解析
│   │   ├── auth.py            JWT 注册登录 + 配额门控
│   │   ├── payments.py        Stripe Checkout + Webhook 验签
│   │   ├── db.py              SQLite 用户/订单/用量
│   │   └── settings.py        配置加载
│   └── requirements.txt
├── frontend/
│   ├── src/App.vue            组件化前端（双栏布局/页签/队列/导图）
│   └── public/                SEO 站点文件（robots/sitemap/manifest）
└── docs/                      需求分析 / 方案设计 / 项目总结 / 部署上线
```

## 🚀 本地启动

```bash
# 后端
cd backend
python -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python -m playwright install chromium
cp config.example.json config.json   # 填入 DeepSeek/Stripe/JWT 配置
venv/bin/python -m uvicorn app.main:app --reload --port 8000

# 前端
cd frontend && npm install && npm run dev   # http://localhost:5173
```

## 🖥 生产部署（已实操）

阿里云 ECS（Ubuntu 22.04）+ 宝塔面板：Nginx 反代、Supervisor 守护、Playwright 服务器端环境、HTTPS 证书。部署过程中实测定位了多项国内网络环境的真实问题（未备案裸 IP 明文 HTTP 被 DPI 重置、机房 IP 触发 B 站 412 风控等）及对应解法，详见 `docs/部署上线.md`。

## 📚 来源声明

本项目基于编程导航课程《Python 全栈 | AI 万能视频下载总结器项目教程》（作者：程序员鱼皮，开源原型：[liyupi/free-video-downloader](https://github.com/liyupi/free-video-downloader)）学习起步，在其基础上独立完成了以下扩展与工程落地：

- 字幕在线阅读 + 三格式导出、批量下载队列、思维导图全屏/高清导出（html-to-image 方案）
- AI 多轮对话追问、同屏双栏四页签工作台、ByteMD 渲染、整站 UI 改版
- JWT 账号 + 每日免费配额 + VIP 会员体系 + Stripe 支付闭环（Checkout/Webhook 验签/幂等）
- SEO/GEO 静态增强（JSON-LD/noscript 爬虫兜底/sitemap/百度站长）
- 阿里云大陆服务器生产上线：DPI/SNI 风控调研、自签 HTTPS 过渡、Let's Encrypt DNS-01 证书、B 站风控双对策、运营者 cookies 管理面板
