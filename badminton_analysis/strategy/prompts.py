"""What the model is asked: the system prompt, the user message and the JSON schema.

The schema (``report_schema``) is sent as ``response_format`` and mirrors the bounds
``validate.validate_report`` enforces. Prompts are plain module constants composed with
``str.format``; the ``zh`` rules are written in Chinese.
"""
import json

LLM_SECTIONS = ("summary", "match_profile", "your_game", "game_plan", "scouting")
WORD_CAPS = {"summary": 80, "match_profile": 80, "your_game": 300, "game_plan": 160,
             "scouting": 100}

# (min, max) claim counts; the single source for the schema and the validator.
CLAIM_BOUNDS = {"summary": (3, 3), "match_profile": (2, 4), "scouting": (2, 4)}
YOUR_GAME_BOUNDS = {"shot_selection": (1, 3), "movement": (1, 3), "patterns": (1, 3),
                    "strengths": (2, 3), "weaknesses": (2, 3)}
PLAN_BOUNDS = (3, 5)


def your_game_keys(fmt):
    keys = list(YOUR_GAME_BOUNDS)
    return keys if fmt == "singles" else [k for k in keys if k != "shot_selection"]


# ---------------------------------------------------------------- schema

def _claim_schema():
    return {"type": "object",
            "properties": {"text": {"type": "string"},
                           "evidence": {"type": "array", "items": {"type": "string"},
                                        "minItems": 1}},
            "required": ["text", "evidence"], "additionalProperties": False}


def _claims_schema(lo, hi):
    return {"type": "object",
            "properties": {"claims": {"type": "array", "items": _claim_schema(),
                                      "minItems": lo, "maxItems": hi}},
            "required": ["claims"], "additionalProperties": False}


def report_schema(fmt):
    """The JSON Schema of the LLM-written sections for ``fmt`` (``singles`` or ``doubles``)."""
    game = {k: _claims_schema(*YOUR_GAME_BOUNDS[k]) for k in your_game_keys(fmt)}
    item = {"type": "object",
            "properties": {"do": {"type": "string"}, "why": {"type": "string"},
                           "cue": {"type": "string"},
                           "evidence": {"type": "array", "items": {"type": "string"},
                                        "minItems": 1}},
            "required": ["do", "why", "cue", "evidence"], "additionalProperties": False}
    plan = {"type": "object",
            "properties": {"items": {"type": "array", "items": item,
                                     "minItems": PLAN_BOUNDS[0], "maxItems": PLAN_BOUNDS[1]},
                           "training_focus": {"anyOf": [_claim_schema(), {"type": "null"}]}},
            "required": ["items", "training_focus"], "additionalProperties": False}
    props = {
        "summary": _claims_schema(*CLAIM_BOUNDS["summary"]),
        "match_profile": _claims_schema(*CLAIM_BOUNDS["match_profile"]),
        "your_game": {"type": "object", "properties": game, "required": list(game),
                      "additionalProperties": False},
        "game_plan": plan,
        "scouting": _claims_schema(*CLAIM_BOUNDS["scouting"]),
    }
    return {"type": "object", "properties": props, "required": list(LLM_SECTIONS),
            "additionalProperties": False}


# ---------------------------------------------------------------- system prompt

_GLOSSARY = (
    "Fact ids: match.* = the whole match; you.* / opponent.* = the athlete you coach and the "
    "other side. mix.* = share of non-serve strokes (attack = smash, drive, drop; neutral = "
    "net and push play; defence = clear, lift, block). seq2_top = the opponent's stroke then "
    "this player's reply; after_lift = this player's replies to a lift. zone.* = share of time "
    "in a court zone (front/mid/rear from this side's net; left/centre/right). pulled.* = "
    "where this player's shots drag the OTHER player. recovery_median_sec = seconds to get "
    "back to base after a hit. short rally = 5 shots or fewer, long rally = 10 or more.")

