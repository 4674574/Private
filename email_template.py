#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
email_template.py — HTML 邮件模板生成（详解版）

把抓取到的新闻渲染成一份兼容主流邮箱客户端（QQ邮箱 / 网易 / Gmail / Outlook）
的 HTML 邮件。全部使用内联样式 + 表格布局，不使用外部 CSS 与 JavaScript。

内容格式：每天 8-10 条，每条一句话速览 + 150-250 字说明（含事实与犀利点评）
          AI 失败时保留原文摘录；英文新闻保留英文标题、中文讲解
"""

from __future__ import annotations

import html
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from news_digest import brief_title  # noqa: E402
from news_body import _is_meta_line, _merge_fragments, _trim_tail_noise  # noqa: E402

# 展示分组配色与图标：分组 -> (显示名, 副标题, 主色, emoji)
SECTION_STYLE: Dict[str, tuple] = {
    "ai":      ("AI 与科技",   "模型、算力与产业",   "#6A1B9A", "🤖"),
    "economy": ("经济与财经",  "钱、产业与生意",     "#1565C0", "💹"),
    "policy":  ("政策与就业",  "影响饭碗与钱包",     "#C62828", "📰"),
    "local":   ("本地 · 怀化/衡阳", "身边的人和事",   "#00838F", "📍"),
    "english": ("英文视角",    "保留英文原标题",     "#2E7D32", "🌐"),
    "hot":     ("热搜速览",    "已过滤娱乐八卦",     "#E8443A", "🔥"),
    "default": ("更多资讯",    "",                   "#546E7A", "📌"),
}

# 每组上限（合计 10，宁缺毋滥，不硬凑）
SECTION_QUOTA: Dict[str, int] = {
    "ai": 2,
    "economy": 3,
    "policy": 2,
    "local": 2,
    "english": 1,
    "hot": 1,
}
DAILY_LIMIT = 10

WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
CN_TZ = timezone(timedelta(hours=8))


def _esc(text: str) -> str:
    """HTML 转义，防止标题中的特殊字符破坏排版。"""
    return html.escape(str(text or ""), quote=True)


def _clean_body(body: str, title: str = "") -> str:
    """对正文再做一次清洗（兼容旧缓存里的脏正文），合并成干净段落。"""
    body = (body or "").strip()
    if not body:
        return ""
    body = _trim_tail_noise(body)
    lines = [line.strip() for line in body.split("\n")
             if line.strip() and not _is_meta_line(line.strip(), title)]
    return _merge_fragments(lines, title=title).strip()


def _excerpt(body: str, title: str = "", max_chars: int = 260) -> str:
    """从正文提炼干净摘录：最多 260 字，尽量在句末收住，不逐行铺开。"""
    clean = _clean_body(body, title)
    if not clean:
        return ""
    flat = "".join(clean.split("\n"))
    if len(flat) <= max_chars:
        return flat
    cut = flat[:max_chars]
    for mark in ["。", "！", "？", "…", ". "]:
        pos = cut.rfind(mark)
        if pos >= max_chars * 0.55:
            return cut[: pos + len(mark)].strip()
    return cut.rstrip("，、,；; ") + "…"


def _one_line(item: Dict[str, str], section_key: str = "") -> str:
    """速览用的一句话：AI 生成优先，其次正文首句，最后用标题兜底。"""
    dg = (item.get("ai_one_line") or "").strip()
    if dg:
        return dg
    clean = _clean_body(item.get("body", ""), item.get("title", ""))
    flat = "".join(clean.split("\n"))
    # 取第一句（最多 60 字），确保与标题对应，不再用关键词旧库串台
    m = re.search(r"^(.{12,65}?[。！？!?…])", flat)
    if m:
        return m.group(1).strip()
    if flat:
        return flat[:60].rstrip("，、,；; ") + "…"
    return brief_title(item.get("title", ""))


def _has_content(item: Dict[str, str]) -> bool:
    """这条新闻有没有值得展示的内容（AI 说明或原文）。"""
    return bool((item.get("ai_explain") or "").strip()
                or _clean_body(item.get("body", ""), item.get("title", "")))


def _render_card(idx: int, item: Dict[str, str], color: str,
                 section_key: str = "") -> str:
    """渲染单条新闻卡片（一句话要点 + AI 说明或原文摘录）。英文标题保留原样。"""
    title = _esc(item.get("title", ""))
    url = _esc(item.get("url", ""))
    source = _esc(item.get("source", ""))
    time_text = _esc(item.get("time", ""))

    # 序号徽章
    if idx <= 3:
        badge_bg, badge_color = color, "#FFFFFF"
    else:
        badge_bg, badge_color = "#ECEFF1", "#607D8B"

    # 正文区：优先用 AI 写的完整说明；AI 失败时用干净的原文摘录
    ai_explain = (item.get("ai_explain") or "").strip()
    raw_body = (item.get("body") or "").strip()
    excerpt = _excerpt(raw_body, item.get("title", "")) if not ai_explain else ""

    # 要点条只在 AI 成功时出现，绝不用旧要点库，避免与标题串台
    digest = (item.get("ai_one_line") or "").strip()
    if not digest and ai_explain:
        first = re.split(r"\|\||[。！？]", ai_explain, maxsplit=1)[0].strip()
        digest = (first[:60] + "…") if len(first) > 60 else first
    digest_html = ""
    if digest:
        digest_html = f'''
              <!-- 一句话要点 -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                     style="margin-bottom:13px;">
                <tr>
                  <td style="background:#EEF2FA;border-radius:9px;padding:9px 12px;
                             font-size:13px;line-height:1.7;color:#283593;
                             font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;">
                    <span style="display:inline-block;background:#283593;color:#ffffff;
                                 font-size:10.5px;font-weight:700;border-radius:5px;
                                 padding:1px 7px;margin-right:7px;">要点</span>{_esc(digest)}
                  </td>
                </tr>
              </table>'''

    read_more = (
        '<div style="margin-top:12px;padding-top:10px;border-top:1px dashed #E3E9F0;'
        'font-size:12.5px;">'
        f'<a href="{url}" target="_blank" style="color:#3949AB;text-decoration:none;">'
        '阅读完整报道 →</a></div>'
    )

    if ai_explain:
        # AI 说明用 || 分段
        parts = [p.strip() for p in ai_explain.split("||") if p.strip()]
        if len(parts) == 1:
            parts = [p.strip() for p in ai_explain.split("\n") if p.strip()]
        paras = "".join(
            f'<p style="margin:0 0 10px 0;font-size:13.5px;line-height:1.85;color:#2b3140;'
            f"font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;\">"
            f"{_esc(p)}</p>"
            for p in parts
        )
        blocks_html = (
            '<div style="margin-bottom:11px;font-size:11px;font-weight:700;'
            'color:#8b93a5;letter-spacing:.5px;">📖 新闻说明</div>'
            + paras + read_more
        )
    elif excerpt:
        blocks_html = (
            '<div style="margin-bottom:11px;font-size:11px;font-weight:700;'
            'color:#8b93a5;letter-spacing:.5px;">📄 原文摘录</div>'
            f'<p style="margin:0;font-size:13.5px;line-height:1.85;color:#2b3140;'
            f"font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;\">"
            f"{_esc(excerpt)}</p>"
            + read_more
        )
    else:
        blocks_html = read_more

    meta = " · ".join(p for p in (source, time_text) if p)

    return f'''
    <tr>
      <td style="padding:0 0 12px 0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="background:#FFFFFF;border-radius:14px;">
          <tr>
            <td style="padding:17px 18px 15px 18px;">

              <!-- 标题行 -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                     style="margin-bottom:13px;">
                <tr>
                  <td width="30" valign="top" style="padding-top:2px;">
                    <div style="width:23px;height:23px;line-height:23px;border-radius:12px;
                                background:{badge_bg};color:{badge_color};font-size:11.5px;
                                font-weight:700;text-align:center;
                                font-family:-apple-system,'Segoe UI',Arial,sans-serif;">{idx}</div>
                  </td>
                  <td valign="top">
                    <a href="{url}" target="_blank"
                       style="font-size:15.5px;line-height:1.55;color:#1f2430;font-weight:700;
                              text-decoration:none;display:block;
                              font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;">{title}</a>
                  </td>
                </tr>
              </table>

              {digest_html}

              <!-- 新闻说明 / 原文摘录 -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                {blocks_html}
              </table>

              <!-- 来源 -->
              <div style="margin-top:11px;padding-top:10px;border-top:1px solid #edf0f6;
                          font-size:11.5px;color:#8b93a5;
                          font-family:-apple-system,'Segoe UI','PingFang SC',Arial,sans-serif;">
                {meta}
              </div>

            </td>
          </tr>
        </table>
      </td>
    </tr>'''


def build_section_html(section_key: str, items: List[Dict[str, str]]) -> str:
    """渲染单个新闻板块。"""
    if not items:
        return ""

    name, sub, color, icon = SECTION_STYLE.get(section_key, SECTION_STYLE["default"])

    cards = "".join(
        _render_card(idx, item, color, section_key)
        for idx, item in enumerate(items, 1)
    )

    return f'''
    <tr>
      <td style="padding:22px 0 10px 0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          <tr>
            <td style="border-left:4px solid {color};padding-left:10px;">
              <span style="font-size:16px;font-weight:700;color:#1A237E;
                           font-family:-apple-system,'Segoe UI','PingFang SC',Arial,sans-serif;">
                {icon} {name}
              </span>
              <span style="font-size:11.5px;color:#8b93a5;margin-left:7px;
                           font-family:-apple-system,'Segoe UI','PingFang SC',Arial,sans-serif;">
                {sub}
              </span>
            </td>
            <td align="right" style="font-size:11.5px;color:#8b93a5;
                                     font-family:-apple-system,'Segoe UI','PingFang SC',Arial,sans-serif;">
              {len(items)} 条
            </td>
          </tr>
        </table>
      </td>
    </tr>
    <tr>
      <td>
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
          {cards}
        </table>
      </td>
    </tr>'''


def build_email_html(
    sections: Dict[str, List[Dict[str, str]]],
    max_items_per_section: int = 0,
) -> str:
    """
    生成完整邮件 HTML（每天 8-10 条：一句话速览 + AI 说明或原文摘录）。
    """
    today = datetime.now(CN_TZ)
    date_cn = f"{today.year}年{today.month}月{today.day}日"
    weekday = WEEKDAYS[today.weekday()]

    # 按配额挑选：配额是上限，抓不到就少发，不硬凑
    picked = {}
    for key, items in sections.items():
        quota = SECTION_QUOTA.get(key, 5)
        picked[key] = items[:quota]

    # 去掉空板块，避免出现空壳标题
    picked = {k: v for k, v in picked.items() if v}
    # 没有内容（既没 AI 说明也没原文）的条目一律不报
    picked = {k: [it for it in v if _has_content(it)] for k, v in picked.items()}
    picked = {k: v for k, v in picked.items() if v}

    total = sum(len(v) for v in picked.values())

    body_sections = "".join(
        build_section_html(key, items) for key, items in picked.items()
    )

    # 要点速览：每条一行，扫读用（邮件用表格行，兼容性最好）
    brief_rows = []
    for key, items in picked.items():
        for item in items:
            dg = _one_line(item, key)
            brief_rows.append(f'''
                    <tr>
                      <td valign="top" width="18" style="font-size:12.5px;line-height:1.8;
                                 color:#8b93a5;font-weight:700;padding:4px 0;">&bull;</td>
                      <td style="font-size:12.5px;line-height:1.8;color:#1f2430;padding:4px 0;">
                        {_esc(dg)}
                      </td>
                    </tr>''')
    brief_rows = "".join(brief_rows)

    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>每日新闻 · {date_cn}</title>
</head>
<body style="margin:0;padding:0;background:#EEF2F6;
             font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background:#EEF2F6;padding:22px 12px;">
  <tr>
    <td align="center">

      <table role="presentation" width="660" cellpadding="0" cellspacing="0" border="0"
             style="width:100%;max-width:660px;">

        <!-- 报头 -->
        <tr>
          <td style="border-radius:14px 14px 0 0;
                     background:linear-gradient(135deg,#1A237E 0%,#283593 55%,#3949AB 100%);
                     padding:30px 26px 24px 26px;">
            <div style="font-size:11px;letter-spacing:3px;color:#9FA8DA;font-weight:600;">
              DAILY NEWS
            </div>
            <div style="font-size:26px;font-weight:800;color:#FFFFFF;margin-top:9px;">
              每日新闻
            </div>
            <div style="font-size:13.5px;color:#C5CAE9;margin-top:9px;">
              {date_cn} &nbsp;·&nbsp; {weekday}
            </div>
            <table role="presentation" cellpadding="0" cellspacing="0" border="0"
                   style="margin-top:17px;">
              <tr>
                <td style="background:rgba(255,255,255,0.16);border-radius:20px;
                           padding:6px 15px;font-size:12.5px;color:#FFFFFF;font-weight:600;">
                  今日 {total} 条 · 一句话速览 + 完整说明
                </td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- 要点速览 -->
        <tr>
          <td style="background:#F7F9FC;padding:16px 15px 6px 15px;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                   style="background:#FFFFFF;border-radius:14px;">
              <tr>
                <td style="padding:17px 18px 14px 18px;">
                  <div style="font-size:15px;font-weight:700;color:#283593;margin-bottom:10px;">
                    📌 要点速览（{total} 条）
                  </div>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                    {brief_rows}
                  </table>
                </td>
              </tr>
            </table>
          </td>
        </tr>

        <!-- 正文卡片 -->
        <tr>
          <td style="background:#F7F9FC;padding:10px 15px 14px 15px;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
              {body_sections}
            </table>
          </td>
        </tr>

      </table>

    </td>
  </tr>
</table>

</body>
</html>'''


def build_email_text(
    sections: Dict[str, List[Dict[str, str]]],
    max_items_per_section: int = 0,
) -> str:
    """生成纯文本版本（供不支持 HTML 的邮箱客户端使用）。"""
    today = datetime.now(CN_TZ)
    lines = [
        "每日新闻",
        f"{today.year}年{today.month}月{today.day}日",
        "=" * 56,
        "",
    ]

    # 要点速览
    lines.append("📌 要点速览")
    lines.append("-" * 56)
    n = 0
    for key, items in sections.items():
        for item in items[:SECTION_QUOTA.get(key, 5)]:
            n += 1
            lines.append(f"{n}. {_one_line(item, key)}")
    lines.append("")

    for key, items in sections.items():
        name, sub, _color, icon = SECTION_STYLE.get(key, SECTION_STYLE["default"])
        items = [it for it in items[:SECTION_QUOTA.get(key, 5)] if _has_content(it)]
        if not items:
            continue
        lines.append(f"{icon} {name}（{sub}）")
        lines.append("-" * 56)
        for idx, item in enumerate(items, 1):
            lines.append(f"{idx}. {item.get('title', '')}")

            ai_explain = (item.get("ai_explain") or "").strip()
            body = (item.get("body") or "").strip()

            if ai_explain:
                lines.append("   【新闻说明】")
                for p in ai_explain.replace("\n", "||").split("||"):
                    if p.strip():
                        lines.append(f"     {p.strip()}")
            else:
                ex = _excerpt(body, item.get("title", ""))
                if ex:
                    lines.append("   【原文摘录】")
                    lines.append(f"     {ex}")

            lines.append(f"   链接：{item.get('url', '')}")
            lines.append("")
        lines.append("")

    lines.append("=" * 56)
    return "\n".join(lines)


if __name__ == "__main__":
    import logging

    from news_sources import (
        deduplicate_sections, fetch_all_concurrent, load_recent_titles,
        select_candidates,
    )

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raw = fetch_all_concurrent()
    data = select_candidates(deduplicate_sections(raw),
                             recent_titles=load_recent_titles(Path("./data")))
    html_out = build_email_html(data)
    Path("preview.html").write_text(html_out, encoding="utf-8")
    total = sum(len(v) for v in data.values())
    print(f"\n预览已生成: preview.html（{total} 条）")
