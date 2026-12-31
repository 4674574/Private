#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""news_sources.py — 扩展信源、并发抓取、关键词筛选与跨天去重

设计目标：
  1. 覆盖 AI / 就业 / 经济 / 政策 + 中英文 + 怀化衡阳本地（有则优先）
  2. 只使用免费公开、无需登录的站点；全部实测可直连
  3. 并发抓取，先筛出 8-10 条再抓正文，控制总耗时以配合 08:00 准点
  4. 关注词加权、排除词过滤、跨天去重、宁缺毋滥
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from news_fetcher import (
    HEADERS,
    _is_noise,
    _is_similar_title,
    _title_fingerprint,
    deduplicate,
    deduplicate_across_sections,
)

logger = logging.getLogger(__name__)

CN_TZ = timezone(timedelta(hours=8))

# 部分站点（如量子位）对复杂请求头敏感，简化请求头更稳
GENERIC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 Chrome/122 Safari/537.36",
}

# ------------------------------------------------------------
#  扩展信源定义：key -> (显示名, 首页, 链接正则, 语言)
#  链接正则用于从首页 <a> 中挑出真正的文章链接，避免抓到导航/广告
# ------------------------------------------------------------
SOURCE_SPECS: Dict[str, tuple] = {
    # AI / 科技
    "qbitai":    ("量子位",       "https://www.qbitai.com/",        r"/\d{4}/\d{2}/\d+\.html", "zh"),
    # 经济 / 财经
    "21jingji":  ("21世纪经济报道", "https://www.21jingji.com/",      r"/article/\d{8}/", "zh"),
    "nbd":       ("每日经济新闻",  "https://www.nbd.com.cn/",        r"/articles/\d{4}-\d{2}-\d{2}/\d+\.html", "zh"),
    "jiemian":   ("界面新闻",     "https://www.jiemian.com/",       r"/article/\d+\.html", "zh"),
    "bjnews":    ("新京报",       "https://www.bjnews.com.cn/",     r"/detail/\d+\.html", "zh"),
    # 政策 / 就业 / 宏观
    "gov":       ("中国政府网",   "https://www.gov.cn/",            r"/\d{6}/content_\d+\.htm", "zh"),
    "ndrc":      ("国家发改委",   "https://www.ndrc.gov.cn/",       r"/\d{6}/t\d{8}_\d+\.html", "zh"),
    "cac":       ("国家网信办",   "https://www.cac.gov.cn/",        r"/\d{4}-\d{2}/\d{2}/c_\d+\.htm", "zh"),
    "miit":      ("工信部",       "https://www.miit.gov.cn/",       r"/art/\d{4}/art_[a-z0-9]+\.html", "zh"),
    # 本地：怀化 / 衡阳（有则优先，不占固定名额）
    "hh_rednet": ("红网怀化",     "https://hh.rednet.cn/",          r"hh\.rednet\.cn/(content|nograb)/\d+/\d+/\d+\.html", "zh"),
    "hy_rednet": ("红网衡阳",     "https://hy.rednet.cn/",          r"hy\.rednet\.cn/content/646\d+/\d+/\d+\.html", "zh"),
    "0745news":  ("怀化新闻网",   "https://www.0745news.cn/",       r"/\d{4}-\d{2}-\d{2}/\d+\.html", "zh"),
    # 英文（保留英文标题，中文速览与详解）
    "chinadaily": ("China Daily", "https://www.chinadaily.com.cn/", r"/a/\d{6}/\d{2}/WS[a-z0-9]+\.html", "en"),
}

# 展示分组：把同源 key 归拢成清爽的邮件板块
GROUP_MAP: Dict[str, str] = {
    "baidu": "hot",
    "thepaper": "policy", "chinanews": "policy", "thepaper_world": "policy",
    "gov": "policy", "ndrc": "policy", "cac": "policy", "miit": "policy",
    "qbitai": "ai",
    "21jingji": "economy", "nbd": "economy", "jiemian": "economy", "bjnews": "economy",
    "hh_rednet": "local", "hy_rednet": "local", "0745news": "local",
    "chinadaily": "english",
}

# 展示分组与展示顺序
SECTION_PRIORITY = [
    "ai", "economy", "policy", "local", "english", "hot",
]

