# auto-threshold

Runs the [threshold](https://github.com/BCCDC-PHL/threshold) QC pipeline on Illumina and Oxford Nanopore sequencing runs, after they've been uploaded and have had their run-level QC check.

It's a service that scans for new sequencing runs repeatedly, and analyzes them one at a time. For each one, it makes the pipeline's samplesheet, using a small lookup table that says what type of samples each project has.
Results are written where [threshold-qc-collector](https://github.com/BCCDC-PHL/threshold-qc-collector) looks for them.

It's based on [auto-analysis-template](https://github.com/BCCDC-PHL/auto-analysis-template).

# Installation

```
conda create -n auto-threshold "python>=3.12" pip
conda activate auto-threshold
pip install -e .
```

It also needs:

- `nextflow`, and conda, docker or apptainer to run the pipeline with
- The `nf-bccdc-provenance` nextflow plugin, which must be built from threshold's repo (see its README)
- A clone of threshold, for its `scripts/make_samplesheet.py`. Use the same version as the pipeline

# Usage

```
auto-threshold --config config.json
```

Use `--once` to run a single scan and then exit.

# Configuration

Copy [`config_template.json`](config_template.json) and edit it. The config is reloaded before each scan and each analysis, so there's no need to restart after changing it.

| Config | Description |
|---|---|
| `run_parent_dirs` | List of directories that contain sequencing run directories. Subdirectories aren't searched, so if there's one for each instrument or year, list them all |
| `analysis_output_dir` | Results are written to `<analysis_output_dir>/<SEQUENCING_RUN_ID>/threshold-v0.1-output`. It's the collector's `analysis_by_run_dir` |
| `analysis_work_dir` | Directory for nextflow's work directories |
| `make_samplesheet_script` | Path to threshold's `scripts/make_samplesheet.py` |
| `sample_types_file` | Path to the lookup table of sample types (see below) |
| `default_sample_type` | Sample type for projects that aren't in the lookup table (default: `unknown`). `null` means that their sequencing runs aren't analyzed (see below) |
| `project_translations_file` | Path to a CSV of project IDs to replace, with `samplesheet_project_id` and `translated_project_id` columns (optional) |
| `control_patterns_file` | Path to a CSV of patterns that say which samples are controls (see below) (optional) |
| `excluded_runs_list` | Path to a file with one sequencing run ID per line. These aren't analyzed. Anything after a `#` or a comma is ignored (optional) |
| `nextflow_profile` | Profile to run the pipeline with (default: `conda`) |
| `nextflow_config` | Path to an extra nextflow config file, passed to the pipeline with `-c`. Use it for settings that are specific to your cluster (see below) (optional) |
| `conda_cache_dir`, `apptainer_cache_dir` | Where nextflow keeps conda environments and apptainer images (optional) |
| `scan_interval_seconds` | Time to wait between scans (default: 3600) |
| `analyze_runs_in_reverse_order` | Analyze the newest sequencing runs first (default: `false`) |
| `notification` | Settings for notification emails. See also `notification_config_template.json` |
| `pipelines` | The pipeline, its version and its parameters. Set `delete_work_dir` to `false` to keep its work directories, or `nextflow_version` to use a specific version of nextflow |

Use absolute paths in the pipeline's parameters. Always set `reference_genome_cache_dir`: by default it's in the work directory, which is deleted.

threshold doesn't have a release yet. Until it does, use a branch name as the version (eg. `main`, which writes to `threshold-main-output`). Nextflow doesn't update a branch that it's already downloaded, so run `nextflow pull BCCDC-PHL/threshold -r main` to update it.

## Resource limits

Use `nextflow_config` to tell the pipeline how much memory your largest node has. No task asks for more than this, including when it's retried:

```groovy
process {
    resourceLimits = [ memory: 180.GB ]
}
```

It must be more than kraken2 needs for your largest database, which is about the size of its `hash.k2d` + 10% + 8 GB.

## Sample types

`sample_types_file` has one row for each project (see [`sample_types_template.csv`](sample_types_template.csv)):

```csv
project_id,sample_type
routine_testing,isolate
environmental_surveillance,metagenomic
assay_development,skip
```

- The sample types are the ones that threshold supports: `isolate`, `metagenomic`, `amplicon_16s`, `amplicon_tiling`, `amplicon_targeted` or `unknown`. Use `skip` to leave a project's samples out.
- Samples from a project that isn't in the file, or with no project, are `unknown`. The pipeline assumes nothing about what those are: it does the read QC, removes host reads and identifies the species, but doesn't assemble them. A warning is logged with the names of the projects, which helps to find typos.
- If `default_sample_type` is `null`, a sequencing run that has any of those isn't analyzed. `make_samplesheet_failed` is logged, with the names of the projects. It's analyzed on the next scan after they've been added.
- Changing the file doesn't affect sequencing runs that have already been analyzed.
- If all of a sequencing run's projects are skipped, there's nothing to analyze, and the error is logged on every scan. Add the sequencing run to `excluded_runs_list` to stop that.

## Controls

`control_patterns_file` has the patterns for each project's positive and negative controls. They're regular expressions that have to match the whole sample ID:

```csv
project_id,pattern,control,expected_taxid
routine_testing,NTC-\d+,negative,
routine_testing,ATCC.*,positive,562
```

- `expected_taxid` is optional, for positive controls that aren't one of the project's expected species.
- A mistake in the file, such as an invalid pattern, stops all sequencing runs from being analyzed until it's fixed. `make_samplesheet_failed` is logged, with the reason.
- The controls that were found are logged with `samplesheet_created`, and so are projects that have patterns but no matching samples.
- It needs a version of `make_samplesheet_script` and of the pipeline that supports controls.

See [threshold's documentation](https://github.com/BCCDC-PHL/threshold/blob/main/docs/usage.md#controls) for the details.

## Other settings for each project

Expected species, reference genomes, databases and QC cutoffs for each project aren't in this file. threshold has its own files for those (eg. `project_expected_taxids`), which are set in the pipeline's `parameters`.

For QC cutoffs, set `qc_rules` to the path of a CSV file:

```json
"parameters": {
    "qc_rules": "/path/to/qc_rules.csv"
}
```

- It only needs rows for cutoffs that are different from the pipeline's defaults. A file with only the header is fine.
- Changes to the file apply to analyses that start after that. Sequencing runs that have already been analyzed aren't analyzed again.
- A mistake in the file makes every analysis fail when it starts. After fixing it, delete the output directory of each one that failed (it has an `analysis_failed.json`), because they aren't tried again automatically.
- To use the defaults, leave `qc_rules` out. Don't set it to `null`.

See [threshold's documentation](https://github.com/BCCDC-PHL/threshold/blob/main/docs/usage.md#qc-rules) for the format.

# Which sequencing runs are analyzed

A sequencing run is analyzed if:

- Its directory name is a NextSeq, MiSeq i100, GridION or PromethION run ID. MiSeq isn't supported, because `make_samplesheet.py` doesn't support it
- It contains `upload_complete.json` and `qc_check_complete.json`. The result of the QC check doesn't matter: sequencing runs that failed are analyzed too
- It isn't in the `excluded_runs_list`
- It hasn't been analyzed already with the same minor version of the pipeline

**This includes old sequencing runs**, so before starting the service for the first time, add any that you don't want analyzed to the `excluded_runs_list`.

# Outputs

These are added to the pipeline's outputs:

```
<analysis_output_dir>/<SEQUENCING_RUN_ID>/threshold-v0.1-output/
├── analysis_complete.json                 # See 'Analysis status'
├── qc_check_complete.json                 # Link to the run-level QC check
├── <SEQUENCING_RUN_ID>_samplesheet.csv    # The samplesheet that was used
└── <SEQUENCING_RUN_ID>_threshold_*        # Nextflow's log, report and timeline
```

# Logging

Logs are in [JSON Lines](https://jsonlines.org/) format, for compatibility with our [Genomics Services Monitor](https://github.com/BCCDC-PHL/genomics-services-monitor).

## Log files

By default, logs are written to stderr. Use `--log-file` to append them to a file instead, which is rotated at midnight.
Rotated logs are named with the date they cover (eg. `auto-threshold.log.jsonl.2026-10-05`). The last 90 are kept, which can be changed with `--log-retention-days`.

## Analysis status

One of these files in a pipeline's output directory records its status:

| File | Meaning | What happens next |
|---|---|---|
| `analysis_in_progress.json` | The pipeline is running | If the service is killed while it's running (eg. by a power failure), the output and work directories are deleted at the next scan, and the analysis is started again |
| `analysis_complete.json` | It completed | The work directory is deleted, unless `delete_work_dir` is `false` for the pipeline |
| `analysis_failed.json` | It failed. The file includes the exit status, the work directory and the end of nextflow's output | Both directories are kept for debugging. **Delete the output directory to try again** |

An output directory with none of these files is left alone, and the analysis is skipped.
Only run one instance of the service for each `analysis_output_dir`.

## Errors

If a sequencing run can't be analyzed for some other reason (eg. nextflow can't be started), it's logged as `analyze_sequencing_run_failed`, and tried again at the next scan.
If one of the `run_parent_dirs` is unavailable, it's logged as `scan_run_parent_dir_failed`, and the others are still scanned. If none of them are available, or a whole scan fails for some other reason, it's logged as `scan_failed`, and tried again after `scan_interval_seconds`.
If the config is invalid at startup, the service logs `load_config_failed` and exits with status 1. If it becomes invalid later, the last valid config is used.

Notification emails are sent when an analysis has completed, if `send_notification_emails` is `true` in the config.

## Shutdown

On `SIGINT` (Ctrl-C) or `SIGTERM`, a running pipeline is stopped, and its output and work directories are deleted so that the analysis is started again after a restart.
Nextflow is given 2 minutes to cancel its jobs. A second signal kills it immediately.

## Running as a service

[`systemd/auto-threshold.service`](systemd/auto-threshold.service) runs the tool as a systemd user service, using the [`systemd/start-auto-threshold`](systemd/start-auto-threshold) script to activate
the conda environment. `nextflow` must be on the `PATH` there too. The config is read from `~/.config/auto-threshold/config.json`. To install and start the service:

```
mkdir -p ~/bin ~/.config/systemd/user
cp systemd/start-auto-threshold ~/bin/
cp systemd/auto-threshold.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable auto-threshold
systemctl --user restart auto-threshold
```

For the service to run while the user isn't logged in, lingering must be enabled for the user (`loginctl enable-linger`).

# Development

```
python -m unittest
```

The tests use fake versions of nextflow and `make_samplesheet.py`, so they don't need threshold.
