"""
Settings for the submission archive zip download.

The folder structure below a submission tag is defined here so it can be
adjusted without code changes. Each key is a folder name and each value is
either None (a leaf folder) or a nested dict of subfolders with the same
shape. The root folder of the archive is always the submission tag itself
and is therefore not part of this configuration.
"""

from functools import lru_cache
from typing import Dict, List, Optional

from pydantic import model_validator
from pydantic_settings import BaseSettings

from config.settings.env import get_env_file

DEFAULT_README_TEXT = """# {submission_tag}

## 📁 Folder Descriptions

### 📂 `01_study/`
Contains all documents related to the study design and project planning.
This includes the experimental design, ethical approvals, project proposals,
funding information, and any collaboration or data sharing agreements.

---

### 📂 `02_samples/`
Contains all information related to sample collection, preparation, and tracking.
This includes the master sample list with metadata, sample preparation logs,
quality control records, and storage condition documentation.

---

### 📂 `03_raw/`
> ⚠️ **READ-ONLY** — Contains original, unmodified instrument output files
> directly from the mass spectrometer or other instruments. These files must never be altered or
> deleted. Write-protection should be enforced at the NAS level.

This folder stores the direct instrument output in vendor-specific or
open formats such as `.raw`, `.mzML`,`.d` or `.mgf`, along with any
instrument acquisition logs.
The raw files might be removed to an archive. For this a log file must be written with 
the exact location and hash check.

---

### 📂 `04_processed/`
Contains the output from database search engines and preprocessing tools
such as MaxQuant, FragPipe, Proteome Discoverer, or DIA-NN.

Each search or processing run should be stored in its own clearly labeled
subfolder. Always include the parameter or configuration file used
alongside the results to ensure reproducibility.

---

### 📂 `05_results/`
Contains final outputs intended for sharing with the PI or for publication.
This includes statistical results, figures, tables, and summary reports
generated from the processed data.

---

### 📂 `06_pipeline/`
Contains all scripts, workflow files, and configuration files used for
data processing and analysis. Scripts should be clearly commented and
include information about the software versions used.

Dependencies and environment files should also be stored here so that the
analysis is reproducible.

---

### 📂 `07_analysis_note/`
A chronological record of analysis decisions, meeting notes, QC observations,
and any issues encountered during the project. This folder serves as the
project diary and should be updated regularly throughout the analysis.

---

### 📂 `zzz_archive/`
Contains deprecated, superseded, or preliminary files that are kept for
reference only. Files moved here should not be used in active analysis.
A brief note explaining why files were archived is recommended.
"""


class SubmissionArchive(BaseSettings):
    """
    Settings that describe the folder structure and root README of the
    per-submission archive zip.

    Parameters
    ----------
    enabled : bool
        Whether the archive download endpoint is available.
    folder_structure : dict
        Nested folder definition. Keys are folder names, values are None
        for leaf folders or a nested dict of subfolders.
    readme_text : str
        Markdown template placed as README.md at the archive root.
        The placeholder {submission_tag} is replaced with the submission tag.
    required_folders : list
        Folder paths (relative to the submission root, subfolders separated
        by "/") that must exist in folder_structure. The archive service
        places the generated files (submission report, sample list,
        proteome config) in these folders, so a missing entry would break
        the zip.
    """

    enabled: bool = True

    folder_structure: Dict[str, Optional[Dict]] = {
        "00_study": None,
        "01_samples": {
            "00_metadata": None,
            "01_preparation": None,
            "02_runlists": None
        },
        "02_raw_data": None,
        "03_processed": None,
        "04_results": None,
        "05_pipeline": None,
        "06_analysis_note": None,
        "zzz_archive": None,
    }

    readme_text: str = DEFAULT_README_TEXT

    required_folders: List[str] = [
        "00_study",
        "01_samples/00_metadata",
        "03_processed",
    ]

    @model_validator(mode="after")
    def validate_required_folders(self) -> "SubmissionArchive":
        """Ensures every required folder path exists in folder_structure."""
        missing = [path for path in self.required_folders if not self._folder_exists(path)]
        if missing:
            raise ValueError(
                "Submission archive settings: folder_structure is missing the "
                f"required folders: {', '.join(missing)}"
            )
        return self

    def _folder_exists(self, path: str) -> bool:
        """Checks whether a '/'-separated folder path exists in folder_structure."""
        structure: Optional[Dict] = self.folder_structure
        parts = path.strip("/").split("/")
        for part in parts:
            if not isinstance(structure, dict) or part not in structure:
                return False
            structure = structure[part]
        return True

    class Config:
        env_file = get_env_file()
        case_sensitive = False
        extra = "ignore"


@lru_cache()
def get_submission_archive_settings():
    """
    Return SubmissionArchive settings using caching
    (env file is otherwise loaded everytime.)
    """
    return SubmissionArchive()