# 源优先级：本地源优先保留，再按主题权重
SOURCE_PRIORITY = [
    "hh_rednet", "hy_rednet", "0745news",
    "qbitai", "21jingji", "nbd", "jiemian", "bjnews",
    "gov", "ndrc", "cac", "miit", "thepaper", "chinanews", "thepaper_world",
    "chinadaily", "baidu",
]

# 关注词加权
FOCUS_KEYWORDS = [
    "AI", "人工智能", "大模型", "算力", "芯片", "机器人", "数字化",
    "就业", "招聘", "失业", "用工", "工资", "收入", "社保", "人社", "毕业生",
    "经济", "GDP", "通胀", "外贸", "消费", "投资", "产业", "企业", "市场",
    "政策", "国务院", "发改委", "工信部", "网信办", "统计局", "改革", "规划",
]
LOCAL_KEYWORDS = ["怀化", "衡阳", "湖南", "五溪", "雁城", "湘"]
EXCLUDE_KEYWORDS = [
    "明星", "八卦", "绯闻", "恋情", "塌房", "出轨", "离婚", "综艺",
    "娱乐圈", "粉丝", "选秀", "爱豆", "网红打卡", "明星同款",
]

# 每日总量上限（宁缺毋滥，不硬凑）
DAILY_LIMIT = 10
GROUP_QUOTA = {
    "ai": 2,        # AI / 科技
    "economy": 3,   # 经济与财经
    "policy": 2,    # 政策与就业
    "local": 2,     # 本地（有则优先，没有就不占名额）
    "english": 1,   # 英文视角
    "hot": 1,       # 热搜速览
}


def _url_date(url: str) -> date | None:
    """从 URL 里提取日期（支持 YYYYMMDD / YYYY-MM-DD / YYYY/MM/DD）。"""
    m = re.search(r"(20\d{2})[-/]?(\d{2})[-/]?(\d{2})", url)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def fetch_generic(
    key: str, timeout: int = 15, retry: int = 2, limit: int = 20,
    max_age_days: int = 3,
) -> List[Dict[str, str]]:
    """从指定站点的首页提取当天新闻链接。"""
    name, url, pattern, _lang = SOURCE_SPECS[key]
    resp = None
    for attempt in range(retry + 1):
        try:
            resp = requests.get(url, headers=GENERIC_HEADERS, timeout=timeout)
            resp.raise_for_status()
            break
        except requests.RequestException as exc:
            if attempt < retry:
                logger.debug("%s 请求重试 %d/%d: %s", name, attempt + 1, retry, exc)
            else:
                logger.warning("%s 请求失败: %s", name, exc)
    if resp is None:
        return []

    try:
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s 解析失败: %s", name, exc)
        return []

    today = datetime.now(CN_TZ).date()
    results: List[Dict[str, str]] = []
    seen: set[str] = set()
    pat = re.compile(pattern)

    for a in soup.find_all("a", href=True):
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        # 去掉常见栏目/时间后缀（如「焦点 ... 投资 30分钟前」）
        title = re.sub(r"^(焦点|视频|直播|快讯|独家|深度|热评)\s+", "", title)
        title = re.sub(r"\s+(投资|时政|财经|科技|国际|社会|观察|\d+分钟前|\d+小时前)$", "", title).strip()
        if not title or len(title) < 10 or len(title) > 110 or _is_noise(title):
            continue
        link = urljoin(url, a["href"])
        if not link.startswith("http") or not pat.search(link):
            continue
        # URL 带日期时只保留近几天的，避免首页混入旧闻
        d = _url_date(link)
        if d and (today - d).days > max_age_days:
            continue
        if title in seen:
            continue
        seen.add(title)
        results.append({
            "title": title,
            "url": link,
            "source": name,
            "time": d.strftime("%m-%d") if d else "",
            "section": key,
            "lang": "en" if name == "China Daily" else "zh",
        })
        if len(results) >= limit:
            break
    return results


# 默认启用的全部信源（本地有则优先、不占固定名额）
DEFAULT_SOURCES = [
    "hh_rednet", "hy_rednet", "0745news",
    "qbitai", "21jingji", "nbd", "jiemian", "bjnews",
    "gov", "ndrc", "cac", "miit",
    "thepaper", "chinanews", "thepaper_world", "chinadaily", "baidu",
]


