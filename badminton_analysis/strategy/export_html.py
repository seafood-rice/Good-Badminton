"""The strategy report as one standalone HTML document, for viewing and printing to A4 PDF.

``render_html(doc, lang=...)`` turns a stored ``strategy_report.json`` document into the "Game Plan
First" export: four A4 parts told as a story (01 the match, 02 how you played, 03 your opponent,
04 what to do next match, closing with the report integrity panel). Both languages are in the
file; a toolbar switches EN / 中文, prints (the browser's Save as PDF gives the PDF) and saves the
HTML. Fonts and the Kestrel mark are embedded, so the file works offline and loads nothing.

Rules the export keeps (owner, 2026-12-09):
- no model name and no fact-id citations are shown; the measured-fact count is shown instead;
- the training plan is left out; the game plan's own training focus stays;
- a number from a fact with ``validated: false`` carries an EST tag, and so does a claim that
  cites one.

Every value comes from the document: report text is HTML-escaped, numbers are read from facts,
and a tile, chart or card whose data is missing is left out rather than shown empty. Total: any
document shape renders without raising.
"""
import base64
import datetime
import html
import json
import math
import re
from pathlib import Path

from .shots import judged_rate, pct as _rate_pct
from .report import _caveat_text, _fmt_result, _num, _word

_LANGS = ("en", "zh")
_FONT_DIR = Path(__file__).resolve().parents[2] / "static" / "fonts"
_FONTS = (  # (family, style, weight, file, format)
    ("Space Grotesk", "normal", "400 700", "SpaceGrotesk-Variable.woff2", "woff2"),
    ("Instrument Serif", "normal", "400", "InstrumentSerif-Regular.woff2", "woff2"),
    ("Instrument Serif", "italic", "400", "InstrumentSerif-Italic.woff2", "woff2"),
    ("IBM Plex Mono", "normal", "400", "IBMPlexMono-400.ttf", "truetype"),
    ("IBM Plex Mono", "normal", "600", "IBMPlexMono-600.ttf", "truetype"),
)
_MARK = ("data:image/svg+xml;base64," + base64.b64encode(
    b'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">'
    b'<rect width="24" height="24" rx="6" fill="#FF5A36"/></svg>').decode("ascii"))
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_T = {
    "title": ("Match Strategy Report", "比赛策略报告"),
    "conf.high": ("High confidence", "可信度高"),
    "conf.medium": ("Medium confidence", "可信度中"),
    "conf.low": ("Low confidence", "可信度低"),
    "generated": ("Generated {date}", "生成于 {date}"),
    "facts_n": ("{n} measured facts", "{n} 项实测数据"),
    "checked": ("Every insight checked against the match measurements",
                "每条结论均已与比赛实测数据核对"),
    "singles": ("Singles", "单打"), "doubles": ("Doubles", "双打"),
    "vs": ("vs", "对"),
    "won": ("You won {score}", "你以 {score} 获胜"),
    "lost": ("You lost {score}", "你以 {score} 落败"),
    "ch1": ("The match", "比赛回顾"), "ch2": ("How you played", "你的表现"),
    "ch3": ("Your opponent", "对手分析"),
    "summary": ("Summary", "总结"), "key": ("Key numbers", "关键数据"),
    "profile": ("Match profile", "比赛概况"), "your_game": ("Your game", "你的打法"),
    "shot_mix": ("Shot mix", "攻防比例"), "groups": ("Stroke groups", "击球类型"),
    "shot_selection": ("Shot selection", "球路选择"),
    "movement": ("Movement · court zone time share", "移动 · 场区时间占比"),
    "patterns": ("Patterns", "战术模式"), "strengths": ("Strengths", "优势"),
    "weaknesses": ("Weaknesses", "不足"), "scouting": ("Scouting the opponent", "对手分析"),
    "tactics": ("Rally tactics", "回合战术"), "eff": ("Stroke effectiveness", "击球效果"),
    "openings": ("Openings (first three shots)", "开局（前三拍）"),
    "caveats": ("Caveats", "说明与限制"),
    "plan_kicker": ("04 · What to do next match", "04 · 下一场怎么打"),
    "plan": ("Game plan", "比赛计划"),
    "plan_note": ("Built from what the video showed in parts 01–03: the match, how you played "
                  "and your opponent.", "依据第 01–03 部分的视频分析：比赛概况、你的表现与对手特点。"),
    "why": ("Why", "为什么"), "cue": ("Cue", "提示"), "training": ("Training focus", "训练重点"),
    "integrity": ("Report integrity", "报告可信度"),
    "integrity_n": ("Measured facts", "项实测数据"),
    "integrity_head": ("Built on {n} measured facts", "基于 {n} 项实测数据"),
    "integrity_body": (
        "Every insight in this report comes from measurements taken directly from the match "
        "video: player movement, court coverage, shot selection and rally length. Each statement "
        "is checked against those measurements before the report is issued, and anything the "
        "video cannot support is left out or clearly marked as an estimate.",
        "本报告的每一条结论都来自比赛录像的直接测量：球员移动、场地覆盖、击球选择与回合长度。报告发布前，"
        "每一条陈述都会与这些测量数据逐一核对；录像无法支撑的内容不会写入，或会明确标注为估算。"),
    "pt1": ("Measured from video", "源自录像测量"),
    "pt1d": ("Tracked frame by frame from the match footage.", "逐帧追踪比赛录像所得。"),
    "pt2": ("Checked before issue", "发布前核对"),
    "pt2d": ("Each statement is matched to the numbers behind it.", "每条陈述都与其背后的数据对应。"),
    "pt3": ("Estimates clearly marked", "估算明确标注"),
    "pt3d": ("Anything not yet confirmed carries an EST tag.", "尚未确认的数值均带 EST 标记。"),
    "pt4": ("Limits stated openly", "限制公开说明"),
    "pt4d": ("What the video could not show is listed under Caveats.",
             "录像无法呈现的内容列于“说明与限制”。"),
    "footer": ("Kestrel · Match Strategy Report", "Kestrel · 比赛策略报告"),
    "part": ("Part {i} of 4 · generated {date}", "第 {i} / 4 部分 · 生成于 {date}"),
    "built": ("Built on {n} measured facts", "基于 {n} 项实测数据"),
    "measured_only": ("Measured numbers only", "仅列出测量数据"),
    "est_title": ("Estimated, not yet validated on this footage", "估算值，尚未在本场录像上验证"),
    "print": ("Print / Save as PDF", "打印 / 存为 PDF"), "save": ("Download HTML", "下载 HTML"),
    "you": ("You", "你"), "opp": ("Opponent", "对手"),
    "atk": ("attack", "进攻"), "neu": ("net play", "网前"), "def": ("defence", "防守"),
    "k.rally": ("Median rally", "回合中位时长"), "k.shots": ("{v} shots per rally", "每回合 {v} 拍"),
    "k.short": ("Short rallies", "短回合"), "k.short_c": ("≤5 shots", "不超过 5 拍"),
    "k.long_c": ("long {v}", "长回合 {v}"), "k.tempo": ("Tempo", "节奏"),
    "k.tempo_c": ("shots per second", "每秒击球数"), "k.def": ("Your defence", "你的防守占比"),
    "k.def_c": ("of non-serve strokes", "占非发球击球"), "k.dist": ("Distance (you)", "跑动距离（你）"),
    "k.dist_o": ("Distance (opponent)", "跑动距离（对手）"), "k.at": ("at {v} m/s", "均速 {v} m/s"),
    "k.rec": ("Recovery (you)", "回位时间（你）"), "k.rec_c": ("opponent {v} s", "对手 {v} 秒"),
    "k.tech": ("Technique index", "技术指数"), "k.weak": ("weak: {v}", "薄弱：{v}"),
    "k.odef": ("Defence share", "防守占比"), "k.oatk": ("attack {v}", "进攻 {v}"),
    "k.omid": ("Mid-zone time", "中场时间"), "net": ("NET", "球网"),
    "zone.front": ("front", "前场"), "zone.mid": ("mid", "中场"), "zone.rear": ("rear", "后场"),
    "lcr": ("Left / centre / right", "左 / 中 / 右"), "fmr": ("Front / mid / rear", "前 / 中 / 后"),
    "eff_cols": (("Stroke", "Eff.", "Neu.", "Ineff.", "Unkn.", "Tries", "Rate"),
                 ("击球", "有效", "中性", "无效", "未知", "次数", "有效率")),
    "eff_rate": ("Rate = effective share of the attempts whose outcome could be judged (unknown "
                 "left out). Effective = rally won within two shots or a forced reply, not a winner.",
                 "有效率 = 可判断结果的次数中有效的比例（不含未知）。有效 = 两拍内赢得回合或迫使对手被动回球，并非直接得分。"),
    "eff_few": ("fewer than 5 attempts", "少于 5 次"),
    "open_few": ("Fewer than 5 complete openings: shown for reference only.",
                 "完整开局少于 5 个：仅供参考。"),
    "open_sum": ("Openings fully detected: {complete} of {total}. Advantage after the first three "
                 "shots: you {you}, opponent {opp}, neither {neutral}.",
                 "完整识别的开局：{total} 个中的 {complete} 个。前三拍后的优势：你 {you}，对手 {opp}，"
                 "均势 {neutral}。"),
}

