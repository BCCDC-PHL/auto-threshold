import logging
import subprocess
import sys

from auto_threshold.model import Config, SequencingRun

TIMEOUT_SECONDS = 600


class SamplesheetError(Exception):
    """
    A samplesheet couldn't be made for a sequencing run.
    """


def make_samplesheet(config: Config, sequencing_run: SequencingRun) -> str:
    """
    Make threshold's samplesheet for a sequencing run, with the script that comes with the pipeline. It finds the fastq files
    and the project of each sample, and looks up the projects in the sample types file. The files that it's given are read every time, so
    changes to them take effect right away.

    :param config: Application config.
    :type config: Config
    :param sequencing_run: The sequencing run.
    :type sequencing_run: SequencingRun
    :return: Contents of the samplesheet.
    :rtype: str
    :raises SamplesheetError: If the script fails. The message is the script's explanation.
    """
    command = [
        sys.executable, config.make_samplesheet_script, sequencing_run.directory,
        '--sample-types', config.sample_types_file,
    ]
    if config.default_sample_type:
        command += ['--default-sample-type', config.default_sample_type]
    if config.project_translations_file:
        command += ['--project-translations', config.project_translations_file]
    if config.control_patterns_file:
        command += ['--control-patterns', config.control_patterns_file]

    try:
        result = subprocess.run(list(map(str, command)), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as e:
        raise SamplesheetError(f"Timed out after {TIMEOUT_SECONDS} seconds") from e
    if result.returncode != 0:
        raise SamplesheetError(result.stderr.strip())

    # Besides its warnings (eg. samples with no fastq files), the script describes what it found.
    messages = result.stderr.splitlines()
    level = logging.WARNING if any(message.startswith('warning:') for message in messages) else logging.INFO
    logging.log(level, {
        "event_type": "samplesheet_created",
        "sequencing_run_id": sequencing_run.sequencing_run_id,
        "messages": messages,
    })

    return result.stdout
