import logging
import os
import re
import threading

from pathlib import Path
from typing import Iterator, Optional

from auto_threshold.analysis import QC_CHECK_FILENAME, clean_up_interrupted_analysis, get_analysis_status, run_analysis
from auto_threshold.instrument import determine_instrument_type, sequencing_run_id_sort_key
from auto_threshold.model import AnalysisStatus, Config, SequencingRun
from auto_threshold.notification import send_notification_email
from auto_threshold.post_analysis import post_analysis
from auto_threshold.pre_analysis import check_analysis_dependencies_complete, prepare_analysis
from auto_threshold.samplesheet import SamplesheetError, make_samplesheet

# Written to the sequencing run directory once all of its files are there.
UPLOAD_COMPLETE_FILENAME = 'upload_complete.json'


def load_excluded_runs(path: Optional[Path]) -> set[str]:
    """
    Load the IDs of sequencing runs that shouldn't be analyzed. There's one on each line, and anything after a `#` or a
    comma is ignored, so the same file can be used for threshold-qc-collector.

    :param path: Path to the list, or None if there isn't one.
    :type path: Optional[Path]
    :return: Sequencing run IDs.
    :rtype: set[str]
    """
    if path is None:
        return set()
    with open(path, 'r', encoding='utf-8-sig') as f:
        sequencing_run_ids = {re.split('[#,]', line, maxsplit=1)[0].strip() for line in f}

    return sequencing_run_ids - {''}


def list_run_directories(config: Config) -> list[os.DirEntry]:
    """
    List everything in the `run_parent_dirs`, in date order. If one of them can't be read (eg. network storage that's
    temporarily unavailable), an error is logged and the others are still scanned.

    :param config: Application config.
    :type config: Config
    :return: Directory entries.
    :rtype: list[os.DirEntry]
    :raises OSError: If none of the `run_parent_dirs` can be read.
    """
    subdirs = []
    errors = []
    for run_parent_dir in config.run_parent_dirs:
        try:
            with os.scandir(run_parent_dir) as entries:
                subdirs += entries
        except OSError as e:
            logging.error({"event_type": "scan_run_parent_dir_failed", "run_parent_dir": run_parent_dir, "error": str(e)})
            errors.append(e)
    if len(errors) == len(config.run_parent_dirs):
        raise errors[0]

    return sorted(subdirs, key=lambda entry: sequencing_run_id_sort_key(entry.name), reverse=config.analyze_runs_in_reverse_order)


def find_sequencing_runs(config: Config) -> Iterator[Optional[SequencingRun]]:
    """
    Find all sequencing runs in the `run_parent_dirs` that have been uploaded, and have had their run-level QC check. The
    result of the check doesn't matter: sequencing runs that failed are analyzed too.

    :param config: Application config.
    :type config: Config
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[SequencingRun]]
    """
    excluded_runs = load_excluded_runs(config.excluded_runs_list)

    for subdir in list_run_directories(config):
        sequencing_run_id = subdir.name
        directory = Path(subdir.path)
        instrument_type = determine_instrument_type(sequencing_run_id)

        conditions_checked = {
            "is_directory": subdir.is_dir(),
            "matches_sequencing_run_id_format": instrument_type is not None,
            "not_excluded": sequencing_run_id not in excluded_runs,
            "upload_complete": (directory / UPLOAD_COMPLETE_FILENAME).exists(),
            "qc_check_complete": (directory / QC_CHECK_FILENAME).exists(),
        }

        if all(conditions_checked.values()):
            logging.debug({
                "event_type": "run_directory_found",
                "sequencing_run_id": sequencing_run_id,
                "run_directory_path": directory,
            })
            yield SequencingRun(
                sequencing_run_id=sequencing_run_id,
                directory=directory,
                instrument_type=instrument_type,
            )
        else:
            logging.debug({
                "event_type": "directory_skipped",
                "run_directory_path": directory,
                "conditions_checked": conditions_checked,
            })
            yield None


def scan(config: Config) -> Iterator[Optional[SequencingRun]]:
    """
    Find all sequencing runs that are ready to be analyzed.

    :param config: Application config.
    :type config: Config
    :return: A sequencing run to analyze, or None
    :rtype: Iterator[Optional[SequencingRun]]
    """
    logging.info({"event_type": "scan_start"})
    yield from find_sequencing_runs(config)


def analyze_sequencing_run(config: Config, sequencing_run: SequencingRun, stop: threading.Event) -> None:
    """
    Analyze a sequencing run with each pipeline that is defined in the config. Skips any analyses that have already
    been completed, or have failed. If an analysis was interrupted, it's started again.

    Some pipelines may specify that they depend on the outputs of another through their 'dependencies' config.
    For those pipelines, we confirm that all of the upstream analyses that we depend on are complete, or
    the analysis will be skipped.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run to be analyzed.
    :type sequencing_run: SequencingRun
    :param stop: Event that is set when a shutdown has been requested.
    :type stop: threading.Event
    :return: None
    :rtype: None
    """
    sequencing_run_id = sequencing_run.sequencing_run_id
    completed_analysis = None

    for pipeline in config.pipelines:
        if stop.is_set():
            return

        analysis = prepare_analysis(config, sequencing_run, pipeline)
        if not analysis:
            logging.error({"event_type": "prepare_analysis_failed", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})
            return
        logging.debug({"event_type": "prepare_analysis_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})

        status = get_analysis_status(analysis)
        if status == AnalysisStatus.complete:
            logging.debug({"event_type": "analysis_already_complete", "sequencing_run_id": sequencing_run_id, "pipeline_name": pipeline.name})
            continue
        if status == AnalysisStatus.interrupted:
            clean_up_interrupted_analysis(analysis)
            status = AnalysisStatus.not_started

        conditions_checked = {
            'pipeline_dependencies_met': check_analysis_dependencies_complete(config, analysis),
            'analysis_not_already_started': status == AnalysisStatus.not_started,
        }
        if not all(conditions_checked.values()):
            logging.warning({
                "event_type": "analysis_skipped",
                "pipeline_name": pipeline.name,
                "pipeline_version": pipeline.version,
                "pipeline_dependencies": [dependency.pipeline_name for dependency in pipeline.dependencies],
                "sequencing_run_id": sequencing_run_id,
                "conditions_checked": conditions_checked,
                "analysis_status": status,
                "analysis_output_dir": analysis.outdir,
            })
            continue

        try:
            analysis.samplesheet = make_samplesheet(config, sequencing_run)
        except SamplesheetError as e:
            # Usually something for a person to fix (eg. a new project that isn't in the sample types file). Nothing
            # has been written, so it's tried again on the next scan.
            logging.error({
                "event_type": "make_samplesheet_failed",
                "sequencing_run_id": sequencing_run_id,
                "pipeline_name": pipeline.name,
                "error": str(e),
            })
            continue

        if run_analysis(config, analysis, stop) == AnalysisStatus.complete:
            completed_analysis = analysis
            post_analysis(config, analysis)

    if completed_analysis and config.notification.get('send_notification_emails', False):
        try:
            send_notification_email(completed_analysis, config.notification)
        except Exception:
            # The analyses themselves are fine, so carry on.
            logging.exception({"event_type": "send_notification_email_failed", "sequencing_run_id": sequencing_run_id})
