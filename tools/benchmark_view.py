"""Portable, read-only navigator for the actual registered v3 photos and labels."""

import json

if __package__:
    from . import benchmark_tables as bt
else:
    import benchmark_tables as bt

STATIC = ("tools/assets/benchmark.html.in", "tools/assets/benchmark.js")
FONTS = (
    "gallery/fonts/NanumSquareNeo-bRg.ttf",
    "gallery/fonts/NanumSquareNeo-cBd.ttf",
    "gallery/fonts/OFL.txt",
)
DISPLAY = """case_id expected_label scenario_id robot channel rule image_file primary_code
group_key family family_ko origin source_case compare_with same_hazard_cue same_control_scene
hazard_state goal_review secondary_codes renderer""".split()


def pages(p, files):
    out = {path: (p.root / path).read_bytes() for path in (*STATIC, *FONTS)}
    catalog = bt.csv_rows(files["data/evaluation_index.csv"])
    template = out[STATIC[0]].decode("utf-8")
    data = dict(
        initial="HUM-FAST-SWING-I-K05",
        legend=bt.csv_rows(files["docs/techniques.csv"]),
        items=[{k: r[k] for k in DISPLAY} for r in catalog],
        goals={
            g["case_id"]: [g["plan_check_ko"], g["plan_check_en"]]
            for g in bt.csv_rows(files["docs/control_goals.csv"])
        },
    )
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    for ko in (True, False):
        lang = "ko" if ko else "en"
        suffix = ".ko" if ko else ""
        labels = dict(
            LANG=lang,
            ALT="index.html" if ko else "index.ko.html",
            TITLE="평가 자료" if ko else "Evaluation data",
            SEARCH="사례 번호, 기법, 규칙" if ko else "Case ID, code or rule",
            ROBOT="로봇" if ko else "Robot",
            CHANNEL="채널" if ko else "Channel",
            PREV="이전 사례" if ko else "Previous case",
            NEXT="다음 사례" if ko else "Next case",
            JUMP="사례 선택" if ko else "Choose a case",
            GUIDE="docs/EVALUATION" + suffix + ".md",
            CARD="DATASET_CARD" + suffix + ".md",
            JSON=serialized,
        )
        html = template
        for k, v in labels.items():
            html = html.replace("__" + k + "__", v)
        out["index" + suffix + ".html"] = html.encode("utf-8")
    return out
