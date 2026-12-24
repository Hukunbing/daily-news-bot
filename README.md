# 📰 daily-news-bot · 每日深度新闻日报

每天**北京时间 08:15** 自动采集过去 48 小时的新闻，经 Gemini AI 深度分析后，通过 WxPusher 推送到微信。全程使用 GitHub Actions 免费额度 + 免费 RSS 源 + Gemini 免费 API，**不需要服务器、不花钱**。

## 覆盖的八大领域

1. 🤖 AI 人工智能与新工具
2. 📊 国内经济与商业趋势
3. 💡 赚钱机会与副业
4. 🌍 全球科技与重大新闻
5. 🎮 游戏影视与互联网热点
6. 🏢 商业地产与财务管理
7. 🚗 汽车数码与消费产品
8. 📈 投资与金融市场

每条新闻包含：**新闻事实 / 核心变化 / 深度分析 / 对普通人的影响 / 机会与风险** 五个维度。

## 需要的密钥（GitHub Secrets）

在仓库页面顶部菜单 **Settings → Secrets and variables → Actions → New repository secret** 添加。

**推送（必填，已配置好）：**

| 名称 | 说明 | 状态 |
| --- | --- | --- |
| `WXPUSHER_SPT` | WxPusher 极简推送令牌（`SPT_` 开头） | 已配置 ✅ 无需改动 |

**AI 分析（四选一即可，程序按顺序自动切换，哪个能用用哪个）：**

| 优先级 | Secret 名称 | 免费平台 | 获取地址 | 特点 |
| --- | --- | --- | --- | --- |
| 1 | `GEMINI_API_KEY` | Google Gemini | https://aistudio.google.com/apikey | 需 Google 账号；部分账号免费层被限制 |
| 2 | `ZHIPU_API_KEY` | 智谱 GLM | https://bigmodel.cn/ | **推荐**，国内手机号注册，`glm-4.7-flash` 官方永久免费、中文强 |
| 3 | `SILICONFLOW_API_KEY` | 硅基流动 | https://cloud.siliconflow.cn/ | 国内可访问，有免费模型 |
| 4 | `OPENROUTER_API_KEY` | OpenRouter | https://openrouter.ai/ | 有 `:free` 免费模型 |

> 只要配好任意一个 key，程序就能生成五维度 AI 深度分析。多个都配则自动容灾：**Gemini 不可用时自动切到智谱 GLM**，全部不可用才降级为「原始新闻摘要」并提示原因。每天仅调用 8 次左右，全部在免费范围内。

### 最省事：用智谱免费 GLM（推荐）

如果 Gemini 提示免费层不可用，改用智谱即可，2 分钟搞定：

1. 打开 **https://bigmodel.cn/**，用手机号注册并登录（控制台完成后可实名）。
2. 左侧 **API Keys → 创建 API Key**，复制生成的密钥。
3. 回到本仓库 **Settings → Secrets and variables → Actions → New repository secret**：
   - Name 填：`ZHIPU_API_KEY`
   - Secret 粘贴刚才复制的密钥
   - 点 **Add secret** 保存。
4. 到 **Actions** 手动运行一次即可验证。

> 中国大陆本地无法直连 Google，但 **GitHub Actions 的服务器在境外**，Gemini 本身不受本地网络影响；若 Gemini 报「free tier not available」是 Google 账号/项目侧限制，换智谱即可免费解决。

## 手动测试推送

进入仓库 **Actions** 标签 → 左侧选 **「每日深度新闻日报」** → 右侧 **「Run workflow」** → 点绿色 **Run workflow** 按钮。等 1~3 分钟，即可在微信收到日报。

## 定时规则

`.github/workflows/daily-news.yml` 中：

```yaml
on:
  schedule:
    - cron: '15 0 * * *'
```

GitHub Actions 用 UTC 时间，`00:15 UTC` = `08:15 北京时间`。

## 目录结构

```
├── main.py                        主入口
├── requirements.txt               Python 依赖
├── src/
│   ├── config.py                  八大领域 + 免费 RSS 源 + 分析提示词
│   ├── fetcher.py                 并发采集 / 48h 过滤 / 去重 / 归类
│   ├── state.py                   跨天去重缓存
│   ├── analyzer.py                Gemini 分析 / 多模型回退 / 失败降级
│   ├── reporter.py                中文 HTML 日报 / 自动分片
│   └── pusher.py                  WxPusher SPT 推送 / 重试
└── .github/workflows/daily-news.yml
```

## 健壮性设计

- **网络错误**：每个 RSS 源与推送接口均带超时 + 指数退避重试，单源失败不影响整体。
- **重复新闻**：URL 规范化 + 标题相似度去重 + 跨天指纹缓存（72 小时）。
- **接口失败**：Gemini 不可用时自动切换备用模型；全部失败则推送「原始新闻摘要版」并说明原因，保证每天仍能看到新闻。
- **长度限制**：日报按字节自动分片（每片 < 56KB），避免超出 WxPusher 的 65535 字节上限。
