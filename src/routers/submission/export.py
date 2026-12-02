"""
Router for exporting submission metadata to markdown format.
"""

import traceback

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, PlainTextResponse

from config.settings.submission_archive import get_submission_archive_settings
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC

from config.models.user import UserModel
from config.exceptions.HTTPExceptions import tag_not_found

from services.users import get_user_from_token, is_user_at_least_curator
from services.export_submissions import export_submission_to_markdown
from services.submission import check_submission_access
from services.submission_archive import build_submission_archive_zip


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api",
    tags=["Submission", "Export"],
)


def _check_access(submission_tag: str, user: UserModel, db: DatabaseABC) -> None:
    """Raises if the submission does not exist or the user has no access."""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)


def _build_markdown(submission_tag: str, db: DatabaseABC, **include_flags) -> str:
    """Builds the markdown export and converts failures into a 500."""
    try:
        return export_submission_to_markdown(submission_tag=submission_tag, db=db, **include_flags)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Failed to export submission metadata: {str(e)}"
        )


@router.get("/submissions/{submission_tag}/export/md",
            summary="Export submission metadata as markdown.",
            response_class=PlainTextResponse)
def export_submission_md(
    submission_tag: str,
    include_condition_applications: bool = True,
    include_protocols: bool = True,
    include_protocol_text: bool = True,
    include_runlist: bool = True,
    include_samples: bool = True,
    include_metatext: bool = True,
    include_timeline: bool = True,
    include_modular_procedures: bool = True,
    user: UserModel = Depends(get_user_from_token),
    db: DatabaseABC = Depends(get_db)
) -> PlainTextResponse:
    """
    Export submission metadata to markdown format.

    This endpoint returns all metadata associated with a submission as markdown text,
    including:
    - Title, state, creation date
    - Researchers (creator and collaborators)
    - Research aim and other metatexts
    - Condition applications
    - Samples (incl. genotypes)
    - Protocols
    - Run lists
    - Workflow modules and their executions (plate mappings, per-well values, state histories)
    - State history and timeline events

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to export
    include_condition_applications : bool, optional
        Whether to include condition applications, by default True
    include_protocols : bool, optional
        Whether to include protocols, by default True
    include_protocol_text : bool, optional
        Whether to include the full text of protocols, by default True
    include_runlist : bool, optional
        Whether to include run lists, by default True
    include_samples : bool, optional
        Whether to include samples, by default True
    include_metatext : bool, optional
        Whether to include the research aim and other metatexts, by default True
    include_timeline : bool, optional
        Whether to include the state history and timeline events, by default True
    include_modular_procedures : bool, optional
        Whether to include the workflow modules (facility SOP chain) and the procedure
        executions of the submission's samples, by default True
    user : UserModel, optional
        The user making the request, by default Depends(get_user_from_token)

    Returns
    -------
    PlainTextResponse
        The markdown content of the submission metadata

    Raises
    ------
    tag_not_found
        If the submission does not exist
    HTTPException
        403 if the user does not have access, 500 if the export fails
    """
    _check_access(submission_tag, user, db)

    markdown_content = _build_markdown(
        submission_tag,
        db,
        include_condition_applications=include_condition_applications,
        include_protocols=include_protocols,
        include_protocol_text=include_protocol_text,
        include_runlist=include_runlist,
        include_samples=include_samples,
        include_metatext=include_metatext,
        include_timeline=include_timeline,
        include_modular_procedures=include_modular_procedures,
    )
    return PlainTextResponse(markdown_content, media_type="text/markdown; charset=utf-8")


@router.get("/submissions/{submission_tag}/export/md/file",
            summary="Download submission metadata as markdown file.")
def download_submission_md_file(
    submission_tag: str,
    include_condition_applications: bool = True,
    include_protocols: bool = True,
    include_protocol_text: bool = True,
    include_runlist: bool = True,
    include_samples: bool = True,
    include_metatext: bool = True,
    include_timeline: bool = True,
    include_modular_procedures: bool = True,
    user: UserModel = Depends(get_user_from_token),
    db: DatabaseABC = Depends(get_db),
) -> Response:
    """
    Download submission metadata as a markdown file.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to export
    include_condition_applications : bool, optional
        Whether to include condition applications, by default True
    include_protocols : bool, optional
        Whether to include protocols, by default True
    include_protocol_text : bool, optional
        Whether to include the full text of protocols, by default True
    include_runlist : bool, optional
        Whether to include run lists, by default True
    include_samples : bool, optional
        Whether to include samples, by default True
    include_metatext : bool, optional
        Whether to include the research aim and other metatexts, by default True
    include_timeline : bool, optional
        Whether to include the timeline (state history), by default True
    user : UserModel, optional
        The user making the request, by default Depends(get_user_from_token)
    db : DatabaseABC, optional
        The database, by default Depends(get_db)

    Returns
    -------
    Response
        A downloadable markdown file with the submission metadata

    Raises
    ------
    tag_not_found
        If the submission does not exist
    HTTPException
        403 if the user does not have access, 500 if the export fails
    """
    _check_access(submission_tag, user, db)

    markdown_content = _build_markdown(
        submission_tag,
        db,
        include_condition_applications=include_condition_applications,
        include_protocols=include_protocols,
        include_protocol_text=include_protocol_text,
        include_runlist=include_runlist,
        include_samples=include_samples,
        include_metatext=include_metatext,
        include_timeline=include_timeline,
        include_modular_procedures=include_modular_procedures,
    )

    filename = f"submission_{submission_tag}.md"
    return Response(
        content=markdown_content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/submissions/{submission_tag}/archive",
            summary="Download the submission folder structure as zip archive.",
            response_class=Response)
def download_submission_archive(
    submission_tag: str,
    user: UserModel = Depends(is_user_at_least_curator),
    db: DatabaseABC = Depends(get_db),
) -> Response:
    """
    Download the per-submission archive zip for organising files on the server.

    The archive contains a root folder named after the submission tag with
    the configured subfolder structure, a README describing the folders and
    the submission state report at the moment of the download. README and
    report are provided as markdown and self-contained HTML files.

    Only curators and admins can download the archive.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission
    user : UserModel, optional
        The user making the request, by default Depends(is_user_at_least_curator)
    db : DatabaseABC, optional
        The database, by default Depends(get_db)

    Returns
    -------
    Response
        A downloadable zip file named after the submission tag

    Raises
    ------
    tag_not_found
        If the submission does not exist
    HTTPException
        403 if the user is not a curator, 500 if the archive cannot be built
    """
    _check_access(submission_tag, user, db)

    if not get_submission_archive_settings().enabled:
        raise HTTPException(status_code=404, detail="Submission archive download is disabled")

    try:
        zip_content = build_submission_archive_zip(submission_tag=submission_tag, db=db)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Failed to build the submission archive: {str(e)}"
        )

    return Response(
        content=zip_content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{submission_tag}.zip"'},
    )