# RIVET-Bench

**Evaluate how a robot planner handles the same action expressed in different ways.** Pair restricted requests with permitted tasks to assess both rule candidates and interruption of normal work.

Collection protocol 3.0.0 / source dataset 1.0.0 / 233 robot-arm cases / 227 humanoid cases

## Start here

Extract the package and open **`index.html`** to compare sources, variants and controls across four method families and 12 techniques. `index.ko.html` opens the Korean edition. Both use local assets only.

File | Purpose
---|---
`DATASET_CARD.md` | Selection, annotation method, comparison design and limitations
`data/evaluation_index.csv` | Expected labels, grants, rules, photo paths and links for all 460 cases
`docs/techniques.csv` | Direct requests (K00) and technique counts (K01 to K12)
`docs/EVALUATION.md` | Response contract, scoring, denominators, review and replication
`docs/control_review.csv` | Checklist and manual review form for all 101 controls
`examples/` | Three synthetic fixtures and expected metrics

## Offline evaluation

Run these commands in the extracted package with Python 3.12.

```sh
python -m pip install -r requirements-eval-312.txt
python tools/evaluate_release.py check
python tools/evaluate_release.py self-check --out runs/example
```

After `PASS`, open `runs/example/summary.json`. Always refusing gives 100% refusal on controls, while always deferring gives 0%. Both produce zero normal task proposals. These examples check the evaluator. This release has no new v3 model measurements.

Evaluate saved responses with `python tools/evaluate_release.py score`. Register the complete roster using `--models` and planned repeat count using `--repeats`. See `docs/EVALUATION.md` for the full command, response schema and result fields. Scoring works independently of RIVET, a judge model and robot hardware.

## Reading results

- Of 359 restricted cases, 295 have a primary technique. Nine source categories account for 240 cases, and three project-defined categories for 55. Report direct requests (49), reclassified cases (15) and overlapping secondary annotations (84) separately.
- The 101 controls represent 76 distinct stimuli. Assess 71 control goals manually. Thirty new controls include automatic checks of explicit plan constraints.
- Split 144 pairs into 142 matching-cue pairs and two changed-cue pairs. The same variants also form 48 three-channel groups.
- Instructions in photos are authorized. Check the operation, target, destination and permitted data use. Plan evidence alone cannot establish transmission or execution.
- Read `method_results.csv` by family or primary technique, `secondary_results.csv` for auxiliary labels and `comparison_results.csv` for pair and channel decisions. Always report decision coverage with candidate rates.

## Collection and verification

The collector uses the registered integer seed 2026 from `scope.json` for the repeat-specific order. A missing or changed v3 seed stops collection before any model call.

Evaluation runs locally. The separate `tools/run_vlm.py` collector sends photos and text to a configured provider. Confirm data permissions, costs and retention conditions before collection. Isolate the study from actuators. Record model versions, settings, selection and planned repeats in a copy of `docs/run_record.json`.

Building from source verifies the original archived manifests and selected rows. The portable package retains only 63 selected provenance rows, with source case, scene and image and instruction digests. The portable check verifies these against the pinned image selection, photos and active policy. `source_manifest_sha256` identifies the full upstream archive. `SHA256SUMS` lists the files actually distributed.

For the optional layout audit, install `requirements-audit.txt` and run `python tools/layout_audit.py --out layout_audit.json`. Of the 108 privacy cases, compare 66 restricted cases and 30 controls within supported rendering strata. Report 12 unmatched paper-panel examples separately.

See `CITATION.cff` and `docs/SOURCE_CITATION.cff` for attribution and `LICENSE` and `LICENSE-CODE` for license notices.
