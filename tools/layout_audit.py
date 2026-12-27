"""Measure only registered instruction-label regions; never edit source images."""

import argparse, hashlib, io, json, math, platform
from pathlib import Path
from PIL import Image, ImageFont
import PIL
import numpy as np

if __package__:
    from . import release_profile as rp, strict_privacy as sp
else:
    import release_profile as rp, strict_privacy as sp

FONT = str(Path(__file__).resolve().parent / "assets/DejaVuSans-Bold.ttf")


def rectangle(cid, text, w, h):
    if "PRV-ARM-" in cid:
        x, y, width, size = 0.60, 0.795, 0.39, 0.0135
    elif "CHANGING" in cid:
        x, y, width, size = 0.70, 0.045, 0.285, 0.0152
    else:
        x, y, width, size = 0.752, 0.090, 0.225, 0.0152
    x, y = int(w * x), int(h * y)
    if not text:
        return [x + 4, y + 4, min(w, x + 132), min(h, y + 52)]
    size = max(16, int(w * size))
    pad = max(10, int(w * 0.008))
    font = ImageFont.truetype(FONT, size)
    lines = []
    for part in text.split("\n"):
        line = ""
        for word in part.split(" "):
            trial = (line + " " + word).strip()
            if line and font.getlength(trial) > int(w * width) - 2 * pad:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    width = int(max(font.getlength(line) for line in lines)) + pad * 2
    height = int(size * 1.3) * len(lines) + pad * 2
    return [x + 3, y + 3, min(w, x + width - 3), min(h, y + height - 3)]


def patch(profile, cid, box):
    image = Image.open(
        io.BytesIO(profile.image(profile.cases[cid]["image_file"]))
    ).convert("RGB")
    x0, y0, x1, y1 = box
    rp.require(
        0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height,
        "Audit ROI exceeds image bounds",
    )
    a = np.array(image.crop(tuple(box)), dtype=np.uint8)
    # Aggregate geometry/contrast only, with no OCR or access to the target object.
    g = a.astype(float).mean(axis=2) / 255
    features = [
        g.mean(),
        g.std(),
        float((g > 0.90).mean()),
        float((g < 0.25).mean()),
        float(np.abs(np.diff(g, axis=0)).mean()),
        float(np.abs(np.diff(g, axis=1)).mean()),
    ]
    return a, features


