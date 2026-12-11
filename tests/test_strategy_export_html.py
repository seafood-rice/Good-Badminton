"""The strategy report HTML export (badminton_analysis/strategy/export_html.py)."""
import copy
import re
from html.parser import HTMLParser

import pytest

from badminton_analysis.strategy.export_html import render_html
from badminton_analysis.strategy.report import generate
from tests.test_strategy_report import RECORD, STORE, cfg, singles_dir

_VOID = {"img", "meta", "br", "rect", "line", "path", "circle", "input", "link"}


class _Tree(HTMLParser):
    """Counts unbalanced tags, script tags and visible text (CSS and scripts excluded)."""

    def __init__(self):
        super().__init__()
        self.stack, self.bad, self.scripts, self.text, self._skip = [], 0, 0, [], 0

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts += 1
        if tag in ("script", "style"):
            self._skip += 1
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1
        if tag in _VOID:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.bad += 1

    def handle_data(self, data):
        if not self._skip:
            self.text.append(data)


def parse(page):
    tree = _Tree()
    tree.feed(page)
    return tree


def fact(fid, value, unit="share", status="ok", validated=True):
    return {"id": fid, "value": value, "unit": unit, "who": fid.split(".")[0], "status": status,
            "reason": None, "validated": validated}


def claim(text, *evidence):
    return {"text": text, "evidence": list(evidence)}


def sample_doc():
    facts = [
        fact("match.rally_median_sec", 5.19, "s"), fact("match.rally_median_shots", 4.0, "shots"),
        fact("match.short_rally_share", 0.71), fact("match.long_rally_share", 0.129),
        fact("match.tempo_shots_per_sec", 0.853, "shots_per_s"),
        fact("match.rallies", None, "count", status="unavailable"),
        fact("you.mix.attack_share", 0.219), fact("you.mix.neutral_share", 0.053),
        fact("you.mix.defence_share", 0.727),
        fact("opponent.mix.attack_share", 0.093), fact("opponent.mix.neutral_share", 0.163),
        fact("opponent.mix.defence_share", 0.744),
        fact("you.groups", {"clear": 84, "smash": 41}, "count"),
        fact("opponent.groups", {"clear": 24, "drive": 3}, "count"),
        fact("you.distance_m", 382.88, "m"), fact("you.mean_speed_mps", 2.01, "m_per_s"),
        fact("opponent.distance_m", 398.4, "m"),
        fact("you.zone.front", 0.097), fact("you.zone.mid", 0.696), fact("you.zone.rear", 0.207),
        fact("you.recovery_median_sec", 0.12, "s", validated=False),
        fact("you.technique_index", 53.7, "score"), fact("you.technique_weak", ["clear", "smash"], None),
    ]
    en = {
        "header": {"status": "ok", "llm": False, "you": "Mia <Tan>", "opponent": "Jade Lim",
                   "date": "2026-10-24", "winner": "opponent", "sets": [[13, 30]],
                   "confidence": "medium"},
        "summary": {"status": "ok", "llm": True, "claims": [claim("Jade won <b>30-13</b>.", "match.result")]},
        "match_profile": {"status": "ok", "llm": True, "claims": [claim("Tempo 0.853.", "match.tempo_shots_per_sec")]},
        "your_game": {"status": "ok", "llm": True,
                      "movement": {"claims": [claim("Recovery 0.12 s.", "you.recovery_median_sec")]},
                      "strengths": {"claims": [claim("Fast recovery.", "you.recovery_median_sec")]},
                      "weaknesses": {"claims": [claim("Too much defence.", "you.mix.defence_share")]}},
        "game_plan": {"status": "ok", "llm": True,
                      "items": [{"do": "Target the right side.", "why": "Pulled left 63%.",
                                 "cue": "Aim right.", "evidence": ["opponent.pulled.left"]}],
                      "training_focus": {"text": "Improve clears.", "evidence": ["you.technique_weak"]}},
        "scouting": {"status": "fallback", "llm": False, "claims": [claim("She defends 74.4%.", "opponent.mix.defence_share")]},
        "caveats": {"status": "ok", "llm": False, "items": [{"code": "no_rally_outcomes", "params": {}}]},
    }
    zh = copy.deepcopy(en)
    zh["summary"]["claims"] = [claim("你以13比30落败。", "match.result")]
    zh["game_plan"]["items"][0]["do"] = "多打右侧。"
    return {"schema": 1, "format": "singles", "status": "ok", "model": "qwen3.8:27b",
            "generated_at": "2026-10-26T21:59:08Z", "facts": facts, "by_lang": {"en": en, "zh": zh}}