_CSS = """
:root{--bg:#EDF0F3;--surface:#FFFFFF;--surface2:#F5F7F9;--line:#DCE2E8;--lineHi:#B9C4CF;--ink:#0E141B;--ink2:#44505E;--ink3:#5E6B7A;--accent:#FF5A36;--accentInk:#A8300F;--blue:#3C58D6;--good:#0F6A3E;--mid:#7A4F00;--bad:#A81E22;--font-ui:'Space Grotesk','PingFang SC','Microsoft YaHei',system-ui,sans-serif;--font-mono:'IBM Plex Mono',ui-monospace,'Cascadia Mono',monospace;--font-serif:'Instrument Serif',Georgia,'Noto Serif SC','Source Han Serif SC','Songti SC','SimSun',serif;}
*{box-sizing:border-box;}
html{background:var(--bg);}
body{margin:0;font-family:var(--font-ui);color:var(--ink);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased;}
html[data-lang="en"] .zh,html[data-lang="zh"] .en{display:none !important;}
html[data-lang="zh"] .zh{line-height:1.6;letter-spacing:0;}
.mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums;}
.serif{font-family:var(--font-serif);font-weight:400;letter-spacing:-.01em;}
.canvas{padding:40px 20px 80px;display:flex;flex-direction:column;align-items:center;gap:24px;}
.page{width:210mm;min-height:297mm;background:var(--surface);position:relative;box-shadow:0 2px 24px rgba(20,40,70,.12);display:flex;flex-direction:column;}
.pad{padding:16mm 15mm 8mm;flex:1;}
.label{font-family:var(--font-mono);font-size:10px;text-transform:uppercase;letter-spacing:.14em;color:var(--ink3);}
.zh.label,.label .zh,.sectitle .zh,.chapter .zh{letter-spacing:.04em;}
.est{display:inline-block;font-family:var(--font-mono);font-size:8.5px;font-weight:600;letter-spacing:.06em;color:var(--mid);border:1px dashed var(--mid);border-radius:3px;padding:0 4px;margin-left:4px;vertical-align:middle;line-height:1.4;}
.footer{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 15mm 10mm;border-top:1px solid var(--line);font-family:var(--font-mono);font-size:9px;color:var(--ink3);letter-spacing:.03em;}
.footer .fl{display:flex;align-items:center;gap:6px;}
.footer img{width:12px;height:12px;}
.chapter{display:flex;align-items:center;gap:10px;font-family:var(--font-mono);font-size:10px;text-transform:uppercase;letter-spacing:.14em;color:var(--accentInk);font-weight:600;margin:0 0 12px;}
.chapter .cn{background:var(--accent);color:#fff;border-radius:4px;padding:2px 6px;letter-spacing:.04em;}
.chapter .rule{flex:1;height:1px;background:var(--line);}
.sechead{display:flex;align-items:center;gap:10px;margin:0 0 10px;}
.secmark{width:20px;height:4px;background:var(--accent);border-radius:2px;flex:none;}
.sectitle{font-size:13px;font-weight:700;letter-spacing:.02em;text-transform:uppercase;}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:12px;}
.kpis.k3{grid-template-columns:repeat(3,1fr);}
.kpi{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:var(--surface2);break-inside:avoid;}
.kpi .v{font-family:var(--font-mono);font-size:26px;font-weight:600;line-height:1;color:var(--ink);}
.kpi .v small{font-size:13px;}
.kpi .v.hot{color:var(--accentInk);}
.kpi .v.opp{color:var(--blue);}
.kpi .l{font-family:var(--font-mono);font-size:9px;text-transform:uppercase;letter-spacing:.1em;color:var(--ink3);margin-top:6px;}
.kpi .c{font-size:10px;color:var(--ink2);margin-top:3px;}
.conf{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--lineHi);border-radius:999px;padding:4px 10px;background:var(--surface);}
.conf .seg{display:flex;gap:2px;}
.conf .seg i{width:7px;height:10px;border-radius:1px;background:var(--line);display:block;}
.card{border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:14px;break-inside:avoid;}
.card.soft{background:var(--surface2);}
.text{font-size:12px;line-height:1.6;color:var(--ink2);}
.text p{margin:0 0 4px;}
.list{margin:0;padding-left:16px;font-size:11.5px;line-height:1.6;color:var(--ink2);}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;}
.grid2>.card{margin-bottom:14px;}
.note{font-family:var(--font-mono);font-size:9px;color:var(--ink3);margin-left:auto;letter-spacing:.04em;}
.hero{margin:20px 0;background:var(--ink);color:#fff;border-radius:14px;padding:22px 24px;position:relative;overflow:hidden;}
.hero .blob,.integ .blob{position:absolute;right:-30px;top:-30px;width:120px;height:120px;background:var(--accent);opacity:.9;border-radius:30px;}
.hero .names{font-size:44px;line-height:1.05;position:relative;margin-top:8px;padding-right:80px;}
.hero .names em{color:var(--accent);font-style:italic;}
.banner{background:var(--accent);color:#fff;border-radius:12px;padding:12px 16px;margin-bottom:16px;display:flex;align-items:center;justify-content:space-between;gap:16px;}
.plan{display:grid;grid-template-columns:52px 1fr;gap:14px;align-items:start;padding:12px 14px;margin-bottom:10px;}
.plan .n{font-family:var(--font-mono);font-size:46px;font-weight:600;line-height:.8;color:var(--accent);}
.plan .do{font-weight:700;font-size:15px;color:var(--ink);}
.plan .wc{display:flex;gap:18px;margin-top:6px;font-size:11px;line-height:1.45;}
.plan .wc>div{flex:1;}
.plan .wc .t{color:var(--ink2);margin-top:2px;}
.focus{background:var(--ink);color:#fff;border-radius:10px;padding:13px 16px;margin-bottom:16px;display:flex;align-items:center;gap:12px;break-inside:avoid;}
.integ{background:var(--ink);color:#fff;border-radius:14px;padding:18px 22px;position:relative;overflow:hidden;break-inside:avoid;}
.integ .pts{display:grid;grid-template-columns:1fr 1fr;gap:10px 20px;margin-top:14px;padding-top:12px;border-top:1px solid #2D4054;position:relative;}
.caveats{background:#FFF9EC;border-color:var(--mid);}
.mixbar{display:flex;height:12px;border-radius:3px;overflow:hidden;background:var(--line);}
table{border-collapse:collapse;width:100%;font-size:11px;}
td,th{padding:2px 0;}
td.r,th.r{text-align:right;}
.toolbar{position:sticky;top:0;z-index:50;background:var(--ink);color:#fff;display:flex;align-items:center;justify-content:space-between;padding:8px 16px;font-size:12px;}
.toolbar .grp{display:flex;align-items:center;gap:8px;}
.toolbar button{font-family:var(--font-ui);font-size:11px;font-weight:500;border:1px solid rgba(255,255,255,.22);background:transparent;color:#fff;border-radius:6px;padding:5px 11px;cursor:pointer;}
.toolbar button:hover{background:rgba(255,255,255,.12);}
.toolbar button[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);}
.toolbar .brand{display:flex;align-items:center;gap:8px;font-weight:600;}
.toolbar .brand img{width:16px;height:16px;}
@media print{@page{size:A4;margin:0;}html,body{background:#fff;}.canvas{padding:0;gap:0;display:block;}.toolbar{display:none;}.page{box-shadow:none;min-height:296.5mm;break-after:page;}.page:last-child{break-after:auto;}*{-webkit-print-color-adjust:exact;print-color-adjust:exact;}}
@media screen and (max-width:820px){.page{width:100%;min-height:auto;}.kpis{grid-template-columns:repeat(2,1fr);}.grid2{grid-template-columns:1fr;}}
"""

