# Model card layout (proposed, to agree with James)

A model is a csp pipeline folder whose `task` includes `inference`. It runs exactly like a pipeline
(run_questions, run_plan, run_submit, run_status, run_outputs, run_logs, run_control). Its `pipeline.yaml` carries
a `model_card` block. The Hub offers a model only if it comes from the shared install (`scope: bsr`
or `lab:<name>` after BSR review) and every field below is filled in (`cell_types` may be empty).

```yaml
id: bsr/example-model
name: Example model
version: 1.0.0
scope: bsr
engine: slurm
assay: bulk RNA-seq
task: [inference, gene-essentiality]     # "inference" marks it as a model; the rest is its task
organisms: [human]
description: One paragraph a person (and Claude) can choose by.
inputs: ...                              # as for any pipeline
params: ...
steps: ...
outputs: ...
model_card:
  predicts: Gene essentiality scores (0 to 1) for every protein-coding gene in a cell line.
  intended_use:
    organisms: [human]                   # checked against the dataset card; "any" allowed
    assays: [bulk RNA-seq]               # checked against the dataset card; "any" allowed
    cell_types: [cancer cell lines]      # shown to the person to check; not matched automatically
    inputs: Expression profile of one cell line (TPM).
  training_data: DepMap CRISPR screens (release, number of lines).
  validation: How it was validated, and the headline result.
  limits: Where it is known to do badly.
  citation: Paper or preprint, with DOI.
  licence: Licence of the model and its weights.
  approved_by: BSR reviewer name
  approved_on: 2026-12-16
```

What the Hub does with it:

- `infer_models` lists approved models with a complete card, and shows the whole card for one.
- `run_catalog` leaves models out (they are listed by `infer_models`).
- `run_plan` refuses a model that isn't approved or has an incomplete card. It warns when the
  dataset's organism or assay is outside `intended_use`, and shows `cell_types` for the person
  to check.
- `run_outputs` labels results as predictions from the model and version, and repeats the caution
  when the input was outside the intended use.