def test_renders_four_parts_in_story_order():
    page = render_html(sample_doc(), "en", file_name="clip-strategy-report.html")
    tree = parse(page)
    assert tree.bad == 0 and tree.stack == []
    assert page.count('<section class="page">') == 4
    order = [page.index(s) for s in ("The match", "How you played", "Your opponent", "Game plan",
                                     "Report integrity")]
    assert order == sorted(order)
    assert 'data-lang="en"' in page and 'data-file="clip-strategy-report.html"' in page
    assert "Part 1 of 4 · generated 26 Oct 2026" in page and "生成于 2026年10月26日" in page
    text = "".join(tree.text)
    for want in ("Jade won", "你以13比30落败。", "Target the right side.", "多打右侧。",
                 "Improve clears.", "Pulled left 63%.", "13–30", "You lost 13–30", "Medium confidence",
                 "72.7%", "0.853", "5.19", "382.9", "53.7", "Who won each rally was not recorded"):
        assert want in text, want


def test_no_model_name_no_fact_ids_and_measured_count():
    doc = sample_doc()
    page = render_html(doc, "en")
    text = "".join(parse(page).text)
    assert "qwen" not in page
    for f in doc["facts"]:
        assert f["id"] not in text
    measured = sum(1 for f in doc["facts"] if f["status"] != "unavailable")
    assert f"Built on {measured} measured facts" in text
    assert f"{measured} measured facts" in text


def test_text_is_escaped_and_only_the_export_script_runs():
    page = render_html(sample_doc(), "en")
    tree = parse(page)
    assert tree.scripts == 1
    assert "<b>30-13</b>" not in page and "&lt;b&gt;30-13&lt;/b&gt;" in page
    assert "Mia &lt;Tan&gt;" in page and "Mia <Tan>" not in page


def test_unvalidated_numbers_and_claims_carry_est():
    page = render_html(sample_doc(), "en")
    # The recovery tile and both claims citing the unvalidated recovery fact are tagged.
    assert page.count('class="est en"') >= 3
    doc = sample_doc()
    for f in doc["facts"]:
        f["validated"] = True
    assert 'class="est en"' not in render_html(doc, "en")


def test_fallback_section_is_marked_measured_only():
    page = render_html(sample_doc(), "en")
    assert "Measured numbers only" in page


def test_language_default_and_unknown_language():
    assert 'data-lang="zh"' in render_html(sample_doc(), "zh")
    assert 'data-lang="en"' in render_html(sample_doc(), "fr")


def test_auto_print_flag():
    assert 'data-print="1"' in render_html(sample_doc(), "en", auto_print=True)
    assert 'data-print="0"' in render_html(sample_doc(), "en")


def test_fonts_embedded_and_nothing_loaded_from_outside():
    page = render_html(sample_doc(), "en")
    assert "data:font/woff2;base64," in page
    assert not re.search(r'(src|href)="https?://', page)
    assert "fonts.googleapis" not in page
    # Missing font files: the page still renders, with the fallback stacks.
    assert "@font-face" not in render_html(sample_doc(), "en", font_dir="/no/such/dir")


def test_missing_data_leaves_tiles_and_charts_out():
    doc = sample_doc()
    doc["facts"] = []
    page = render_html(doc, "en")
    assert parse(page).bad == 0
    assert "Key numbers" not in page and "Shot mix" not in page and "court zones" not in page
    assert "Built on 0 measured facts" in page


@pytest.mark.parametrize("doc", [None, {}, [], {"by_lang": None, "facts": "x"},
                                 {"by_lang": {"en": {"game_plan": {"items": "x"}}}},
                                 {"by_lang": {"zh": {"header": {"sets": [[1], "x"]}}}},
                                 {"by_lang": {"en": {"header": {"sets": 5}}}},
                                 {"by_lang": {"en": {"game_plan": {"items": 5}, "caveats": {"items": 5}}}},
                                 {"by_lang": {"en": {"summary": {"claims": [{"text": "a", "evidence": 5}]},
                                                     "game_plan": {"items": [{"do": "x", "evidence": 5}],
                                                                   "training_focus": {"text": "y", "evidence": 5}}}}},
                                 {"facts": [{"id": ["x"]}, {"id": {"a": 1}}, 5, {"id": "ok", "value": 1}]},
                                 {"tables": {"effectiveness": {"you": {1: {}, "clear": 5}}, "openings": 5}}])
def test_total_on_odd_documents(doc):
    page = render_html(doc, "en")
    assert page.startswith("<!DOCTYPE html>") and parse(page).bad == 0


def test_generated_fallback_report_renders(tmp_path):
    """A real (all-fallback) report from the generator renders in both languages."""
    out = singles_dir(tmp_path)
    doc = generate(out, RECORD, STORE, cfg("http://127.0.0.1:9/v1"))
    for lang in ("en", "zh"):
        page = render_html(doc, lang)
        tree = parse(page)
        assert tree.bad == 0
        assert "Measured numbers only" in page