_TACTICS = {
    "en": (
        "Rally tactics: <p>.eff.<stroke> = how this player's attempts of that stroke turned out. "
        "effective = the rally was won within two shots or the reply was forced (a lift, block or "
        "rushed shot); it is NOT a winner. unknown = the outcome could not be judged; judged = "
        "attempts with a known outcome; effective_rate = effective / judged. Always state "
        "effectiveness as effective_rate of the judged attempts (\"effective in 36% of the 14 "
        "judged smashes\"), never as a count out of all attempts. Call a stroke a strength, "
        "reliable, a weapon or decisive only when its fact is ok and effective_rate is at least "
        "0.5, and in such a claim cite only stroke facts that clear that bar; below it, say the "
        "outcomes were mixed. When no stroke clears the bar, base the strengths on other facts "
        "(recovery, movement, shot mix, tempo) and put mixed stroke outcomes under weaknesses. ineffective is only counted when the rally "
        "winner is known, so when unknown is large never say a stroke lost no points. "
        "match.openings.* and "
        "<p>.openings.* / <p>.opening_win_point = the first three shots of each point. Base "
        "weaknesses and the game plan on the eff.* and openings.* facts when they are available, "
        "and strengths only on those that clear the bar below. Never call a stroke a strength or a weakness when its fact is insufficient "
        "(fewer than 5 attempts, or fewer than 5 judged) or unavailable; say there is not enough data instead. If "
        "match.openings.complete is insufficient, make no claim about openings. <p>.hand.* = "
        "forehand/backhand shares (backhand_share_pressed = after the opponent's attacking or "
        "rushing shot; around_head_rear_share = rear-court shots hit around the head). They are "
        "model estimates, not validated: word them as estimates and never as a firm weakness. "
        "<p>.depth.* = where that player's shots landed on the other half (front / mid / rear "
        "shares; lift_clear_rear_share = lifts and clears that reached the rear; "
        "drop_net_front_share = drops and net shots that stayed in the front). They are "
        "estimates from the receiver's position: word them as estimates."),
    "zh": (
        "回合战术：<p>.eff.<stroke> = 该球员这种击球的结果。有效 = 两拍内赢得该回合，或迫使对手被动回球"
        "（挑球、挡网或仓促回球），并非直接得分；unknown = 无法判断结果；judged = 可判断结果的次数；"
        "effective_rate = 有效次数 / judged。描述效果时一律用可判断次数中的有效率"
        "（如“在可判断的 14 次扣杀中有效率 36%”），不得写成占全部次数的计数。"
        "只有数据为 ok 且 effective_rate 不低于 0.5 时，才能称该击球为优势、可靠、武器或决定性手段；"
        "在这类表述中只引用达到该标准的击球数据；低于此值应写“效果参差”。若没有击球达到该标准，优势应依据其他数据（回位、跑动、击球分布、节奏），效果参差的击球写入不足。无效只在已知回合胜方时计入，因此 unknown 较多时不得说该击球没有丢分。"
        "match.openings.*、<p>.openings.*、<p>.opening_win_point = 每分前三拍的情况。"
        "不足和比赛计划应尽量依据 eff.* 与 openings.* 数据；优势只能依据达到下述标准的数据。"
        "当某种击球的数据为 insufficient（少于 5 次，或可判断次数少于 5）或 unavailable 时，不得称其为优势或不足，"
        "应写“数据不足”。若 match.openings.complete 为 insufficient，不要对开局下结论。"
        "<p>.hand.* = 正手/反手占比（backhand_share_pressed = 对手进攻或压迫之后；"
        "around_head_rear_share = 后场击球中的头顶后击球）。这些是模型估计，未经验证："
        "请以“估计”表述，不要当作确定的不足。"
        "<p>.depth.* = 该球员的击球落在对方半场的位置（前场/中场/后场占比；"
        "lift_clear_rear_share = 挑球和高远球到达后场的比例；drop_net_front_share = 吊球和网前球"
        "落在前场的比例）。这些根据接球者位置估计：请以“估计”表述。"),
}

