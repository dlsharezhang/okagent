"""技能广场（skillhub.*）—— 「工具技能」模块里把国民级 App 的 Skill/MCP/CLI 策展成可发现、可接入的技能卡片。

对标参考文章《盘点16个把自己蒸馏成Skills的国民级App》＋ WorkBuddy 内置 Skill 生态：瑞幸/高德/飞书/美图…
都把自身能力封装成 Skill/MCP/CLI 开放给 Agent。本模块只做"**策展目录 + 接入入口 + 能力展示 + 启用编排**"，
**绝不自研各家业务**（点单/路径/支付等都在各家侧完成）。"启用"复用底座既有的技能安装/热重载（`skills.manage install`
+ `skills.reload`，server.py），或写一份原生封装 SKILL.md 落 HERMES_HOME/skills。Ok Agent 功能，非上游。
"""
import json
import logging
import time

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_HUB = 7000  # skillhub.* 错误码命名空间

# 分类（决定前端分组顺序 + 占位卡面配色）。
_CATEGORIES = [
    {"id": "餐饮", "color": "#f59e0b"},
    {"id": "出行", "color": "#3b82f6"},
    {"id": "地图", "color": "#10b981"},
    {"id": "生活", "color": "#f97316"},
    {"id": "办公", "color": "#6366f1"},
    {"id": "金融", "color": "#ef4444"},
    {"id": "娱乐", "color": "#ec4899"},
    {"id": "创作", "color": "#a855f7"},
]

# 接入方式 / 前置条件的中文标签（前端 badge）。
_NEEDS_LABEL = {
    "none": "即用",
    "account": "需账号登录",
    "apikey": "需 API Key",
    "login": "需扫码登录",
    "developer": "面向开发者",
}