_SCRIPT = """
function setLang(l){document.documentElement.setAttribute('data-lang',l);document.documentElement.lang=l==='zh'?'zh-CN':'en';
document.querySelectorAll('[data-set-lang]').forEach(function(b){b.setAttribute('aria-pressed',String(b.getAttribute('data-set-lang')===l));});}
function saveHtml(){var c=document.documentElement.cloneNode(true);var cb=c.querySelector('body');if(cb){cb.setAttribute('data-print','0');}var b=new Blob(['<!DOCTYPE html>\\n'+c.outerHTML],{type:'text/html'});
var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=document.body.getAttribute('data-file')||'kestrel-strategy-report.html';document.body.appendChild(a);a.click();a.remove();}
document.querySelectorAll('[data-set-lang]').forEach(function(b){b.addEventListener('click',function(){setLang(b.getAttribute('data-set-lang'));});});
document.getElementById('k-print').addEventListener('click',function(){window.print();});
document.getElementById('k-save').addEventListener('click',saveHtml);
if(document.body.getAttribute('data-print')==='1'){var go=function(){setTimeout(function(){window.print();},250);};
if(document.fonts&&document.fonts.ready){document.fonts.ready.then(go);}else{window.addEventListener('load',go);}}
"""


# ---------------------------------------------------------------- small helpers

def _e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _obj(v):
    return v if isinstance(v, dict) else {}


def _isnum(v):
    """A finite int or float (bool, NaN and infinity are not numbers here)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _list(v):
    return v if isinstance(v, list) else []


def _ids(v):
    """The string fact ids of an ``evidence`` value."""
    return [e for e in _list(v) if isinstance(e, str)]


def _both(key, **fmt):
    """Both languages of a fixed string as two spans."""
    en, zh = _T[key]
    return (f'<span class="en">{_e(en.format(**fmt))}</span>'
            f'<span class="zh" lang="zh-CN">{_e(zh.format(**fmt))}</span>')


def _pair(en, zh):
    """Two already-escaped HTML fragments, one per language."""
    return f'<span class="en">{en}</span><span class="zh" lang="zh-CN">{zh}</span>'


def _pct(v):
    """A share fact (0..1) as a percent with one decimal place at most (``72.7%``)."""
    return _num(round(v * 100, 1)) + "%"


def _date(value, lang):
    """``2026-10-24`` or ``2026-10-24T..Z`` as ``24 Oct 2026`` / ``2026年10月24日``; else as given."""
    text = str(value or "")
    try:
        d = datetime.date.fromisoformat(text[:10])
    except ValueError:
        return text
    return f"{d.year}年{d.month}月{d.day}日" if lang == "zh" else f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _name(value, fallback):
    if isinstance(value, (list, tuple)):
        value = " / ".join(str(v) for v in value if v)
    return str(value) if value else fallback


class _Facts:
    """Read-only access to a report's facts: values only when measured."""

    def __init__(self, doc):
        facts = doc.get("facts") if isinstance(doc, dict) else None
        self.map = {f["id"]: f for f in _list(facts) if isinstance(f, dict) and isinstance(f.get("id"), str)}
        ids = sorted(self.map, key=len, reverse=True)
        # A fact id written into model text (the owner's rule: no ids in the export), with any
        # brackets or backticks around it.
        self._id_re = (re.compile(r"\s*[(\[`]?\s*(?:" + "|".join(re.escape(i) for i in ids)
                                  + r")\s*[)\]`]?") if ids else None)

    def clean(self, text):
        """``text`` as a string with any fact id taken out."""
        text = str(text if text is not None else "")
        return self._id_re.sub("", text).strip() if self._id_re is not None else text

    def get(self, fid):
        """The fact's value when it was measured, else None."""
        f = self.map.get(fid)
        if not isinstance(f, dict) or f.get("status") == "unavailable":
            return None
        return f.get("value")

    def num(self, fid):
        v = self.get(fid)
        return v if _isnum(v) else None

    def est(self, *fids):
        """True when any named fact exists and is marked ``validated: false``."""
        return any(isinstance(self.map.get(f), dict) and self.map[f].get("validated") is False
                   for f in fids)

    def measured_count(self):
        return sum(1 for f in self.map.values()
                   if f.get("status") != "unavailable" and f.get("value") is not None)


