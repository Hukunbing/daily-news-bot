"""全局配置：八大领域、免费 RSS 源、时间与推送参数。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

# 采集窗口（小时）
LOOKBACK_HOURS = int(os.getenv("LOOKBACK_HOURS", "48"))

# 每个领域送入 AI 分析的新闻上限，以及最终入选日报的条数
MAX_CANDIDATES_PER_CATEGORY = int(os.getenv("MAX_CANDIDATES_PER_CATEGORY", "10"))
MAX_ITEMS_PER_CATEGORY = int(os.getenv("MAX_ITEMS_PER_CATEGORY", "3"))

# 单条 WxPusher 消息的安全字节上限（官方 65535 字节，留足余量）
WXPUSHER_MAX_BYTES = 56000

# 请求超时与重试
REQUEST_TIMEOUT = 15
MAX_RETRIES = 3

# 免费 AI 提供商优先级：按顺序自动切换，哪个可用用哪个，全部失败再降级为原始摘要
# 每个 provider 只需在 GitHub Secrets 里配置对应的 key 即自动启用，无需改代码
AI_PROVIDERS = [
    {
        "name": "Gemini",
        "env": "GEMINI_API_KEY",
        "protocol": "gemini",
        "models": ["gemini-2.5-flash", "gemini-2.0-flash"],
    },
    {
        "name": "智谱GLM",
        "env": "ZHIPU_API_KEY",
        "protocol": "openai",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "models": ["glm-4.7-flash", "glm-4-flash"],
    },
    {
        "name": "硅基流动",
        "env": "SILICONFLOW_API_KEY",
        "protocol": "openai",
        "endpoint": "https://api.siliconflow.cn/v1/chat/completions",
        "models": ["Qwen/Qwen2.5-7B-Instruct", "Qwen/Qwen3-8B"],
    },
    {
        "name": "OpenRouter",
        "env": "OPENROUTER_API_KEY",
        "protocol": "openai",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "models": ["qwen/qwen3-8b:free", "deepseek/deepseek-r1:free"],
    },
]

# 兼容旧配置：仅使用 Gemini 时的模型列表
GEMINI_MODELS = AI_PROVIDERS[0]["models"]


@dataclass
class Category:
    key: str
    name: str
    icon: str
    feeds: list[str]
    keywords: list[str] = field(default_factory=list)


# 八大领域。RSS 源均为免费公开源，已做可用性探测。
# 说明：GitHub Actions 的 runner 位于境外，境外源成功率比国内更高；
#       每个领域配置多个源，单个源失败不影响整体。
CATEGORIES: list[Category] = [
    Category(
        key="ai",
        name="AI 人工智能与新工具",
        icon="🤖",
        feeds=[
            "https://www.qbitai.com/feed",
            "https://www.ithome.com/rss/",
            "https://www.theverge.com/rss/index.xml",
            "https://www.technologyreview.com/feed/",
        ],
        keywords=["AI", "人工智能", "大模型", "GPT", "Gemini", "Claude", "OpenAI", "算力", "智能体", "Agent"],
    ),
    Category(
        key="economy",
        name="国内经济与商业趋势",
        icon="📊",
        feeds=[
            "https://www.huxiu.com/rss/0.xml",
            "https://www.tmtpost.com/rss.xml",
            "https://www.solidot.org/index.rss",
        ],
        keywords=["经济", "消费", "GDP", "政策", "市场", "产业", "商业", "内需", "出口"],
    ),
    Category(
        key="sidehustle",
        name="赚钱机会与副业",
        icon="💡",
        feeds=[
            "https://sspai.com/feed",
            "https://www.huxiu.com/rss/0.xml",
            "https://www.ifanr.com/feed",
            "https://www.tmtpost.com/rss.xml",
        ],
        keywords=["副业", "赚钱", "创业", "变现", "自由职业", "个体", "电商", "自媒体", "副收入"],
    ),
    Category(
        key="global",
        name="全球科技与重大新闻",
        icon="🌍",
        feeds=[
            "https://feeds.arstechnica.com/arstechnica/index",
            "https://www.wired.com/feed/rss",
            "https://www.theverge.com/rss/index.xml",
            "https://www.solidot.org/index.rss",
        ],
        keywords=["科技", "芯片", "太空", "航天", "能源", "全球", "国际", "监管", "NASA", "SpaceX"],
    ),
    Category(
        key="entertainment",
        name="游戏影视与互联网热点",
        icon="🎮",
        feeds=[
            "https://feeds.ign.com/ign/games-all",
            "https://www.pcgamer.com/rss/",
            "https://www.ithome.com/rss/",
            "https://www.ifanr.com/feed",
        ],
        keywords=["游戏", "影视", "电影", "剧", "Steam", "主机", "互联网", "平台", "票房", "电竞"],
    ),
    Category(
        key="property",
        name="商业地产与财务管理",
        icon="🏢",
        feeds=[
            "https://www.huxiu.com/rss/0.xml",
            "https://www.tmtpost.com/rss.xml",
            "https://www.cnbc.com/id/100003114/device/rss/rss.html",
        ],
        keywords=["地产", "房地产", "物业", "商业地产", "理财", "财务", "税务", "储蓄", "负债", "资产"],
    ),
    Category(
        key="consumer",
        name="汽车数码与消费产品",
        icon="🚗",
        feeds=[
            "https://carnewschina.com/feed/",
            "https://insideevs.com/rss/articles/all/",
            "https://www.ithome.com/rss/",
            "https://sspai.com/feed",
            "https://www.ifanr.com/feed",
        ],
        keywords=["汽车", "电动车", "新能源", "手机", "数码", "笔记本", "发布", "评测", "硬件", "EV"],
    ),
    Category(
        key="finance",
        name="投资与金融市场",
        icon="📈",
        feeds=[
            "https://www.cnbc.com/id/100003114/device/rss/rss.html",
            "https://feeds.marketwatch.com/marketwatch/topstories/",
            "https://www.tmtpost.com/rss.xml",
        ],
        keywords=["股市", "A股", "美股", "基金", "利率", "美联储", "黄金", "汇率", "投资", "IPO", "降息", "通胀"],
    ),
]

# 简体中文日报系统提示词
SYSTEM_PROMPT = """你是一位资深的中文财经与科技分析师，为普通读者撰写每日深度新闻简报。
你的分析必须客观、有洞察、可执行，不堆砌标题、不编造数据、不夸大其词。