# 16 个国民级 App 的策展表（来源：参考文章，已核对各家开放页/能力）。
# integration: skill|mcp|cli 主接入方式；needs: 启用前置；priority: 1/2/3 优先开发，0 为常规。
_CATALOG = [
    {"id": "luckin", "name": "瑞幸咖啡", "category": "餐饮", "emoji": "🍵",
     "tagline": "用 Agent 点咖啡、查门店、搜商品",
     "capabilities": ["查找最近门店", "搜商品 / 推荐饮品", "下单到店自取（扫码支付）"],
     "official_url": "https://open.lkcoffee.com", "integration": "skill", "needs": "account"},
    {"id": "mcdonalds", "name": "麦当劳", "category": "餐饮", "emoji": "🍔",
     "tagline": "查活动优惠、领券",
     "capabilities": ["查活动日历", "领取优惠券"],
     "official_url": "https://open.mcd.cn/mcp", "integration": "mcp", "needs": "account"},
    {"id": "fliggy", "name": "飞猪", "category": "出行", "emoji": "✈️",
     "tagline": "机票 / 酒店 / 门票 / 用车 规划预定",
     "capabilities": ["机票查询与规划", "酒店查询", "门票 / 用车", "周末游行程规划"],
     "official_url": "https://flyai.open.fliggy.com", "integration": "skill", "needs": "apikey"},
    {"id": "didi", "name": "滴滴出行", "category": "出行", "emoji": "🚕",
     "tagline": "实时叫车、订单、司机位置",
     "capabilities": ["实时叫车", "预约出行", "订单查询", "查看司机位置"],
     "official_url": "https://mcp.didichuxing.com", "integration": "skill", "needs": "account"},
    {"id": "amap", "name": "高德地图", "category": "地图", "emoji": "🗺️",
     "tagline": "搜地点、规划路径、查天气",
     "capabilities": ["POI / 地点搜索", "路径规划", "天气查询", "周边搜索（酒店 / 餐厅…）"],
     "official_url": "https://lbs.amap.com", "integration": "mcp", "needs": "apikey", "priority": 2},
    {"id": "txmap", "name": "腾讯地图", "category": "地图", "emoji": "📍",
     "tagline": "搜索 / 规划 / 天气 + 3D 地图开发",
     "capabilities": ["地点搜索", "路径规划", "天气查询", "3D 地图 / Three.js 开发"],
     "official_url": "https://lbs.qq.com", "integration": "skill", "needs": "apikey"},
    {"id": "meituan-paotui", "name": "美团跑腿", "category": "生活", "emoji": "🛵",
     "tagline": "跑腿下单、地址簿匹配",
     "capabilities": ["发起跑腿 / 取送", "地址簿优先匹配", "下单前订单预览确认"],
     "official_url": "https://github.com/meituan/MT-Paotui-For-Client", "integration": "skill", "needs": "account"},
    {"id": "feishu", "name": "飞书", "category": "办公", "emoji": "📨",
     "tagline": "消息 / 文档 / 日程 / 审批",
     "capabilities": ["发消息 / 群通知", "云文档读写", "日程管理", "审批 / 多维表格"],
     "official_url": "https://open.feishu.cn", "integration": "skill", "needs": "account", "priority": 3},
    {"id": "dingtalk", "name": "钉钉", "category": "办公", "emoji": "📋",
     "tagline": "消息 / 待办 / 日程 / 审批",
     "capabilities": ["消息收发", "待办", "日程", "审批流"],
     "official_url": "https://open.dingtalk.com", "integration": "skill", "needs": "account"},
    {"id": "wecom", "name": "企业微信", "category": "办公", "emoji": "💼",
     "tagline": "消息 / 通讯录",
     "capabilities": ["消息收发", "通讯录管理"],
     "official_url": "https://github.com/WecomTeam/wecom-cli", "integration": "cli", "needs": "account"},
    {"id": "txdocs", "name": "腾讯文档", "category": "办公", "emoji": "📄",
     "tagline": "在线文档 / 知识库 / AI PPT",
     "capabilities": ["创建 / 编辑在线文档", "知识库管理", "AI PPT 生成"],
     "official_url": "https://docs.qq.com/open/document/", "integration": "skill", "needs": "account"},
    {"id": "alipay", "name": "支付宝", "category": "金融", "emoji": "💰",
     "tagline": "支付能力接入（面向开发者）",
     "capabilities": ["手机 / 网页支付接入", "订单查询", "退款 / 退款查询", "生成收款链接"],
     "official_url": "https://open.alipay.com", "integration": "mcp", "needs": "developer"},
    {"id": "wechatpay", "name": "微信支付", "category": "金融", "emoji": "💳",
     "tagline": "支付接入 / 商品券（面向开发者）",
     "capabilities": ["支付产品选型建议", "示例代码", "代码安全检查", "商品券发券 / 核销"],
     "official_url": "https://github.com/wechatpay-apiv3/wechatpay-skills", "integration": "skill", "needs": "developer"},
    {"id": "weread", "name": "微信读书", "category": "娱乐", "emoji": "📖",
     "tagline": "书架 / 进度 / 笔记 / 荐书",
     "capabilities": ["查书架", "阅读进度 / 时长统计", "笔记划线检索", "搜书 / 书籍详情", "相似书推荐"],
     "official_url": "https://weread.qq.com/r/weread-skills", "integration": "skill", "needs": "login", "priority": 1},
    {"id": "netease-music", "name": "网易云音乐", "category": "娱乐", "emoji": "🎵",
     "tagline": "搜索 / 播放 / 歌单 / 画像",
     "capabilities": ["搜索音乐", "播放控制", "歌单管理", "红心偏好画像分析"],
     "official_url": "https://github.com/NetEase/skills", "integration": "skill", "needs": "login"},
    {"id": "meitu", "name": "美图", "category": "创作", "emoji": "🎨",
     "tagline": "图片编辑 / 文生图 / 文生视频 / 换脸换装",
     "capabilities": ["图片编辑", "文生图", "文生视频", "AI 写真 / 换脸", "虚拟换装", "背景替换"],
     "official_url": "https://www.miraclevision.com/open-claw", "integration": "cli", "needs": "account"},
]