def _est_tag():
    en, zh = _T["est_title"]
    return (f'<span class="est en" title="{_e(en)}">EST</span>'
            f'<span class="est zh" title="{_e(zh)}">EST</span>')


def _claims(section):
    claims = section.get("claims") if isinstance(section, dict) else None
    return [c for c in _list(claims) if isinstance(c, dict) and str(c.get("text") or "").strip()]


def _claim_html(claim, facts):
    tag = _est_tag() if facts.est(*_ids(claim.get("evidence"))) else ""
    return _e(facts.clean(claim.get("text"))) + tag


# ---------------------------------------------------------------- the document

class _Doc:
    def __init__(self, doc):
        self.doc = doc if isinstance(doc, dict) else {}
        by_lang = _obj(self.doc.get("by_lang"))
        first = next((r for r in by_lang.values() if isinstance(r, dict)), {})
        self.rep = {lang: by_lang.get(lang) if isinstance(by_lang.get(lang), dict) else first
                    for lang in _LANGS}
        self.facts = _Facts(self.doc)
        self.n = self.facts.measured_count()
        self.header = _obj(self.rep["en"].get("header")) or _obj(self.rep["zh"].get("header"))
        self.generated = {lang: _date(self.doc.get("generated_at"), lang) for lang in _LANGS}

    def section(self, lang, name):
        return _obj(self.rep[lang].get(name))

    # -- per-language blocks

    def lang_blocks(self, render):
        """``render(lang)`` -> html or ''; both wrapped in their language class ('' if both empty)."""
        en, zh = render("en"), render("zh")
        if not en and not zh:
            return ""
        return f'<div class="en">{en}</div><div class="zh" lang="zh-CN">{zh}</div>'

    def lang_note(self, getter):
        """The "measured numbers only" note for a section, per language: each language shows it only
        when its own section fell back (one language can fall back while the other did not)."""
        flags = {lang: isinstance(getter(lang), dict) and getter(lang).get("llm") is False
                 for lang in _LANGS}
        if not any(flags.values()):
            return ""
        en, zh = (_e(_T["measured_only"][i]) if flags[lang] else "" for i, lang in enumerate(_LANGS))
        return f'<span class="note">{_pair(en, zh)}</span>'

    def fallback_note(self, section):
        return (f'<span class="note">{_both("measured_only")}</span>'
                if isinstance(section, dict) and section.get("llm") is False else "")

    def claims_card(self, title_key, getter, *, soft=True, as_list=False, style=""):
        """A card of one section's claims per language; '' when neither language has any."""
        def render(lang):
            section = getter(lang)
            claims = _claims(section)
            if not claims:
                return ""
            if as_list:
                body = '<ul class="list">' + "".join(
                    f"<li>{_claim_html(c, self.facts)}</li>" for c in claims) + "</ul>"
            else:
                body = '<div class="text">' + " ".join(
                    _claim_html(c, self.facts) for c in claims) + "</div>"
            note = self.fallback_note(section)
            head = ""
            if title_key:
                label = _T[title_key][1 if lang == "zh" else 0]
                head = (f'<div class="label" style="margin-bottom:6px;display:flex;gap:8px;'
                        f'{style}">{_e(label)}{note}</div>')
            return head + body
        inner = self.lang_blocks(render)
        if not inner:
            return ""
        return f'<div class="card{" soft" if soft else ""}">{inner}</div>'

    # -- pieces

    def footer(self, i):
        gen = self.generated
        part = _pair(_e(_T["part"][0].format(i=i, date=gen["en"])),
                     _e(_T["part"][1].format(i=i, date=gen["zh"])))
        return (f'<div class="footer"><div class="fl"><img src="{_MARK}" alt="">'
                f'{_both("footer")}</div><span>{part}</span><span>{_both("built", n=self.n)}</span></div>')

    def chapter(self, num, key):
        return (f'<div class="chapter"><span class="cn">{num}</span>{_both(key)}'
                f'<span class="rule"></span></div>')

    def sechead(self, key, extra=""):
        return (f'<div class="sechead"><span class="secmark"></span>'
                f'<span class="sectitle">{_both(key)}</span>{extra}</div>')

    def header_html(self):
        conf = str(self.header.get("confidence") or "")
        conf_html = ""
        if conf in ("high", "medium", "low"):
            on = {"high": 3, "medium": 2, "low": 1}[conf]
            colour = {"high": "var(--good)", "medium": "var(--mid)", "low": "var(--bad)"}[conf]
            segs = "".join(f'<i style="background:{colour}"></i>' if k < on else "<i></i>"
                           for k in range(3))
            conf_html = (f'<div class="conf"><span class="label" style="color:{colour};">'
                         f'{_both("conf." + conf)}</span><span class="seg">{segs}</span></div>')
        meta = _pair(_e(_T["generated"][0].format(date=self.generated["en"])),
                     _e(_T["generated"][1].format(date=self.generated["zh"])))
        return (
            '<header style="display:flex;justify-content:space-between;align-items:flex-start;'
            'gap:16px;border-bottom:1px solid var(--line);padding-bottom:12px;">'
            f'<div style="display:flex;align-items:center;gap:10px;"><img src="{_MARK}" '
            'style="width:26px;height:26px;" alt="Kestrel"><div><div style="font-weight:600;'
            f'font-size:18px;letter-spacing:-.01em;">Kestrel</div><div class="label">{_both("title")}'
            '</div></div></div><div style="text-align:right;">'
            f'{conf_html}<div class="mono" style="font-size:9px;color:var(--ink3);margin-top:6px;">'
            f'{meta} · {_both("facts_n", n=self.n)}</div><div style="font-size:10px;color:var(--ink2);'
            'margin-top:3px;max-width:230px;margin-left:auto;line-height:1.4;">'
            f'{_both("checked")}</div></div></header>')

    def hero_html(self):
        h = self.header
        you = _name(h.get("you"), _T["you"][0])
        opp = _name(h.get("opponent"), _T["opp"][0])
        fmt = self.doc.get("format")
        kicker = []
        if fmt in ("singles", "doubles"):
            kicker.append(_both(fmt))
        if h.get("date"):
            kicker.append(_pair(_e(_date(h["date"], "en")), _e(_date(h["date"], "zh"))))
        sets = [p for p in _list(h.get("sets"))
                if isinstance(p, (list, tuple)) and len(p) == 2 and all(_isnum(x) for x in p)]
        score = ""
        if sets:
            big = " · ".join(f'{_num(a)}<span style="color:rgba(255,255,255,.4);">–</span>{_num(b)}'
                             for a, b in sets)
            plain = ", ".join(f"{_num(a)}–{_num(b)}" for a, b in sets)
            line = ""
            if h.get("winner") in ("you", "opponent"):
                key = "won" if h["winner"] == "you" else "lost"
                line = (f'<div style="font-weight:700;font-size:15px;">{_both(key, score=plain)}'
                        '</div>')
            score = ('<div style="display:flex;align-items:baseline;gap:14px;margin-top:14px;'
                     'position:relative;flex-wrap:wrap;"><div class="mono" style="font-size:40px;'
                     f'font-weight:600;color:var(--accent);">{big}</div>{line}</div>')
        elif h.get("winner") in ("you", "opponent"):
            score = ('<div style="font-weight:700;font-size:15px;margin-top:14px;position:relative;">'
                     + _pair(_e(_fmt_result({"winner": h["winner"], "sets": []}, "en").capitalize()),
                             _e(_fmt_result({"winner": h["winner"], "sets": []}, "zh"))) + "</div>")
        return (
            '<div class="hero"><div class="blob"></div>'
            f'<div class="label" style="color:rgba(255,255,255,.65);position:relative;">'
            f'{" · ".join(kicker)}</div><div class="serif names">{_e(you)} '
            f'<em>{_both("vs")}</em> {_e(opp)}</div>{score}</div>')

    def kpi(self, value, label_key, context="", *, cls="", est=False):
        tag = _est_tag() if est else ""
        return (f'<div class="kpi"><div class="v {cls}">{value}{tag}</div>'
                f'<div class="l">{_both(label_key)}</div>'
                + (f'<div class="c">{context}</div>' if context else "") + "</div>")

    def key_numbers(self):
        f = self.facts
        tiles = []
        sec = f.num("match.rally_median_sec")
        if sec is not None:
            shots = f.num("match.rally_median_shots")
            ctx = _both("k.shots", v=_num(shots)) if shots is not None else ""
            tiles.append(self.kpi(f"{_num(sec)}<small>s</small>", "k.rally", ctx,
                                  est=f.est("match.rally_median_sec", "match.rally_median_shots")))
        short = f.num("match.short_rally_share")
        if short is not None:
            long_ = f.num("match.long_rally_share")
            ctx = _both("k.short_c") + (" · " + _both("k.long_c", v=_pct(long_)) if long_ is not None else "")
            tiles.append(self.kpi(_pct(short), "k.short", ctx, cls="hot",
                                  est=f.est("match.short_rally_share", "match.long_rally_share")))
        tempo = f.num("match.tempo_shots_per_sec")
        if tempo is not None:
            tiles.append(self.kpi(("%.3f" % tempo).rstrip("0").rstrip("."), "k.tempo", _both("k.tempo_c"),
                                  est=f.est("match.tempo_shots_per_sec")))
        dfn = f.num("you.mix.defence_share")
        if dfn is not None:
            tiles.append(self.kpi(_pct(dfn), "k.def", _both("k.def_c"), cls="hot",
                                  est=f.est("you.mix.defence_share")))
        for who, key in (("you", "k.dist"), ("opponent", "k.dist_o")):
            dist = f.num(f"{who}.distance_m")
            if dist is not None:
                speed = f.num(f"{who}.mean_speed_mps")
                ctx = _both("k.at", v=_num(speed)) if speed is not None else ""
                tiles.append(self.kpi(f"{_num(round(dist, 1))}<small>m</small>", key, ctx,
                                      est=f.est(f"{who}.distance_m", f"{who}.mean_speed_mps")))
        rec = f.num("you.recovery_median_sec")
        if rec is not None:
            orec = f.num("opponent.recovery_median_sec")
            ctx = _both("k.rec_c", v=_num(orec)) if orec is not None else ""
            tiles.append(self.kpi(f"{_num(rec)}<small>s</small>", "k.rec", ctx,
                                  est=f.est("you.recovery_median_sec", "opponent.recovery_median_sec")))
        tech = f.num("you.technique_index")
        if tech is not None:
            weak = f.get("you.technique_weak")
            ctx = ""
            if isinstance(weak, list) and weak:
                ctx = _pair(_e(_T["k.weak"][0].format(v=", ".join(_word(w, "en") for w in weak))),
                            _e(_T["k.weak"][1].format(v="、".join(_word(w, "zh") for w in weak))))
            tiles.append(self.kpi(_num(tech), "k.tech", ctx, est=f.est("you.technique_index", "you.technique_weak")))
        if not tiles:
            return ""
        return self.sechead("key") + f'<div class="kpis">{"".join(tiles)}</div>'

    def summary(self):
        def render(lang):
            section = self.section(lang, "summary")
            claims = _claims(section)
            if not claims:
                return ""
            return ('<div class="serif" style="font-size:17px;line-height:1.55;color:var(--ink);">'
                    + " ".join(_claim_html(c, self.facts) for c in claims) + "</div>")
        inner = self.lang_blocks(render)
        if not inner:
            return ""
        note = self.lang_note(lambda l: self.section(l, "summary"))
        return f'<div style="margin-bottom:16px;">{self.sechead("summary", note)}{inner}</div>'

    # -- page 2 visuals

    def shot_mix(self):
        f = self.facts
        rows = []
        for who, colour, rest in (("you", "var(--accent)", "var(--ink)"),
                                  ("opponent", "var(--blue)", "var(--ink2)")):
            atk, neu, dfn = (f.num(f"{who}.mix.{k}_share") for k in ("attack", "neutral", "defence"))
            if atk is None or neu is None or dfn is None:
                continue
            label = _both("you" if who == "you" else "opp")
            nums = _pair(_e(f"{_T['atk'][0]} {_pct(atk)} · {_T['neu'][0]} {_pct(neu)} · "
                            f"{_T['def'][0]} {_pct(dfn)}"),
                         _e(f"{_T['atk'][1]} {_pct(atk)} · {_T['neu'][1]} {_pct(neu)} · "
                            f"{_T['def'][1]} {_pct(dfn)}"))
            tag = _est_tag() if f.est(*(f"{who}.mix.{k}_share" for k in ("attack", "neutral", "defence"))) else ""
            bar = "".join(f'<div style="width:{max(0.0, min(100.0, v * 100)):.1f}%;background:{c};"></div>'
                          for v, c in ((atk, colour), (neu, "var(--lineHi)"), (dfn, rest)))
            rows.append(f'<div><div style="font-size:10px;font-weight:600;color:var(--ink);'
                        f'margin-bottom:3px;">{label}{tag}</div><div class="mixbar">{bar}</div>'
                        f'<div class="mono" style="font-size:9px;color:var(--ink2);margin-top:3px;'
                        f'white-space:nowrap;">{nums}</div></div>')
        if not rows:
            return ""
        return (f'<div class="card"><div class="label" style="margin-bottom:8px;">{_both("shot_mix")}'
                '</div><div style="display:flex;flex-direction:column;gap:10px;">'
                + "".join(rows) + "</div></div>")

    def stroke_groups(self):
        f = self.facts
        you, opp = _obj(f.get("you.groups")), _obj(f.get("opponent.groups"))
        names = [k for k in dict.fromkeys(list(you) + list(opp)) if isinstance(k, str)]
        names.sort(key=lambda k: -((you.get(k) if _isnum(you.get(k)) else 0)
                                   + (opp.get(k) if _isnum(opp.get(k)) else 0)))
        if not names:
            return ""

        def cell(v, hot):
            if not _isnum(v):
                return '<td class="r" style="color:var(--ink3);">–</td>'
            return f'<td class="r" style="color:{"var(--accentInk)" if hot else "var(--ink)"};">{_num(v)}</td>'
        top = max(names, key=lambda k: you.get(k) if _isnum(you.get(k)) else -1)
        rows = "".join(
            f'<tr><td>{_pair(_e(_word(k, "en")), _e(_word(k, "zh")))}</td>{cell(you.get(k), k == top)}'
            f'<td class="r" style="color:var(--ink3);">{_num(opp[k]) if _isnum(opp.get(k)) else "–"}</td></tr>'
            for k in names)
        return (f'<div class="card"><div class="label" style="margin-bottom:8px;">{_both("groups")}{_est_tag() if f.est("you.groups", "opponent.groups") else ""}'
                '</div><table class="mono"><thead><tr style="color:var(--ink3);text-align:left;">'
                f'<th style="font-weight:500;"></th><th class="r" style="font-weight:500;">{_both("you")}</th>'
                f'<th class="r" style="font-weight:500;">{_both("opp")}</th></tr></thead>'
                f'<tbody>{rows}</tbody></table></div>')

    def movement(self):
        f = self.facts
        zones = {z: f.num(f"you.zone.{z}") for z in ("front", "mid", "rear")}
        claims = self.lang_blocks(lambda lang: " ".join(
            _claim_html(c, self.facts) for c in _claims(_obj(self.section(lang, "your_game").get("movement")))))
        if all(v is None for v in zones.values()) and not claims:
            return ""
        svg = ""
        if all(v is not None for v in zones.values()):
            # Your half of the court, net at the top: rows front / mid / rear, shaded by time share.
            rows = (("front", 14, 26), ("mid", 40, 52), ("rear", 92, 26))
            rects, labels = [], []
            for z, y, hgt in rows:
                share = zones[z]
                rects.append(f'<rect x="6" y="{y}" width="108" height="{hgt}" fill="#FF5A36" '
                             f'opacity="{0.08 + 0.6 * max(0.0, min(1.0, share)):.2f}"></rect>')
                labels.append(f'<text x="60" y="{y + hgt / 2 + 3:.0f}" text-anchor="middle" '
                              'font-family="IBM Plex Mono, monospace" font-size="8" fill="#A8300F">'
                              f'{_pair(_e(_T["zone." + z][0]), _e(_T["zone." + z][1]))} {_pct(share)}</text>')
            # Inside SVG text the language spans become tspans with the same classes.
            labels = [lb.replace("<span", "<tspan").replace("</span>", "</tspan>") for lb in labels]
            svg = ('<svg viewBox="0 0 120 122" width="140" style="display:block;" role="img" '
                   'aria-label="court zones">' + "".join(rects)
                   + '<rect x="6" y="14" width="108" height="104" fill="none" stroke="#B9C4CF" '
                     'stroke-width="1.5"></rect><line x1="60" y1="40" x2="60" y2="118" stroke="#DCE2E8" '
                     'stroke-width="1" stroke-dasharray="3 3"></line><line x1="2" y1="14" x2="118" '
                     'y2="14" stroke="#0E141B" stroke-width="2.5"></line>' + "".join(labels)
                   + '<text x="60" y="9" text-anchor="middle" font-family="IBM Plex Mono, monospace" '
                     f'font-size="7" fill="#5E6B7A">{_pair(_e(_T["net"][0]), _e(_T["net"][1])).replace("<span", "<tspan").replace("</span>", "</tspan>")}</text></svg>')
        stats = []
        for key, ids in (("lcr", ("left", "centre", "right")), ("fmr", ("front", "mid", "rear"))):
            mine = [f.num(f"you.zone.{z}") for z in ids]
            theirs = [f.num(f"opponent.zone.{z}") for z in ids]
            if all(v is not None for v in mine):
                line = f'<div class="mono">{_e(" · ".join(_pct(v) for v in mine))}</div>'
                if all(v is not None for v in theirs):
                    line += (f'<div class="mono" style="color:var(--ink3);">{_both("opp")} '
                             f'{_e(" · ".join(_pct(v) for v in theirs))}</div>')
                stats.append(f'<div><div class="label" style="margin-bottom:3px;">{_both(key)}</div>{line}</div>')
        right = (f'<div class="text">{claims}</div>' if claims else "") + (
            f'<div style="display:flex;gap:16px;margin-top:10px;font-size:10px;flex-wrap:wrap;">{"".join(stats)}</div>'
            if stats else "")
        body = (f'<div style="display:grid;grid-template-columns:140px 1fr;gap:18px;align-items:center;">'
                f'{svg}<div>{right}</div></div>' if svg else right)
        return (f'<div class="card"><div class="label" style="margin-bottom:10px;">{_both("movement")}{_est_tag() if f.est(*(f"{w}.zone.{z}" for w in ("you", "opponent") for z in ("front", "mid", "rear", "left", "centre", "right"))) else ""}'
                f'</div>{body}</div>')

    def your_game(self):
        game = lambda lang: _obj(self.section(lang, "your_game"))  # noqa: E731
        name = _e(_name(self.header.get("you"), ""))
        banner = (f'<div class="banner"><div style="font-weight:700;font-size:16px;">{_both("your_game")}'
                  f'</div><div class="mono" style="font-size:10px;opacity:.9;">{name}</div></div>')
        charts = [c for c in (self.shot_mix(), self.stroke_groups()) if c]
        grid = (f'<div class="grid2">{"".join(charts)}</div>' if len(charts) == 2 else "".join(charts))
        parts = [
            banner, grid,
            self.claims_card("shot_selection", lambda l: game(l).get("shot_selection"), soft=False),
            self.movement(),
            self.claims_card("patterns", lambda l: game(l).get("patterns"), soft=False),
        ]
        sw = [self.claims_card(k, lambda l, k=k: game(l).get(k), soft=False, as_list=True)
              .replace('class="card"', f'class="card" style="border-left:3px solid var(--{c});"', 1)
              .replace('class="label" style="', f'class="label" style="color:var(--{c});')
              for k, c in (("strengths", "good"), ("weaknesses", "bad"))]
        sw = [s for s in sw if s]
        parts.append(f'<div class="grid2">{"".join(sw)}</div>' if len(sw) == 2 else "".join(sw))
        note = self.lang_note(game)
        if note:
            parts.insert(1, f'<div style="display:flex;margin:-8px 0 10px;">{note}</div>')
        return "".join(parts)

    # -- page 3

    def scouting(self):
        f = self.facts
        tiles = []
        dfn = f.num("opponent.mix.defence_share")
        if dfn is not None:
            atk = f.num("opponent.mix.attack_share")
            ctx = _both("k.oatk", v=_pct(atk)) if atk is not None else ""
            tiles.append(self.kpi(_pct(dfn), "k.odef", ctx, cls="opp",
                                  est=f.est("opponent.mix.defence_share", "opponent.mix.attack_share")))
        dist = f.num("opponent.distance_m")
        if dist is not None:
            speed = f.num("opponent.mean_speed_mps")
            ctx = _both("k.at", v=_num(speed)) if speed is not None else ""
            tiles.append(self.kpi(f"{_num(round(dist, 1))}<small>m</small>", "k.dist_o", ctx,
                                  est=f.est("opponent.distance_m", "opponent.mean_speed_mps")))
        mid = f.num("opponent.zone.mid")
        if mid is not None:
            tiles.append(self.kpi(_pct(mid), "k.omid", "", est=f.est("opponent.zone.mid")))
        card = self.claims_card(None, lambda l: self.section(l, "scouting"))
        if not tiles and not card:
            return ""
        note = self.lang_note(lambda l: self.section(l, "scouting"))
        return (self.sechead("scouting", note)
                + (f'<div class="kpis k3">{"".join(tiles)}</div>' if tiles else "") + card)

    def tactics(self):
        tables = _obj(self.doc.get("tables"))
        eff, op = _obj(tables.get("effectiveness")), _obj(tables.get("openings"))
        cols = _T["eff_cols"]
        cards, any_few = [], False
        for who in ("you", "opponent"):
            cells = _obj(eff.get(who))
            if not cells:
                continue
            head = "".join(f'<th class="{"r" if i else ""}" style="font-weight:500;">'
                           f'{_pair(_e(cols[0][i]), _e(cols[1][i]))}</th>' for i in range(len(cols[0])))
            rows = ""
            for stroke in sorted(k for k in cells if isinstance(k, str)):
                c = _obj(cells[stroke])
                vals = "".join(f'<td class="r">{_num(c[k]) if _isnum(c.get(k)) else "–"}</td>'
                               for k in ("effective", "neutral", "ineffective", "unknown", "n"))
                _, rate = judged_rate(c)
                vals += f'<td class="r">{"–" if rate is None else _rate_pct(rate)}</td>'
                few = _isnum(c.get("n")) and c["n"] < 5
                any_few = any_few or few
                mark = '<span class="few" style="color:var(--mid);">*</span>' if few else ""
                rows += (f'<tr><td>{_pair(_e(_word(stroke, "en")), _e(_word(stroke, "zh")))}{mark}</td>'
                         f'{vals}</tr>')
            cards.append(f'<div class="card"><div class="label" style="margin-bottom:8px;">'
                         f'{_both("eff")} · {_both("you" if who == "you" else "opp")}</div>'
                         f'<table class="mono" style="font-size:9.5px;"><thead><tr style="color:var(--ink3);'
                         f'text-align:left;">{head}</tr></thead><tbody>{rows}</tbody></table></div>')
        blocks = [f'<div class="grid2">{"".join(cards)}</div>' if len(cards) == 2 else "".join(cards)]
        if cards:
            few = (f'<span style="color:var(--mid);">*</span> {_both("eff_few")} · ' if any_few else "")
            blocks.append(f'<div class="mono" style="font-size:9px;color:var(--ink3);margin:-8px 0 12px;">'
                          f'{few}{_both("eff_rate")}</div>')
        # No opening fully detected: nothing to show (the caveats say why).
        if _isnum(op.get("total")) and op["total"] > 0 and _isnum(op.get("complete")) and op["complete"] > 0:
            won = _obj(op.get("won_by"))
            vals = {k: (_num(v) if _isnum(v) else "–") for k, v in (
                ("complete", op.get("complete")), ("total", op.get("total")), ("you", won.get("you")),
                ("opp", won.get("opponent")), ("neutral", op.get("neutral")))}
            blocks.append(f'<div class="card soft"><div class="label" style="margin-bottom:6px;">'
                          f'{_both("openings")}</div><div class="text">'
                          f'{_both("open_sum", **vals)}'
                          + (f'<p style="margin-top:4px;">{_both("open_few")}</p>' if op.get("insufficient") else "")
                          + '</div></div>')
        blocks = [x for x in blocks if x]
        if not blocks:
            return ""
        return self.sechead("tactics") + "".join(blocks)

    def caveats(self):
        def items(lang):
            sec = self.section(lang, "caveats")
            return [i for i in _list(sec.get("items")) if isinstance(i, dict)]
        if not items("en") and not items("zh"):
            return ""
        body = self.lang_blocks(lambda lang: '<ul class="list">' + "".join(
            f"<li>{_e(_caveat_text(i, lang))}</li>" for i in items(lang)) + "</ul>" if items(lang) else "")
        return (f'<div class="card caveats"><div class="label" style="color:var(--mid);margin-bottom:8px;">'
                f'⚠ {_both("caveats")}</div>{body}</div>')

    # -- page 4

    def plan(self):
        def render(lang):
            plan = self.section(lang, "game_plan")
            cards = []
            for i, item in enumerate([x for x in _list(plan.get("items")) if isinstance(x, dict)], 1):
                tag = _est_tag() if self.facts.est(*_ids(item.get("evidence"))) else ""
                wc = "".join(
                    f'<div><span class="label">{_e(_T[k][1 if lang == "zh" else 0])}</span>'
                    f'<div class="t">{_e(self.facts.clean(item.get(k)))}</div></div>'
                    for k in ("why", "cue") if self.facts.clean(item.get(k)))
                cards.append(f'<div class="card plan"><div class="n">{i}</div><div>'
                             f'<div class="do">{_e(self.facts.clean(item.get("do")))}{tag}</div>'
                             + (f'<div class="wc">{wc}</div>' if wc else "") + "</div></div>")
            focus = _obj(plan.get("training_focus"))
            focus_html = ""
            ftag = _est_tag() if self.facts.est(*_ids(focus.get("evidence"))) else ""
            if self.facts.clean(focus.get("text")):
                focus_html = (f'<div class="focus"><span class="label" style="color:var(--accent);">'
                              f'{_e(_T["training"][1 if lang == "zh" else 0])}</span>'
                              f'<span style="font-weight:600;font-size:13px;">{_e(self.facts.clean(focus["text"]))}{ftag}</span></div>')
            if not cards and not focus_html:
                return ""
            return (f'<div style="display:flex;flex-direction:column;gap:0;">{"".join(cards)}</div>'
                    + focus_html)
        note = self.lang_note(lambda l: self.section(l, "game_plan"))
        banner = (
            '<div class="banner" style="padding:14px 18px;align-items:flex-end;"><div>'
            f'<div class="label" style="color:rgba(255,255,255,.8);">{_both("plan_kicker")}</div>'
            f'<div style="font-weight:700;font-size:22px;margin-top:2px;">{_both("plan")}</div></div>'
            '<div style="font-size:11px;line-height:1.45;color:rgba(255,255,255,.95);text-align:right;'
            f'max-width:260px;">{_both("plan_note")}</div></div>')
        body = self.lang_blocks(render)
        return banner + (f'<div style="display:flex;margin:-8px 0 10px;">{note}</div>' if note else "") + body

    def integrity(self):
        tick = ('<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" style="flex:none;'
                'margin-top:2px;"><circle cx="7" cy="7" r="7" fill="#FF5A36"/><path d="M4 7.2l2 2 4-4.4" '
                'stroke="#fff" stroke-width="1.6" fill="none" stroke-linecap="round" '
                'stroke-linejoin="round"/></svg>')
        pts = "".join(
            f'<div style="display:flex;gap:8px;align-items:flex-start;">{tick}<div>'
            f'<div style="font-weight:600;font-size:11.5px;color:#fff;">{_both(k)}</div>'
            f'<div style="font-size:10.5px;line-height:1.5;color:#B9C4CF;margin-top:2px;">'
            f'{_both(k + "d")}</div></div></div>' for k in ("pt1", "pt2", "pt3", "pt4"))
        return (
            self.sechead("integrity")
            + '<div class="integ"><div class="blob"></div><div style="display:grid;'
              'grid-template-columns:132px 1fr;gap:20px;align-items:center;position:relative;">'
              f'<div><div class="mono" style="font-size:76px;font-weight:600;line-height:.85;'
              f'color:var(--accent);letter-spacing:-.03em;">{self.n}</div><div class="label" '
              f'style="color:#B9C4CF;margin-top:8px;">{_both("integrity_n")}</div></div>'
              '<div style="padding-right:70px;"><div class="serif" style="font-size:30px;line-height:1.05;">'
              f'{_both("integrity_head", n=self.n)}</div><div style="font-size:12px;line-height:1.6;'
              f'color:#DCE2E8;margin-top:8px;">{_both("integrity_body")}</div></div></div>'
              f'<div class="pts">{pts}</div></div>')

    # -- pages

    def pages(self):
        p1 = (self.header_html() + self.hero_html() + self.chapter("01", "ch1") + self.summary()
              + self.key_numbers()
              + self.claims_card("profile", lambda l: self.section(l, "match_profile")))
        p2 = self.chapter("02", "ch2") + self.your_game()
        p3 = self.chapter("03", "ch3") + self.scouting() + self.tactics() + self.caveats()
        p4 = self.plan() + '<div style="height:4px;"></div>' + self.integrity()
        return "".join(
            f'<section class="page"><div class="pad">{body}</div>{self.footer(i)}</section>'
            for i, body in enumerate((p1, p2, p3, p4), 1))


