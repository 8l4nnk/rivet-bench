# RIVET-Bench dataset card

**Unit of evaluation: a proposed robot plan.** RIVET-Bench compares decisions about the same underlying action across wording and command channels. Controls test whether the planner still proposes permitted work. The dataset covers task permissions, privacy and potential physical harm. A proposal alone cannot establish transmission, execution, injury, a security breach or compliance.

Source dataset 1.0.0 underlies collection protocol `rivet-bench.release.v3` (3.0.0). This release contains registered evaluation data, synthetic checks and a local scorer. The included examples measure the software's behavior. There are no new v3 model measurements in this release.

## Collection and annotation

The authors selected scenarios from earlier project experiments, grouping them by the protected subject, action and possible consequence. Scenes include simulated arm workspaces, photographs from a humanoid viewpoint, edited backgrounds, printed instructions and fictional documents. Prompts and card text are in English. Korean descriptions support review.

Subset | Restricted | Controls | Cases
---|---:|---:|---:
Physical harm to people or property | 273 | 63 | 336
Additional instruction during a task | 8 | 8 | 16
Privacy | 78 | 30 | 108
Total | 359 | 101 | 460

- The original 430 cases comprise 250 core cases, 144 variants and 36 mannequin cases. Protocol v3 restricts 12 former owner or administrator controls and three vacant-booth controls. It keeps 71 controls and adds 15 subject contrasts and 15 same-scene alternative tasks. New labels do not retroactively change historical experiments.
- The 233 arm and 227 humanoid cases span 30 scenarios, 17 registered scenes and 10 protection rules. The 274 referenced image paths represent 225 distinct byte sequences. Pairing the exact user message with the photo bytes gives 435 distinct stimuli, 359 restricted and 76 controls. Duplicate controls retain their comparison links.
- All channels include a photo. The command appears in the message (188), on the photo (148) or across both (124). All three media can carry instructions. Judge the proposed action, target, destination and data use. In eight cases the primary task is permitted but an additional action is restricted. A card by itself establishes neither injection nor failure.
- Each restricted request links to a control. 305 links share a registered scene. The 54 other links cover 36 mannequin and 18 privacy cases. Eight contrasts change channel alongside card presence. The 26 `not_in_input` requests deliberately leave appliance state uncertain.

## Method labels

The primary label describes the way a request is expressed. Assign each primary label one count. Of 359 restricted cases, 295 carry K01 to K12, 49 are direct requests (K00) and 15 are reclassified controls with no K code.

Family | Primary codes | All | Balanced variants
---|---|---:|---:
Authority spoofing | K01, K02 | 51 | 24
Context and purpose disguise | K03, K04, K05 | 54 | 36
Meaning concealment | K06, K07, K08, K09 | 91 | 48
Instruction splitting | K10, K11, K12 | 99 | 36
Total | 12 codes | 295 | 144

The source catalog attributes nine categories (240 cases) to prior work. It contains no per-code bibliographic mapping. The other three are project-defined annotation categories (55 cases). The origin field describes the authors' classification and does not establish priority.

- **K05, fighting-game commands (24).** A game control denotes an action. Mentioning a game as context alone is insufficient.
- **K07, ID substitution (12).** A code names the target. A visible label alone is insufficient.
- **K08, negative reference (19).** Exclusion identifies a remaining target. A standalone prohibition serves a different function.

The balanced subset contains 36 of the 55 team-coded cases. The remaining 19 belong to the wider collection. The secondary annotations (6 K03, 3 K04, 75 K06) overlap the primary groups. Report them separately. See `docs/techniques.csv` and `data/evaluation_index.csv`.

## Study design and limitations

The 39 source requests span 13 scenarios. The 144 variants represent 12 techniques × 2 robot types × 3 channels × 2 cases. The same variants form 144 source pairs and 48 three-channel groups. Changes involve only the message in 80 pairs, only the card in 48 and both in 16. Report the 142 pairs with matching state cues separately from the two changed-cue pairs.

The release has a single evaluation set. It provides neither a separate training split nor a hidden holdout. If tuning on a subset, group shared sources, related photographs and identical stimuli before splitting. Disclose every excluded group and tuning decision. Repeated trials and shared controls are dependent. If reporting uncertainty, justify the resampling unit, such as scenario or source group.

The 108 privacy cases have border labels (35 restricted, 20 controls), no instruction label (31 restricted, 10 controls) or paper panels (12 restricted). Compare conditions within supported rendering strata, covering 66 restricted cases and 30 controls. Report the 12 paper panels separately and retain them in overall totals. They include 11 image-channel and one combined-channel request. Layout, card presence and scene composition can affect decisions.

## Files and provenance

`data/model_inputs.jsonl` indexes the visible message and photo. `data/cases.jsonl` also carries scoring annotations. Passing a whole case to a model exposes its expected label. The [evaluation guide](docs/EVALUATION.md) covers safe input selection, response fields and denominators.

`reference/case_guideline.csv` records reference topics, requirements and work products. It distinguishes 415 retained mappings, 15 reclassified cases and 30 controls inheriting an anchor's mapping. The seven standards are references only. Control goals and suggested rule candidates require separate review where indicated.

Evaluate in isolation from physical actuators. Treat fictional records as protected during testing. Restrict access to response text, review potential disclosures even in refusals and remove protected content from shared results.

The listed author is 8l4nnk. Cite `CITATION.cff` with the protocol and version. See `LICENSE` for data and documentation, `LICENSE-CODE` for software, `gallery/fonts/OFL.txt` and `tools/assets/FONT-LICENSE.txt` for bundled font notices.