_CAT_COLOR = {c["id"]: c["color"] for c in _CATEGORIES}


def _hub_state_path():
    """技能广场启用状态落盘（Phase B 真启用时写）：HERMES_HOME/skillhub/state.json。"""
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "skillhub" / "state.json"


def _read_enabled() -> set:
    try:
        p = _hub_state_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            return set(data.get("enabled") or [])
    except Exception:  # noqa: BLE001
        pass
    return set()


def _write_enabled(ids: set) -> None:
    p = _hub_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"enabled": sorted(ids), "updated_at": int(time.time())}, ensure_ascii=False), encoding="utf-8")


def _installed(entry_id: str, enabled: set) -> bool:
    """是否已接入：启用状态文件里有 / 或 HERMES_HOME/skills 下已装同名技能目录。"""
    if entry_id in enabled:
        return True
    try:
        from agent.skill_utils import get_skills_dir

        return (get_skills_dir() / entry_id).is_dir()
    except Exception:  # noqa: BLE001
        return False


def _shape(entry: dict, enabled: set) -> dict:
    return {
        **entry,
        "priority": entry.get("priority", 0),
        "color": _CAT_COLOR.get(entry["category"], "#64748b"),
        "needs_label": _NEEDS_LABEL.get(entry.get("needs", "none"), ""),
        "installed": _installed(entry["id"], enabled),
    }


@method("skillhub.catalog")
def _(rid, params: dict) -> dict:
    """技能广场策展目录：16 个国民级 App 技能卡片（分类 + 能力 + 接入方式 + 启用状态）。"""
    try:
        enabled = _read_enabled()
        skills = [_shape(e, enabled) for e in _CATALOG]
        return _ok(rid, {"categories": [c["id"] for c in _CATEGORIES], "skills": skills})
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.catalog 失败")
        return _err(rid, _ERR_HUB + 1, f"读取技能广场失败：{' '.join(str(e).split())[:160]}")


@method("skillhub.status")
def _(rid, params: dict) -> dict:
    p = params or {}
    sid = (p.get("id") or "").strip()
    entry = next((e for e in _CATALOG if e["id"] == sid), None)
    if not entry:
        return _err(rid, _ERR_HUB + 2, "技能不存在")
    return _ok(rid, {"id": sid, "installed": _installed(sid, _read_enabled())})


# ── 启用 / 停用：把策展技能落成标准 SKILL.md（底座可发现）+ 复用 skills.reload 热加载 ──────────

def _read_state() -> dict:
    try:
        p = _hub_state_path()
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def _write_state(state: dict) -> None:
    p = _hub_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = int(time.time())
    p.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


# 微信读书官方 Agent 网关（来自官方 weread-skill：i.weread.qq.com/api/agent/gateway，Bearer 鉴权）。
_WEREAD_GATEWAY = "https://i.weread.qq.com/api/agent/gateway"
_WEREAD_VERSION = "1.0.3"
_WEREAD_USAGE = (
    "\n## 接口调用规范（官方 Agent 网关）\n"
    f"统一入口：`POST {_WEREAD_GATEWAY}`，鉴权 `Authorization: Bearer $WEREAD_API_KEY`（格式 wrk-xxxx），"
    "`Content-Type: application/json`。Body 为 JSON：`api_name` 指定接口、业务参数**平铺在顶层**（勿包进 params）、"
    f"每次必须带 `\"skill_version\": \"{_WEREAD_VERSION}\"`。发 `{{\"api_name\": \"/_list\"}}` 可查全部接口。\n"
    "常用：`/store/search`(搜书,keyword)、`/shelf/sync`(书架)、`/user/notebooks`(笔记本)、`/book/bookmarklist`(划线)。\n"
    "回包 `errcode` 非 0 为错误；时间戳转 YYYY-MM-DD，阅读时长（秒）转「X小时Y分钟」。\n"
)