要求：
1. 只基于提供的候选新闻素材进行分析，不要虚构素材中不存在的数字、公司、事件。
2. 从候选新闻中挑选最有价值、对普通人影响最大的 2-3 条，按重要性排序。
3. 每条新闻必须输出以下 5 个字段，全部用简体中文：
   - fact（新闻事实）：2-3 句，客观陈述发生了什么，保留关键主体、时间、数字。
   - change（核心变化）：1-2 句，说明相比此前发生了什么关键转折或新趋势。
   - analysis（深度分析）：3-4 句，解释背后的驱动因素、产业逻辑与连锁影响。
   - impact（对普通人的影响）：2 句，落到就业、消费、收入、生活成本等具体方面。
   - opportunity_risk（潜在机会或风险）：2 句，明确指出可把握的机会与需要警惕的风险。
4. 语言精炼、专业、克制，避免营销腔和情绪化措辞。
5. 严格只输出 JSON，不要输出任何解释文字或 Markdown 代码块标记。

输出格式（JSON 数组）：
[
  {
    "title": "新闻标题",
    "url": "原文链接",
    "source": "来源名称",
    "published": "发布时间原文",
    "fact": "...",
    "change": "...",
    "analysis": "...",
    "impact": "...",
    "opportunity_risk": "..."
  }
]"""