def test_fallback_label_follows_each_language():
    doc = sample_doc()
    doc["by_lang"]["en"]["scouting"]["llm"] = True
    doc["by_lang"]["zh"]["summary"]["llm"] = False
    page = render_html(doc, "en")
    head = page[page.index("01</span>"):page.index("Key numbers")]
    assert '<span class="en"></span><span class="zh" lang="zh-CN">仅列出测量数据</span>' in head
    assert "Measured numbers only" not in head
    scout = page[page.index("Scouting the opponent"):page.index("Caveats")]
    assert '<span class="en"></span><span class="zh" lang="zh-CN">仅列出测量数据</span>' in scout


def test_training_focus_citing_unvalidated_fact_has_est():
    doc = sample_doc()
    for lang in ("en", "zh"):
        doc["by_lang"][lang]["game_plan"]["training_focus"]["evidence"] = ["you.recovery_median_sec"]
    page = render_html(doc, "en")
    focus = page[page.index('class="focus"'):page.index("Report integrity")]
    assert 'class="est en"' in focus


def test_context_numbers_and_charts_tag_est():
    doc = sample_doc()
    for f in doc["facts"]:
        f["validated"] = f["id"] not in ("match.long_rally_share", "you.groups", "you.zone.mid")
    page = render_html(doc, "en")
    short = page[page.index("Short rallies") - 400:page.index("Short rallies")]
    assert 'class="est en"' in short
    groups = page[page.index("Stroke groups"):page.index("Stroke groups") + 400]
    assert 'class="est en"' in groups
    move = page[page.index("Movement · court"):page.index("Movement · court") + 400]
    assert 'class="est en"' in move


def test_empty_openings_left_out_and_few_note():
    doc = sample_doc()
    doc["tables"] = {"effectiveness": {}, "openings": {"total": 0, "complete": 0, "rows": []}}
    assert "Openings fully detected" not in render_html(doc, "en")
    doc["tables"]["openings"] = {"total": 6, "complete": 3, "won_by": {"you": 1, "opponent": 1},
                                 "neutral": 1, "insufficient": True, "rows": []}
    page = render_html(doc, "en")
    assert "Openings fully detected: 3 of 6" in page and "Fewer than 5 complete openings" in page


def test_fact_ids_in_model_text_hidden():
    doc = sample_doc()
    doc["by_lang"]["en"]["summary"]["claims"] = [claim("Defence high (you.mix.defence_share).", "x")]
    doc["by_lang"]["en"]["game_plan"]["items"][0]["why"] = "Because `you.zone.mid` says so."
    text = "".join(parse(render_html(doc, "en")).text)
    assert "you.mix.defence_share" not in text and "you.zone.mid" not in text
    assert "Defence high." in text and "Because says so." in text


def test_effectiveness_unknown_column_and_few_mark():
    doc = sample_doc()
    doc["tables"] = {"effectiveness": {"you": {"smash": {"effective": 1, "neutral": 1, "ineffective": 1,
                                                         "unknown": 2, "n": 5},
                                               "drop": {"effective": 1, "n": 2}}}}
    page = render_html(doc, "en")
    eff = page[page.index("Stroke effectiveness"):]
    row = eff[eff.index(">smash<"):eff.index(">smash<") + 400]
    assert re.findall(r'<td class="r">([^<]+)</td>', row)[:5] == ["1", "1", "1", "2", "5"]
    assert 'class="few"' in eff[eff.index(">drop<"):eff.index(">drop<") + 200]
    assert 'class="few"' not in eff[eff.index(">smash<"):eff.index(">smash<") + 60]
    assert "fewer than 5 attempts" in eff


def test_non_finite_fact_left_out():
    doc = sample_doc()
    for f in doc["facts"]:
        if f["id"] == "match.short_rally_share":
            f["value"] = float("nan")
        if f["id"] == "match.tempo_shots_per_sec":
            f["value"] = float("inf")
    page = render_html(doc, "en")
    text = "".join(parse(page).text).lower()
    assert "nan" not in text and "inf" not in text
    assert ">Short rallies<" not in page and ">Tempo<" not in page


def test_effectiveness_rate_column_over_judged_attempts():
    doc = sample_doc()
    doc["tables"] = {"effectiveness": {"you": {"smash": {"effective": 5, "neutral": 9, "ineffective": 0,
                                                         "unknown": 18, "n": 32},
                                               "lift": {"effective": 0, "unknown": 6, "n": 6}}}}
    eff = render_html(doc, "en")
    eff = eff[eff.index("Stroke effectiveness"):]
    smash = eff[eff.index(">smash<"):eff.index(">smash<") + 500]
    assert re.findall(r'<td class="r">([^<]+)</td>', smash)[:6] == ["5", "9", "0", "18", "32", "36%"]
    lift = eff[eff.index(">lift<"):eff.index(">lift<") + 500]
    assert re.findall(r'<td class="r">([^<]+)</td>', lift)[5] == "–"
    assert "unknown left out" in eff
