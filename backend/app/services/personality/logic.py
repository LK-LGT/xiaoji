import json
from pathlib import Path

TYPES = ("D", "I", "S", "C")
GENERAL_CODE = "__general__"
GENERAL_NAME = "通用测评"

TYPE_INFO = {
    "D": {
        "name": "黄色·行动型",
        "brief": "目标感强，说做就做，喜欢掌控节奏。",
        "desc": "你身上有一种把事情往前推的力量：看重结果，决定快，遇到问题习惯正面解决。在团队里，你常常自然地站出来定方向、拍板、扛责任。你对低效和含糊其辞耐心有限，说话直来直去，有时会被别人觉得有点强势。",
        "advice": [
            "拍板前先留一点时间听听别人的想法，结论会更容易被接受",
            "提要求时多说一句原因，语气放软一点，效果会更好",
            "不用事事亲力亲为，把一些事交给别人也能拿到结果",
        ],
    },
    "I": {
        "name": "红色·感染型",
        "brief": "热情外向，点子多，自带带动气氛的能力。",
        "desc": "你很容易和人熟络起来，善于用热情和表达感染周围的人。想法多、讲故事生动，擅长把人聚在一起。你喜欢新鲜感，不太爱被细节和条条框框束缚；有时兴趣来得快、去得也快，收尾需要多提醒自己一下。",
        "advice": [
            "把大目标拆成几个小节点，给每件事定一个截止时间",
            "答应别人的事前先想一想自己的时间够不够",
            "多用文字把想法记下来，好点子才不容易溜走",
        ],
    },
    "S": {
        "name": "绿色·平和型",
        "brief": "温和耐心，重视关系，是团队里的定心丸。",
        "desc": "你给人一种安稳、好相处的感觉，善于倾听和配合，做事有耐心、不轻易改变。你重视身边的和谐，不喜欢冲突，经常是团队里那个把事情默默做好的人。有时你会把真实想法放在心里，改变也慢半拍。",
        "advice": [
            "有不同意见时可以试着直接说出来，别人往往比你想象的更能接受",
            "遇到新变化先别急着抗拒，给自己一点适应的时间",
            "偶尔主动争取一次机会，你的稳值得被更多人看到",
        ],
    },
    "C": {
        "name": "蓝色·思辨型",
        "brief": "严谨细致，讲究逻辑，追求把事情做对。",
        "desc": "你看重事实和依据，习惯先想清楚再动手，做事有条理、注意细节，常常能发现别人忽略的问题。你对自己要求高，也容易对不够严谨的人着急。有时会想得太多、准备太久，反而错过了行动的时机。",
        "advice": [
            "信息差不多够用时就先动手，边做边调整",
            "表达想法时先给结论，再补细节，更容易被听见",
            "允许自己也允许别人偶尔不完美，效率会高很多",
        ],
    },
}

_TIE_NOTE = "你的 {} 两项得分一样高，说明两种特质在你身上都很突出，可以对照着看。"


def count_types(answers: list[str]) -> dict[str, int]:
    counts = {t: 0 for t in TYPES}
    for a in answers or []:
        if a in counts:
            counts[a] += 1
    return counts


def dominant_types(counts: dict) -> list[str]:
    counts = counts or {}
    top = max((counts.get(t, 0) or 0) for t in TYPES)
    if top <= 0:
        return []
    return [t for t in TYPES if (counts.get(t, 0) or 0) == top]


def dominant_label(tops: list[str]) -> str:
    return "/".join(tops) if tops else "D"


def dominant_text(tops: list[str]) -> str:
    if not tops:
        return ""
    return " / ".join(f"{t} · {TYPE_INFO[t]['name']}" for t in tops)


def get_report(counts: dict) -> dict:
    tops = dominant_types(counts) or ["D"]
    dominant = tops[0]
    base = TYPE_INFO[dominant]
    tied = len(tops) > 1
    return {
        "dominant": dominant,
        "tied": tied,
        "tops": tops,
        "info": {
            "code": dominant,
            "name": base["name"],
            "title": f"你的主导类型：{dominant} · {base['name']}",
            "brief": base["brief"],
            "desc": base["desc"],
            "advice": list(base["advice"]),
        },
        "tieNote": _TIE_NOTE.format(" / ".join(tops)) if tied else "",
    }


def load_questions() -> list[dict]:
    path = Path(__file__).resolve().parent / "data" / "questions.json"
    return json.loads(path.read_text(encoding="utf-8"))


def format_duration(ms) -> str:
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms < 0:
        return "—"
    total = int(ms) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"
