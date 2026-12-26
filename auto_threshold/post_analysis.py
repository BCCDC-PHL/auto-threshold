import logging
import shutil

from auto_threshold.model import Analysis, Config


def post_analysis(config: Config, analysis: Analysis) -> None:
    """
    Perform post-analysis tasks for an analysis that has completed successfully: delete its work directory.

    :param config: Application config.
    :type config: Config
    :param analysis: The analysis
    :type analysis: Analysis
    :return: None
    :rtype: None
    """
    sequencing_run_id = analysis.sequencing_run.sequencing_run_id

    if analysis.pipeline.delete_work_dir:
        try:
            shutil.rmtree(analysis.work_dir)
            logging.info({
                "event_type": "analysis_work_dir_deleted",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": analysis.work_dir
            })
        except OSError as e:
            logging.error({
                "event_type": "delete_analysis_work_dir_failed",
                "sequencing_run_id": sequencing_run_id,
                "analysis_work_dir_path": analysis.work_dir,
                "error": str(e)
            })
    else:
        logging.info({
            "event_type": "skipped_deletion_of_analysis_work_dir",
            "sequencing_run_id": sequencing_run_id,
            "analysis_work_dir_path": analysis.work_dir
        })