# 飞书：复用本机已接飞书网关的 bot 凭据（消息网关常驻），直连飞书开放平台 REST。
_FEISHU_USAGE = (
    "\n## 本机飞书接入（复用消息网关 bot 凭据）\n"
    "本机已常驻飞书 bot（消息网关在线），技能广场复用其 `FEISHU_APP_ID`/`FEISHU_APP_SECRET` 直连飞书开放平台：\n"
    "先取 `tenant_access_token`，再调 `/open-apis/bot/v3/info`（验证 bot）、`/open-apis/im/v1/chats`（机器人所在群）、"
    "`/open-apis/im/v1/messages`（发群消息，msg_type=text）。后端 RPC `skillhub.feishu_query`，"
    "`action` 取 `bot_info` / `chats` / `send`（send 需 `chat_id`+`text`）。\n"
    "另有云文档/云盘工具（feishu_doc_tool / feishu_drive_tool）可读写飞书文档。发消息等敏感操作不自动执行、由用户确认。\n"
)


def _write_app_skill(entry: dict) -> None:
    """把策展条目落成标准 SKILL.md（带 metadata.hermes.skillhub 标记，与用户技能 user_created 区分）。"""
    import yaml

    from agent.skill_utils import get_skills_dir

    caps = "\n".join(f"- {c}" for c in entry.get("capabilities", []))
    body = (
        f"# {entry['name']}\n\n{entry.get('tagline', '')}\n\n"
        f"官方开放平台：{entry.get('official_url', '')}（接入方式：{entry.get('integration', '').upper()}）。\n\n"
        f"## 支持的能力\n{caps}\n\n"
        f"## 说明\n这是 {entry['name']} 官方开放的能力，由 Ok Agent 技能广场策展接入。"
        f"支付等敏感环节由官方在其 App 内完成（不代付）。\n"
    )
    if entry["id"] == "weread":
        body += _WEREAD_USAGE
    elif entry["id"] == "feishu":
        body += _FEISHU_USAGE
    fm = {
        "name": entry["id"], "description": entry.get("tagline") or entry["name"],
        "version": "1.0.0", "platforms": ["linux", "macos", "windows"],
        "metadata": {"hermes": {"tags": [entry["category"], entry["id"]], "skillhub": entry["id"],
                                "display_name": entry["name"]}},
    }
    head = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
    d = get_skills_dir() / entry["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\n{head}\n---\n\n{body}", encoding="utf-8")


@method("skillhub.enable")
def _(rid, params: dict) -> dict:
    """启用一个技能广场条目：落标准 SKILL.md + 存配置（如高德 key）+ 热重载（skills.reload）。"""
    p = params or {}
    sid = (p.get("id") or "").strip()
    config = p.get("config") if isinstance(p.get("config"), dict) else {}
    entry = next((e for e in _CATALOG if e["id"] == sid), None)
    if not entry:
        return _err(rid, _ERR_HUB + 3, "技能不存在")
    try:
        _write_app_skill(entry)
        state = _read_state()
        enabled = set(state.get("enabled") or [])
        enabled.add(sid)
        state["enabled"] = sorted(enabled)
        if config:
            cfg = state.get("config") or {}
            cfg[sid] = {**(cfg.get(sid) or {}), **config}
            state["config"] = cfg
        _write_state(state)
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.enable 失败")
        return _err(rid, _ERR_HUB + 4, f"启用失败：{' '.join(str(e).split())[:160]}")

    # 热重载，让聊天 agent 立刻看见（best-effort，失败不致命）。
    reloaded = False
    try:
        from agent.skill_commands import reload_skills

        reload_skills()
        reloaded = True
    except Exception:  # noqa: BLE001
        logger.warning("skillhub.enable: skills.reload 失败（不致命）")
    return _ok(rid, {"id": sid, "enabled": True, "reloaded": reloaded})