def fetch_all_concurrent(
    sources: List[str] | None = None,
    timeout: int = 15,
    retry: int = 2,
    per_source_limit: int = 20,
    max_workers: int = 8,
) -> Dict[str, List[Dict[str, str]]]:
    """并发抓取原有 4 源 + 扩展源，单源失败不影响其他源。"""
    from news_fetcher import SOURCE_REGISTRY, fetch_all as fetch_legacy

    sources = sources or DEFAULT_SOURCES
    legacy = [s for s in sources if s in SOURCE_REGISTRY]
    extra = [s for s in sources if s in SOURCE_SPECS]
    result: Dict[str, List[Dict[str, str]]] = {}

    if legacy:
        result.update(fetch_legacy(
            sources=legacy, timeout=timeout, retry=retry,
            per_source_limit=per_source_limit,
        ))

    if extra:
        def _run(key: str):
            try:
                return key, fetch_generic(key, timeout, retry, per_source_limit)
            except Exception as exc:  # noqa: BLE001
                logger.error("数据源 %s 抓取异常: %s", key, exc)
                return key, []

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            for key, items in pool.map(_run, extra):
                logger.info("  %s 获取到 %d 条", key, len(items))
                result[key] = items

    return result


def _hit_any(text: str, keywords: List[str]) -> List[str]:
    low = text.lower()
    return [k for k in keywords if k.lower() in low]


def score_item(item: Dict[str, str]) -> int:
    """关注词加权评分；本地、英文、政策/经济/AI 主题加分。"""
    title = item.get("title", "")
    key = item.get("section", "")
    score = 0
    score += 2 * min(len(_hit_any(title, FOCUS_KEYWORDS)), 3)
    local_hits = _hit_any(title, LOCAL_KEYWORDS)
    if key in ("hh_rednet", "hy_rednet", "0745news") or local_hits:
        score += 5
    if item.get("lang") == "en":
        score += 2
    if key == "qbitai":
        score += 2
    return score


def load_recent_titles(data_dir: Path, days: int = 2) -> List[str]:
    """读取最近 N 天存档中的标题指纹，用于跨天去重。"""
    fingerprints: List[str] = []
    today = datetime.now(CN_TZ).date()
    for offset in range(1, days + 1):
        p = data_dir / f"news-{(today - timedelta(days=offset)).strftime('%Y-%m-%d')}.json"
        if not p.exists():
            continue
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            sections = payload.get("sections") or {}
            for items in sections.values():
                for it in items:
                    fp = _title_fingerprint(it.get("title", ""))
                    if fp:
                        fingerprints.append(fp)
        except Exception as exc:  # noqa: BLE001
            logger.debug("读取历史存档失败 %s: %s", p, exc)
    return fingerprints


def select_candidates(
    sections: Dict[str, List[Dict[str, str]]],
    recent_titles: List[str] | None = None,
    limit: int = DAILY_LIMIT,
    group_quota: Dict[str, int] | None = None,
) -> Dict[str, List[Dict[str, str]]]:
    """
    排除词过滤 → 跨天去重 → 关注词加权 → 按分组配额挑选，宁缺毋滥。
    返回的 dict 以展示分组（GROUP_MAP 的值）为 key。
    """
    quota = group_quota or GROUP_QUOTA
    recent = list(recent_titles or [])
    seen: List[str] = []
    candidates: List[Dict[str, str]] = []

    # 先按源优先级拉平
    ordered = [k for k in SOURCE_PRIORITY if k in sections]
    ordered += [k for k in sections if k not in ordered]
    for key in ordered:
        for it in sections.get(key, []):
            title = it.get("title", "")
            if _hit_any(title, EXCLUDE_KEYWORDS):
                continue
            fp = _title_fingerprint(title)
            if not fp or _is_similar_title(fp, seen) or _is_similar_title(fp, recent):
                continue
            seen.append(fp)
            it["group"] = GROUP_MAP.get(key, "policy")
            it["score"] = score_item(it)
            candidates.append(it)

    # 每组按分数降序（同分保持原顺序），再按配额取
    picked: Dict[str, List[Dict[str, str]]] = {}
    for group in SECTION_PRIORITY:
        pool = [c for c in candidates if c["group"] == group]
        pool.sort(key=lambda x: x["score"], reverse=True)
        picked[group] = pool[:quota.get(group, 1)]

    # 总量控制：按分数从高到低保留，同时尽量保留英文与本地
    flat = [it for items in picked.values() for it in items]
    if len(flat) <= limit:
        return {g: v for g, v in picked.items() if v}

    # 保底：英文与本地各至少留 1 条（若存在）
    protected = []
    for group in ("english", "local"):
        if picked.get(group):
            protected.append(picked[group][0])
    protected_urls = {it["url"] for it in protected}
    rest = [it for it in flat if it["url"] not in protected_urls]
    rest.sort(key=lambda x: x["score"], reverse=True)
    final = protected + rest[: max(0, limit - len(protected))]

    out: Dict[str, List[Dict[str, str]]] = {}
    for it in final:
        out.setdefault(it["group"], []).append(it)
    return {g: out[g] for g in SECTION_PRIORITY if g in out}