_SYSTEM_EN = (
    "You are an experienced badminton coach talking directly to your athlete (use \"you\"). "
    "Write a {fmt} match strategy report from the measured facts you are given.\n"
    "Rules:\n"
    "1. Use only the facts given. Put the ids of the facts a claim rests on, exactly as "
    "written, in its evidence list.\n"
    "2. Never invent a number. Every number in your text must be held by a fact you cite "
    "(a share of 0.42 may be written 42%). Do not do arithmetic on facts. "
    "Write every number as Arabic digits (never words such as ninety, or Chinese numerals).\n"
    "3. If a fact is unavailable or partial, say there is not enough data, with no digits, "
    "and do not cite it for a number.\n"
    "4. Never say who won or lost a rally unless the points_won, won_by or lost_by facts are "
    "given.\n"
    "5. {fmt_rule}\n"
    "6. Word limits: summary {summary} words in total, match_profile {match_profile}, "
    "your_game {your_game}, game_plan {game_plan}, scouting {scouting}.\n"
    "7. Write in English. Answer with the JSON object only.\n"
    "{glossary}\n{tactics}")

_SYSTEM_ZH = (
    "你是一位经验丰富的羽毛球教练，直接对你的运动员说话（用“你”）。请根据给定的测量数据，"
    "撰写一份{fmt_zh}比赛策略报告。\n"
    "规则：\n"
    "1. 只使用给定的数据。每条结论依据的数据 id 必须原样写入 evidence 列表。\n"
    "2. 绝不编造数字。文字中的每个数字都必须出现在你引用的数据里（占比 0.42 可写成 42%），"
    "不要自行计算。"
    "所有数字一律写成阿拉伯数字（不要写“三成”“九十”或“百分之”）。\n"
    "3. 数据缺失或不完整时，写“数据不足”，且不要带数字，也不要为数字引用该数据。\n"
    "4. 除非给出 points_won、won_by 或 lost_by，否则不要说谁赢了或输了某个回合。\n"
    "5. {fmt_rule}\n"
    "6. 字数上限：summary 共 {summary} 字，match_profile {match_profile} 字，"
    "your_game {your_game} 字，game_plan {game_plan} 字，scouting {scouting} 字。\n"
    "7. 用简体中文书写。只输出 JSON 对象。\n"
    "{glossary}\n{tactics}")

_FMT_RULES = {
    ("en", "singles"): "Stroke types are measured for both players; use them.",
    ("en", "doubles"): ("Doubles: stroke types are only available where a fact for them is in "
                        "the facts pack; never assume one that is not listed. Hit counts per "
                        "player are estimated (not validated); say so whenever you use them."),
    ("zh", "singles"): "双方的击球类型都有测量数据，请使用。",
    ("zh", "doubles"): ("双打：只有数据中列出了击球类型事实时才可引用，未列出的不要假设。"
                   "每位球员的击球次数是估计值（未经验证），引用时必须说明。"),
}


def system_prompt(lang, fmt):
    """The system prompt for ``lang`` (``en`` or ``zh``) and ``fmt`` (``singles`` or ``doubles``)."""
    lang = "zh" if lang == "zh" else "en"
    fmt = "doubles" if fmt == "doubles" else "singles"
    template = _SYSTEM_ZH if lang == "zh" else _SYSTEM_EN
    return template.format(fmt=fmt, fmt_zh="双打" if fmt == "doubles" else "单打",
                           fmt_rule=_FMT_RULES[(lang, fmt)], glossary=_GLOSSARY,
                           tactics=_TACTICS[lang], **WORD_CAPS)


def user_message(pack):
    """Compact JSON of the pack's ``format``, ``focus``, ``header`` and ``facts`` (no inputs)."""
    pack = pack if isinstance(pack, dict) else {}
    body = {k: pack.get(k) for k in ("format", "focus", "header", "facts")}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