@method("skillhub.disable")
def _(rid, params: dict) -> dict:
    import shutil

    from agent.skill_utils import get_skills_dir

    p = params or {}
    sid = (p.get("id") or "").strip()
    if not next((e for e in _CATALOG if e["id"] == sid), None):
        return _err(rid, _ERR_HUB + 5, "技能不存在")
    try:
        d = get_skills_dir() / sid
        if d.is_dir():
            shutil.rmtree(d)
        state = _read_state()
        state["enabled"] = sorted(set(state.get("enabled") or []) - {sid})
        _write_state(state)
        try:
            from agent.skill_commands import reload_skills

            reload_skills()
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.disable 失败")
        return _err(rid, _ERR_HUB + 6, f"停用失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"id": sid, "enabled": False})


# ── 高德地图：真接入（高德 Web 服务 REST，免费 key）。优先项 #123 ────────────────────────────

def _amap_get(path: str, params: dict, key: str) -> dict:
    import urllib.parse
    import urllib.request

    q = urllib.parse.urlencode({**params, "key": key})
    url = f"https://restapi.amap.com/v3/{path}?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": "OkAgent/1.0"})
    with urllib.request.urlopen(req, timeout=12) as resp:  # noqa: S310 (固定高德域名)
        return json.loads(resp.read().decode("utf-8"))


@method("skillhub.amap_query")
def _(rid, params: dict) -> dict:
    """高德地图实时查询：action=poi（地点搜索）/ weather（天气）。用启用时存的 key 或本次传入的 key。"""
    p = params or {}
    action = (p.get("action") or "poi").strip()
    key = (p.get("key") or "").strip() or ((_read_state().get("config") or {}).get("amap") or {}).get("amap_key", "")
    if not key:
        return _err(rid, _ERR_HUB + 7, "请先启用高德地图并填入 API Key")
    try:
        if action == "weather":
            city = (p.get("city") or "").strip()
            if not city:
                return _err(rid, _ERR_HUB + 8, "请提供城市（名称或 adcode）")
            data = _amap_get("weather/weatherInfo", {"city": city, "extensions": "base"}, key)
            if data.get("status") != "1":
                return _err(rid, _ERR_HUB + 9, f"高德返回错误：{data.get('info', '未知')}")
            lives = data.get("lives") or []
            return _ok(rid, {"action": "weather", "lives": lives})
        # 默认 POI 文本搜索
        kw = (p.get("keywords") or "").strip()
        if not kw:
            return _err(rid, _ERR_HUB + 10, "请提供搜索关键词")
        args = {"keywords": kw, "offset": "10", "page": "1", "extensions": "base"}
        if p.get("city"):
            args["city"] = str(p["city"]).strip()
        data = _amap_get("place/text", args, key)
        if data.get("status") != "1":
            return _err(rid, _ERR_HUB + 11, f"高德返回错误：{data.get('info', '未知')}")
        pois = [
            {"name": x.get("name"), "address": x.get("address"), "type": x.get("type"),
             "tel": x.get("tel") if isinstance(x.get("tel"), str) else "", "location": x.get("location")}
            for x in (data.get("pois") or [])[:10]
        ]
        return _ok(rid, {"action": "poi", "count": int(data.get("count") or 0), "pois": pois})
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.amap_query 失败")
        return _err(rid, _ERR_HUB + 12, f"查询失败：{' '.join(str(e).split())[:160]}")


# ── 微信读书：真接入（官方 Agent 网关，Bearer WEREAD_API_KEY）。优先项 #122 ─────────────────

