from fastapi import APIRouter, Depends
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import List

from config.models.user import UserModel
from config.models.submissions.sequences import SubmissionSequenceModel, SubmissionSequenceResponseModel

from services.users import get_user_from_token, is_creator_of_submission_or_curator
from services.submission import check_submission_access


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/submissions",
    tags=["Submission"],
    )


@router.get("/{submission_tag}/sequences", response_model=List[SubmissionSequenceResponseModel])
def get_submission_sequences(submission_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)):
    """Returns the sequences attached to a submission via HAS_SEQUENCE."""
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    return db.sequences.get_submission_sequences(submission_tag=submission_tag)


@router.post("/{submission_tag}/sequences", response_model=List[str])
def add_sequences_to_submission(submission_tag: str, sequences: List[SubmissionSequenceModel], user: UserModel = Depends(is_creator_of_submission_or_curator), db: DatabaseABC = Depends(get_db)):
    """Adds sequences (e.g. transgenes without a UniProt entry) to a submission.
    Only the creator of the submission and curators may add sequences. Only amino
    acid characters are allowed. The same sequence is only stored once."""
    tags = []
    for sequence in sequences:
        tag = db.sequences.add_to_submission(submission_tag=submission_tag, sequence=sequence.sequence, user_tag=user.tag, name=sequence.name)
        if tag is not None:
            tags.append(tag)
    return tags


@router.patch("/{submission_tag}/sequences/{sequence_tag}")
def update_sequence_name(submission_tag: str, sequence_tag: str, name: str, user: UserModel = Depends(is_creator_of_submission_or_curator), db: DatabaseABC = Depends(get_db)) -> bool:
    """Updates the name of a sequence attached to a submission. Only the creator of
    the submission and curators may rename sequences."""
    return db.sequences.set_name(submission_tag=submission_tag, sequence_tag=sequence_tag, name=name)


@router.delete("/{submission_tag}/sequences/{sequence_tag}")
def remove_sequence_from_submission(submission_tag: str, sequence_tag: str, user: UserModel = Depends(is_creator_of_submission_or_curator), db: DatabaseABC = Depends(get_db)) -> bool:
    """Removes a sequence from a submission. Only the creator of the submission and
    curators may remove sequences. The sequence node itself is kept since it may be
    shared with other submissions."""
    return db.sequences.remove_from_submission(submission_tag=submission_tag, sequence_tag=sequence_tag)
