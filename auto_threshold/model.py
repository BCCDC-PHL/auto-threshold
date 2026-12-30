from dataclasses import MISSING, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import Optional

MAX_SCAN_INTERVAL_SECONDS = 365 * 24 * 3600


class SequencingPlatform(StrEnum):
    """
    Sequencing platform ('illumina' or 'nanopore')
    """
    illumina = "illumina"
    nanopore = "nanopore"


class InstrumentType(StrEnum):
    """
    Instrument type
    """
    i100 = "i100"
    nextseq = "nextseq"
    gridion = "gridion"
    promethion = "promethion"

    @property
    def platform(self) -> SequencingPlatform:
        if self in (InstrumentType.gridion, InstrumentType.promethion):
            return SequencingPlatform.nanopore
        return SequencingPlatform.illumina


def _output_dirname(pipeline_name: str, pipeline_version: str) -> str:
    """
    Name of a pipeline's output directory. Eg: 'routine-assembly-v0.4-output'
    """
    short_name = pipeline_name.split('/')[1]
    minor_version = pipeline_version.rsplit('.', 1)[0]
    return f"{short_name}-{minor_version}-output"


@dataclass
class PipelineDependency:
    """
    Another pipeline that must have completed before a pipeline is run.
    """
    pipeline_name: str
    pipeline_version: str

    @property
    def output_dirname(self) -> str:
        return _output_dirname(self.pipeline_name, self.pipeline_version)


@dataclass
class Pipeline:
    """
    A pipeline to analyze sequencing runs with, as defined in the config. Not modified by analyses.

    `name` is the pipeline's GitHub repository (eg. 'BCCDC-PHL/routine-assembly').
    `parameters` are the ones that are the same for every sequencing run. They're the starting point
    for the parameters of each `Analysis`.
    """
    name: str
    version: str
    dependencies: list[PipelineDependency] = field(default_factory=list)
    parameters: dict[str, object] = field(default_factory=dict)
    delete_work_dir: bool = True
    # Version of nextflow to use (NXF_VER). By default, whichever one is installed.
    nextflow_version: Optional[str] = None

    def __post_init__(self):
        if self.name.count('/') != 1:
            raise ValueError(f"Invalid pipeline name: {self.name!r} (expected '<owner>/<repository>')")
        self.dependencies = [d if isinstance(d, PipelineDependency) else PipelineDependency(**d) for d in self.dependencies or []]

    @property
    def short_name(self) -> str:
        return self.name.split('/')[1]

    @property
    def output_dirname(self) -> str:
        return _output_dirname(self.name, self.version)


@dataclass
class Config:
    """
    Main application config.

    Fields without a default are required. Keys in the config file that don't have a field here are
    ignored, so add a field for any that your tool needs.
    """
    run_parent_dirs: list[Path]
    analysis_output_dir: Path
    analysis_work_dir: Path
    # threshold's `scripts/make_samplesheet.py`, and the lookup table that it needs
    make_samplesheet_script: Path
    sample_types_file: Path
    pipelines: list[Pipeline]
    # Sample type for projects that aren't in `sample_types_file`, and samples that have no project. If it's None,
    # sequencing runs that have any of those aren't analyzed until they're added.
    default_sample_type: Optional[str] = 'unknown'
    project_translations_file: Optional[Path] = None
    # Which samples are controls, by patterns that match their IDs
    control_patterns_file: Optional[Path] = None
    excluded_runs_list: Optional[Path] = None
    nextflow_profile: str = 'conda'
    # Extra nextflow config file (`-c`), eg. for the cluster's resource limits.
    nextflow_config: Optional[Path] = None
    conda_cache_dir: Optional[Path] = None
    apptainer_cache_dir: Optional[Path] = None
    scan_interval_seconds: float = 3600
    analyze_runs_in_reverse_order: bool = False
    notification: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.run_parent_dirs, list):
            raise ValueError("run_parent_dirs must be a list")
        self.run_parent_dirs = [Path(run_parent_dir).absolute() for run_parent_dir in self.run_parent_dirs]
        for name in ['analysis_output_dir', 'analysis_work_dir', 'make_samplesheet_script', 'sample_types_file']:
            setattr(self, name, Path(getattr(self, name)).absolute())
        for name in ['project_translations_file', 'control_patterns_file', 'excluded_runs_list', 'nextflow_config', 'conda_cache_dir', 'apptainer_cache_dir']:
            value = getattr(self, name)
            setattr(self, name, Path(value).absolute() if value else None)
        self.pipelines = [p if isinstance(p, Pipeline) else Pipeline(**p) for p in self.pipelines]
        self.scan_interval_seconds = float(self.scan_interval_seconds)
        # Also false for NaN
        if not 0 < self.scan_interval_seconds <= MAX_SCAN_INTERVAL_SECONDS:
            raise ValueError(f"Invalid scan_interval_seconds: {self.scan_interval_seconds}")

    @classmethod
    def from_dict(cls, data: dict):
        """
        :raises ValueError: If a required key is missing or empty.
        """
        required = [f.name for f in fields(cls) if f.default is MISSING and f.default_factory is MISSING]
        missing = [name for name in required if not data.get(name)]
        if missing:
            raise ValueError(f"Missing required config keys: {', '.join(missing)}")

        valid_fields = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in valid_fields})


@dataclass
class SequencingRun:
    """
    A sequencing run that is ready to be analyzed. `directory` is where the sequencer wrote its output.
    """
    sequencing_run_id: str
    directory: Path
    instrument_type: InstrumentType

    @property
    def platform(self) -> SequencingPlatform:
        return self.instrument_type.platform


class AnalysisStatus(StrEnum):
    """
    Status of an analysis, determined from the files in its output directory.
    """
    # There is no output directory.
    not_started = "not_started"
    # It's being run by another process, or was started on another host.
    in_progress = "in_progress"
    # It completed successfully.
    complete = "complete"
    # It failed. The output directory must be deleted for it to be tried again.
    failed = "failed"
    # It was started by this service, which was then stopped (eg. by a power failure).
    interrupted = "interrupted"
    # There is an output directory, but no record of its status.
    unknown = "unknown"


@dataclass
class Analysis:
    """
    One pipeline, applied to one sequencing run.

    `parameters` are passed to the pipeline as command-line flags. A parameter with no value is
    passed as a flag on its own.
    """
    sequencing_run: SequencingRun
    pipeline: Pipeline
    outdir: Path
    work_dir: Path
    parameters: dict[str, object] = field(default_factory=dict)
    # Contents of the samplesheet, which is written to `samplesheet_path` when the analysis starts.
    samplesheet: str = ''

    @property
    def samplesheet_path(self) -> Path:
        return self.outdir / f"{self.sequencing_run.sequencing_run_id}_samplesheet.csv"

    def _nextflow_file(self, suffix: str) -> Path:
        return self.outdir / f"{self.sequencing_run.sequencing_run_id}_{self.pipeline.short_name}_{suffix}"

    @property
    def report_path(self) -> Path:
        return self._nextflow_file('report.html')

    @property
    def timeline_path(self) -> Path:
        return self._nextflow_file('timeline.html')

    @property
    def log_path(self) -> Path:
        return self._nextflow_file('nextflow.log')