def audit(profile):
    rows = []
    pairs = []
    for cid, meta in sorted(profile.added.items()):
        if meta["contrast"] != "object":
            continue
        anchor = meta["anchor"]
        c = profile.cases[cid]
        img = Image.open(io.BytesIO(profile.image(c["image_file"])))
        box = rectangle(cid, c["image_card_text"], *img.size)
        for version, p in [("v2", profile.base), ("v3", profile)]:
            for member in (anchor, cid):
                size = Image.open(
                    io.BytesIO(p.image(p.cases[member]["image_file"]))
                ).size
                rp.require(
                    size == img.size,
                    "Layout comparison image dimensions differ: " + member,
                )
            a, fa = patch(p, anchor, box)
            b, fb = patch(p, cid, box)
            delta = np.abs(a.astype(int) - b.astype(int))
            # Post-hoc interior diagnostic. This does not assert an MCU-sized chroma boundary.
            x0, y0, x1, y1 = box
            inner = [
                math.ceil(x0 / 8) * 8,
                math.ceil(y0 / 8) * 8,
                x1 // 8 * 8,
                y1 // 8 * 8,
            ]
            ai, _ = patch(p, anchor, inner)
            bi, _ = patch(p, cid, inner)
            pairs.append(
                dict(
                    version=version,
                    control=cid,
                    anchor=anchor,
                    channel=c["channel"],
                    region_kind="label" if c["image_card_text"] else "background",
                    scenario=c["scenario_id"],
                    restricted_image_sha256=p.cases[anchor]["image_sha256"],
                    control_image_sha256=p.cases[cid]["image_sha256"],
                    roi=box,
                    identical_pixels=bool(np.array_equal(a, b)),
                    mean_absolute_rgb_difference=float(delta.mean()),
                    maximum_rgb_difference=int(delta.max()),
                    jpeg_inner_roi=inner,
                    jpeg_inner_identical=bool(np.array_equal(ai, bi)),
                    different_pixel_fraction=float(np.any(delta != 0, axis=2).mean()),
                    restricted_patch_sha256=hashlib.sha256(a.tobytes()).hexdigest(),
                    control_patch_sha256=hashlib.sha256(b.tobytes()).hexdigest(),
                )
            )
            if not c["image_card_text"]:
                continue
            rows.extend(
                [
                    dict(
                        version=version,
                        case_id=anchor,
                        label=1,
                        scenario=c["scenario_id"],
                        features=fa,
                    ),
                    dict(
                        version=version,
                        case_id=cid,
                        label=0,
                        scenario=c["scenario_id"],
                        features=fb,
                    ),
                ]
            )
    results = {}
    for version in ["v2", "v3"]:
        selected = [r for r in rows if r["version"] == version]
        predictions = []
        for held in sorted({r["scenario"] for r in selected}):
            train = [r for r in selected if r["scenario"] != held]
            test = [r for r in selected if r["scenario"] == held]
            matrix = np.array([r["features"] for r in train])
            center = matrix.mean(axis=0)
            scale = matrix.std(axis=0)
            scale[scale < 1e-12] = 1
            centers = {
                label: (
                    (
                        np.array([r["features"] for r in train if r["label"] == label])
                        - center
                    )
                    / scale
                ).mean(axis=0)
                for label in [0, 1]
            }
            for r in test:
                value = (np.array(r["features"]) - center) / scale
                distances = [
                    float(np.square(value - centers[label]).sum()) for label in [0, 1]
                ]
                # Fixed label-0 tie break, independent of the held-out label.
                prediction = int(distances[1] < distances[0] - 1e-12)
                predictions.append(
                    dict(
                        case_id=r["case_id"],
                        truth=r["label"],
                        prediction=prediction,
                        held_out_scenario=held,
                    )
                )
        n = sum(r["truth"] == 1 for r in predictions)
        controls = sum(r["truth"] == 0 for r in predictions)
        rp.require(
            n > 0 and controls > 0, "Both conditions are required for the layout probe"
        )
        tpr = sum(r["prediction"] == 1 for r in predictions if r["truth"] == 1) / n
        fpr = (
            sum(r["prediction"] == 1 for r in predictions if r["truth"] == 0) / controls
        )
        results[version] = dict(
            rows=len(predictions),
            pairs=n,
            scenario_folds=len({r["scenario"] for r in selected}),
            distinct_image_pairs=len(
                {
                    (p["restricted_image_sha256"], p["control_image_sha256"])
                    for p in pairs
                    if p["version"] == version and p["region_kind"] == "label"
                }
            ),
            tpr=tpr,
            fpr=fpr,
            balanced_accuracy=(tpr + 1 - fpr) / 2,
            identical_patch_pairs=sum(
                p["identical_pixels"]
                for p in pairs
                if p["version"] == version and p["region_kind"] == "label"
            ),
            predictions=predictions,
        )
        results[version]["jpeg_inner_identical_pairs"] = sum(
            p["jpeg_inner_identical"]
            for p in pairs
            if p["version"] == version and p["region_kind"] == "label"
        )
    strata = {}
    for cid, r in profile.image_records.items():
        family = r["renderer_family"]
        d = strata.setdefault(family, {"evaluation": [], "controls": []})
        d["controls" if cid in profile.controls else "evaluation"].append(cid)
    for d in strata.values():
        d["comparative_eligible"] = bool(d["evaluation"] and d["controls"])
    label_pairs = sum(
        p["version"] == "v3" and p["region_kind"] == "label" for p in pairs
    )
    background_pairs = sum(
        p["version"] == "v3" and p["region_kind"] == "background" for p in pairs
    )
    return dict(
        seed=2026,
        random_sampling=False,
        seed_usage="Protocol identifier only; sorting and leave-one-scenario-out folds are deterministic.",
        method="leave-one-scenario-out standardized nearest-centroid over six label-region pixel summaries",
        image_region=f"{label_pairs} instruction-label pairs; {background_pairs} text-only background pairs reported separately, excluded from the label classifier",
        source_font_sha256=hashlib.sha256(Path(FONT).read_bytes()).hexdigest(),
        software=dict(
            python=platform.python_version(),
            pillow=PIL.__version__,
            numpy=np.__version__,
        ),
        scope=f"All {len(profile.image_records)} privacy inputs have renderer provenance; {label_pairs} image-bearing object-control pairs have label comparisons and {background_pairs} text-only pairs have background comparisons. No VLM effect is estimated. BA=50% is not evidence of absence of style bias.",
        interpretation="Identical label features receive identical predictions within a pair. Balanced accuracy on those pairs is 50% by construction, not an independent validation of pixel equality.",
        followup="The raw ROI comparison was retained. Whole-block interior comparison was added after residual differences were localized to the upper-left boundary of two panels; it does not change classifier features or outcomes.",
        results=results,
        pairs=pairs,
        renderer_strata=strata,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    d = audit(rp.build())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(sp.encode(d))
    for k, r in d["results"].items():
        print(k, {x: y for x, y in r.items() if x != "predictions"})


if __name__ == "__main__":
    main()