@method("skillhub.weread_query")
def _(rid, params: dict) -> dict:
    """微信读书官方网关查询：api_name 指定接口（如 /store/search、/shelf/sync），业务参数平铺。"""
    import urllib.request

    p = params or {}
    api_name = (p.get("api_name") or "").strip()
    if not api_name:
        return _err(rid, _ERR_HUB + 13, "请提供 api_name（如 /store/search、/shelf/sync）")
    key = (p.get("key") or "").strip() or ((_read_state().get("config") or {}).get("weread") or {}).get("weread_api_key", "")
    if not key:
        return _err(rid, _ERR_HUB + 14, "请先启用微信读书并填入 API Key（wrk-…）")

    body = {"api_name": api_name, "skill_version": _WEREAD_VERSION}
    extra = p.get("body") if isinstance(p.get("body"), dict) else {}
    body.update(extra)
    try:
        req = urllib.request.Request(
            _WEREAD_GATEWAY, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "User-Agent": "OkAgent/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 (固定微信读书官方网关)
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.weread_query 失败")
        return _err(rid, _ERR_HUB + 15, f"查询失败：{' '.join(str(e).split())[:160]}")
    if isinstance(data, dict) and data.get("errcode") not in (None, 0):
        return _err(rid, _ERR_HUB + 16, f"微信读书返回错误：{data.get('errmsg') or data.get('errcode')}")
    return _ok(rid, {"api_name": api_name, "data": data})


# ── 飞书：真接入（复用本机已接飞书网关的 bot 凭据 FEISHU_APP_ID/SECRET）。优先项 #124 ──────────────
# 凭据由产品代码在运行时经 get_env_value 读取（环境 → ~/.okagent/.env），仅进程内使用，不写日志、不回显。
# REST 调用与网关的 websocket 长连接互不冲突（一个收事件、一个主动调 API）。

_FEISHU_BASE = {"feishu": "https://open.feishu.cn", "lark": "https://open.larksuite.com"}
_feishu_token_cache = {"token": "", "expire_at": 0.0, "app_id": ""}


def _feishu_creds():
    """复用本机飞书 bot 凭据：FEISHU_APP_ID/FEISHU_APP_SECRET（环境或 .env），config.yaml 渠道 extra 兜底。"""
    app_id = app_secret = domain = ""
    try:
        from hermes_cli.config import get_env_value

        app_id = (get_env_value("FEISHU_APP_ID") or "").strip()
        app_secret = (get_env_value("FEISHU_APP_SECRET") or "").strip()
        domain = (get_env_value("FEISHU_DOMAIN") or "").strip().lower()
    except Exception:  # noqa: BLE001
        pass
    if not app_id or not app_secret:
        try:
            from hermes_cli.config import load_config

            extra = (load_config().get("platforms") or {}).get("feishu") or {}
            app_id = app_id or str(extra.get("app_id") or "").strip()
            app_secret = app_secret or str(extra.get("app_secret") or "").strip()
            domain = domain or str(extra.get("domain") or "").strip().lower()
        except Exception:  # noqa: BLE001
            pass
    return app_id, app_secret, (domain or "feishu")


def _feishu_base(domain: str) -> str:
    return _FEISHU_BASE.get(domain, _FEISHU_BASE["feishu"])


def _feishu_token() -> tuple:
    """取（并按 expire 缓存）tenant_access_token，返回 (token, domain)。"""
    import urllib.request

    app_id, app_secret, domain = _feishu_creds()
    if not app_id or not app_secret:
        raise RuntimeError("未找到飞书 bot 凭据，请先在「消息平台」完成飞书接入")
    now = time.time()
    c = _feishu_token_cache
    if c["token"] and c["app_id"] == app_id and c["expire_at"] - 60 > now:
        return c["token"], domain
    url = f"{_feishu_base(domain)}/open-apis/auth/v3/tenant_access_token/internal"
    data = json.dumps({"app_id": app_id, "app_secret": app_secret}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "OkAgent/1.0"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:  # noqa: S310 (固定飞书开放平台域名)
        res = json.loads(resp.read().decode("utf-8"))
    if res.get("code") not in (0, None) or not res.get("tenant_access_token"):
        raise RuntimeError(f"取飞书 token 失败：{res.get('msg') or res.get('code')}")
    c.update({"token": res["tenant_access_token"], "app_id": app_id,
              "expire_at": now + float(res.get("expire") or 7000)})
    return c["token"], domain


def _feishu_home_dm():
    """home 频道里配置的飞书私聊目标（Ok Agent 直接发给用户的 DM）。读 channel_directory.json。
    让「试一下」即便机器人没进任何群，也有一个可发送目标（用户自己的飞书私聊）。"""
    try:
        from hermes_constants import get_hermes_home

        p = get_hermes_home() / "channel_directory.json"
        if not p.is_file():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        items = ((d.get("platforms") or {}).get("feishu")) or []
        for it in items:
            cid = str(it.get("id") or "").strip()
            if cid and (it.get("type") == "dm" or cid.startswith("oc_")):
                return {"chat_id": cid, "name": "📩 我（飞书私聊）",
                        "description": "Ok Agent 直接发给你的飞书私聊", "is_dm": True}
    except Exception:  # noqa: BLE001
        pass
    return None


def _feishu_api(http_method: str, path: str, token: str, domain: str, body=None) -> dict:
    import urllib.request

    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{_feishu_base(domain)}{path}", data=data, method=http_method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "OkAgent/1.0"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:  # noqa: S310 (固定飞书开放平台域名)
        return json.loads(resp.read().decode("utf-8"))


@method("skillhub.feishu_query")
def _(rid, params: dict) -> dict:
    """飞书真接入：action=bot_info(验证机器人)/chats(机器人所在群)/send(发群消息)。复用本机飞书 bot 凭据。"""
    p = params or {}
    action = (p.get("action") or "bot_info").strip()
    try:
        token, domain = _feishu_token()
        if action == "bot_info":
            res = _feishu_api("GET", "/open-apis/bot/v3/info", token, domain)
            if res.get("code") not in (0, None):
                return _err(rid, _ERR_HUB + 17, f"飞书返回错误：{res.get('msg') or res.get('code')}")
            b = res.get("bot") or {}
            return _ok(rid, {"action": "bot_info", "bot": {
                "app_name": b.get("app_name"), "avatar_url": b.get("avatar_url"),
                "open_id": b.get("open_id"), "activate_status": b.get("activate_status")}})
        if action == "chats":
            res = _feishu_api("GET", "/open-apis/im/v1/chats?page_size=20", token, domain)
            if res.get("code") not in (0, None):
                return _err(rid, _ERR_HUB + 18, f"飞书返回错误：{res.get('msg') or res.get('code')}")
            items = ((res.get("data") or {}).get("items")) or []
            chats = [{"chat_id": x.get("chat_id"), "name": x.get("name") or "（未命名群）",
                      "description": x.get("description") or ""} for x in items]
            dm = _feishu_home_dm()  # 把用户的飞书私聊作为首选目标置顶（即便无群也能发）
            if dm:
                chats.insert(0, dm)
            return _ok(rid, {"action": "chats", "chats": chats})
        if action == "send":
            chat_id = (p.get("chat_id") or "").strip()
            text = (p.get("text") or "").strip()
            if not chat_id:
                return _err(rid, _ERR_HUB + 19, "请提供 chat_id（先用 chats 列出机器人所在群）")
            if not text:
                return _err(rid, _ERR_HUB + 20, "请提供要发送的文本")
            body = {"receive_id": chat_id, "msg_type": "text",
                    "content": json.dumps({"text": text}, ensure_ascii=False)}
            res = _feishu_api("POST", "/open-apis/im/v1/messages?receive_id_type=chat_id", token, domain, body)
            if res.get("code") not in (0, None):
                return _err(rid, _ERR_HUB + 21, f"飞书发送失败：{res.get('msg') or res.get('code')}")
            mid = ((res.get("data") or {}).get("message_id")) or ""
            return _ok(rid, {"action": "send", "message_id": mid, "chat_id": chat_id})
        return _err(rid, _ERR_HUB + 22, f"未知 action：{action}（支持 bot_info/chats/send）")
    except Exception as e:  # noqa: BLE001
        logger.exception("skillhub.feishu_query 失败")
        return _err(rid, _ERR_HUB + 23, f"飞书查询失败：{' '.join(str(e).split())[:180]}")