def _font_css(font_dir=None):
    """``@font-face`` rules with the bundled fonts inlined; a missing file is skipped."""
    rules = []
    base = Path(font_dir) if font_dir is not None else _FONT_DIR
    for family, style, weight, name, fmt in _FONTS:
        try:
            data = (base / name).read_bytes()
        except OSError:
            continue
        mime = "font/woff2" if fmt == "woff2" else "font/ttf"
        rules.append(f"@font-face{{font-family:'{family}';font-style:{style};font-weight:{weight};"
                     f"font-display:swap;src:url(data:{mime};base64,"
                     f"{base64.b64encode(data).decode('ascii')}) format('{fmt}');}}")
    return "\n".join(rules)


def render_html(doc, lang="en", *, file_name="kestrel-strategy-report.html", auto_print=False,
                font_dir=None):
    """The whole export as an HTML string (total: any ``doc`` renders).

    ``lang`` picks the language shown first (unknown -> English); the other is one click away.
    ``file_name`` is what "Download HTML" saves as; ``auto_print`` opens the print dialog once the
    page and its fonts are ready (the UI's PDF button)."""
    lang = lang if lang in _LANGS else "en"
    d = _Doc(doc)
    title = _T["title"][1 if lang == "zh" else 0]
    names = " vs ".join(x for x in (_name(d.header.get("you"), ""), _name(d.header.get("opponent"), "")) if x)
    toolbar = (
        '<div class="toolbar"><div class="brand"><img src="' + _MARK + '" alt="">'
        f'<span>Kestrel · {_both("title")}</span></div><div class="grp">'
        f'<button type="button" data-set-lang="en" aria-pressed="{str(lang == "en").lower()}">EN</button>'
        f'<button type="button" data-set-lang="zh" aria-pressed="{str(lang == "zh").lower()}">中文</button>'
        f'<button type="button" id="k-print">{_both("print")}</button>'
        f'<button type="button" id="k-save">{_both("save")}</button></div></div>')
    return (
        f'<!DOCTYPE html>\n<html lang="{"zh-CN" if lang == "zh" else "en"}" data-lang="{lang}"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{_e(title + (" · " + names if names else ""))}</title>'
        f'<style>{_font_css(font_dir)}\n{_CSS}</style></head>'
        f'<body data-file="{_e(file_name)}" data-print="{"1" if auto_print else "0"}">'
        f'{toolbar}<div class="canvas">{d.pages()}</div>'
        f'<script>{_SCRIPT}</script></body></html>\n')


def _main(argv=None):  # pragma: no cover - a manual preview helper
    """``python -m badminton_analysis.strategy.export_html <run dir> [out.html] [en|zh]``."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    run = Path(args[0])
    out = Path(args[1]) if len(args) > 1 else run / "strategy_report.html"
    lang = args[2] if len(args) > 2 else "en"
    doc = json.loads((run / "strategy_report.json").read_text(encoding="utf-8"))
    out.write_text(render_html(doc, lang, file_name=out.name), encoding="utf-8")
    print(out)


if __name__ == "__main__":  # pragma: no cover
    _main()