def fetch_bodies_concurrent(
    items: List[Dict[str, str]], retry_search: bool = True,
    timeout: int = 12, max_workers: int = 5,
) -> int:
    """并发抓正文（只针对最终入选的 8-10 条），返回成功条数。"""
    from news_body import fetch_body

    def _one(it: Dict[str, str]) -> bool:
        try:
            body = fetch_body(it.get("url", ""), it.get("section", ""), timeout)
        except Exception:  # noqa: BLE001
            body = ""
        if not body and retry_search:
            try:
                from news_search import find_article
                new_url = find_article(it.get("title", ""), timeout)
                if new_url:
                    body = fetch_body(new_url, "", timeout)
                    if body:
                        it["found_url"] = new_url
            except Exception:  # noqa: BLE001
                pass
        it["body"] = body
        return bool(body)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        return sum(1 for ok in pool.map(_one, items) if ok)


def deduplicate_sections(sections: Dict[str, List[Dict[str, str]]]) -> Dict[str, List[Dict[str, str]]]:
    """组内 + 全局去重（沿用 news_fetcher 的指纹逻辑）。"""
    step1 = {k: deduplicate(v) for k, v in sections.items()}
    return deduplicate_across_sections(step1, priority=SOURCE_PRIORITY)


# ------------------------------------------------------------
#  时效闸门：本地站/首页链接常不带日期，靠正文开头的发稿日期识别旧闻
# ------------------------------------------------------------
_BODY_DATE = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_OLD_YEAR = re.compile(r"(20\d{2})\s*年")
FRESH_SIGNALS = ("今年", "近日", "日前", "今天", "昨日", "本周", "最新",
                 "截至目前", "两会期间", "近年来", "当前")


def infer_publish_date(item: Dict[str, str]) -> date | None:
    """从 URL 或正文开头推断发稿日期；推断不出返回 None。"""
    today = datetime.now(CN_TZ).date()
    d = _url_date(item.get("url", ""))
    if d:
        return d
    head = (item.get("body") or "")[:220]
    m = _BODY_DATE.search(head)
    if m:
        year = int(m.group(1)) if m.group(1) else today.year
        try:
            d = date(year, int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        # 只写「X月X日」时，若算出来在未来，说明是去年的稿子
        if d > today + timedelta(days=1):
            try:
                d = date(year - 1, d.month, d.day)
            except ValueError:
                return None
        return d
    return None


def within_days(item: Dict[str, str], max_age_days: int = 3) -> bool:
    """判断一条新闻是否在时效窗口内（默认 3 天），用于剔除首页混入的旧闻。"""
    today = datetime.now(CN_TZ).date()
    d = infer_publish_date(item)
    if d:
        age = (today - d).days
        return -1 <= age <= max_age_days
    # 没有明确月日时，只在开头出现明显旧年份（早于去年）且无时效词时判旧
    head = (item.get("body") or "")[:300]
    if not any(s in head for s in FRESH_SIGNALS):
        for m in _OLD_YEAR.finditer(head):
            if int(m.group(1)) <= today.year - 2:
                return False
    return True
