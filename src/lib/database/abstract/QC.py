from abc import abstractmethod, ABC 
from typing import List, Dict 

from config.models.performance import QCRunInsertModel, QCRunResponseModel, QCStandardInsertModel, QCStandardUpdateModel, QCStandardResponseModel, QCPrecursorInsertModel, QCPrecursorResponseModel


class QCABC(ABC):
    def __init__(self) -> None:
        ""
        
    @abstractmethod
    def exists(self, tag : str) -> bool: 
        """Checks if a tag is associated with a performance run 

        Parameters
        ----------
        tag : str
            The performance run tag 

        Returns
        -------
        bool
            If the given tag is associated with a performance run. 
        """
            
    @abstractmethod
    def count(self, by_instrument : bool = False) -> int:
        """Counts the number of performance runs. 
        
        Parameters
        ----------
        by_instrument : bool, optional
            If true the number of performance runs is counted by
            the instrument., by default False

        Returns
        -------
        int
            _description_
        """
    
    @abstractmethod
    def get(self, tags : List[str] = None, instrument_name_tag : str = None, qc_standard_tag : str = None, limit : int = 50) -> List[QCRunResponseModel]:
        """Returns the perfromance run. 

        Parameters
        ----------
        tags : List[str], optional
            _description_, by default None
        instrument : str, optional
            _description_, by default None
        limit : int, optional
            _description_, by default 50

        Returns
        -------
        QCRunInsertModel
            _description_
        """
    
    @abstractmethod
    def insert(self, performance_run : QCRunInsertModel) -> bool: 
        """Add a new performance run to the database 

        Parameters
        ----------
        performance_run : QCRunInsertModel
            _description_

        Returns
        -------
        bool
            _description_
        """
        
    @abstractmethod
    def delete(self, tag : str) -> bool:
        """Deletes a performance 

        Parameters
        ----------
        tag : str
            _description_

        Returns
        -------
        bool
            _description_
        """
        
    @abstractmethod
    def update(self, tag : str, peformance_run : QCRunInsertModel) -> bool:
        """Updates a specific performance run. 

        Parameters
        ----------
        tag : str
            _description_
        peformance_run : QCRunInsertModel
            _description_

        Returns
        -------
        bool
            _description_
        """

    @abstractmethod
    def standard_exists(self, tag : str) -> bool:
        """
        Checks if a tag is associated with a QC standard (e.g. HeLa digest, BSA).

        Parameters
        ----------
        tag : str
            The QC standard tag.

        Returns
        -------
        bool
            If the given tag is associated with a QC standard.
        """

    @abstractmethod
    def get_standards(self, vendor : str = None) -> List[QCStandardResponseModel]:
        """
        Returns the QC standards, optionally filtered by vendor.

        Parameters
        ----------
        vendor : str, optional
            The vendor of the standard, by default None.

        Returns
        -------
        List[QCStandardResponseModel]
            The QC standards, including their tags and linked condition application tags.
        """

    @abstractmethod
    def insert_standard(self, standard : QCStandardInsertModel) -> str:
        """
        Adds a new QC standard to the database. The tag is calculated as a hash of the
        identity fields (name, vendor). Inserting an existing name/vendor combination
        is idempotent and does not overwrite the mutable metadata.

        Parameters
        ----------
        standard : QCStandardInsertModel
            The standard to add.

        Returns
        -------
        str
            The tag of the standard.
        """

    @abstractmethod
    def update_standard(self, tag : str, standard : QCStandardUpdateModel) -> bool:
        """
        Updates the mutable metadata (description, prefix) of a QC standard.
        The identity fields (name, vendor) and hence the tag are immutable.

        Parameters
        ----------
        tag : str
            The tag of the standard.
        standard : QCStandardUpdateModel
            The fields to update. Fields that are not provided are left unchanged.

        Returns
        -------
        bool
            True if the standard was updated, False if it does not exist.
        """

    @abstractmethod
    def get_standards_of_submission(self, submission_tag : str) -> List[QCStandardResponseModel]:
        """
        Returns the QC standards associated with a submission: the standards of the QC runs
        of its runlists (Run-[:USES_STANDARD]->QCStandard) and the standards of the QC wells
        (input and output side) of the procedure executions its samples were placed in
        (ExecutionWell-[:USES_STANDARD]->QCStandard).

        Parameters
        ----------
        submission_tag : str
            The tag of the submission.

        Returns
        -------
        List[QCStandardResponseModel]
            The distinct QC standards associated with the submission.
        """

    @abstractmethod
    def set_standard_condition_applications(self, tag : str, condition_application_tags : List[str]) -> bool:
        """
        Replaces the condition applications linked to a QC standard. Condition applications
        linked to QC runs are not affected. New QC runs inserted for this standard copy
        these condition applications.

        Parameters
        ----------
        tag : str
            The tag of the standard.
        condition_application_tags : List[str]
            The tags of the condition applications to link. An empty list removes all links.

        Returns
        -------
        bool
            True if the links were set.
        """

    @abstractmethod
    def delete_standard(self, tag : str) -> bool:
        """
        Deletes a QC standard and its condition application links. A standard can only be
        deleted if no QC run is linked to it.

        Parameters
        ----------
        tag : str
            The tag of the standard to delete.

        Returns
        -------
        bool
            True if the standard was deleted, False if it does not exist or is still in use.
        """

    @abstractmethod
    def insert_qc_precursors(self, run_tag : str, precursors : List[QCPrecursorInsertModel]) -> bool:
        """
        Adds the quantified QCPrecursors to a QC run. The precursors are linked to the run via a
        [:QUANTIFIED] relationship that carries the value, score and retention time of
        the precursor in this specific run. Only a specific subset of precursors is recorded for
        QC, the full quantification data is not uploaded. Precursors that do not exist in the
        database are skipped.

        Parameters
        ----------
        run_tag : str
            The tag of the QC run the precursors belong to.
        precursors : List[QCPrecursorInsertModel]
            The precursors with their value, score and retention time.

        Returns
        -------
        bool
            True if the precursors were added, False if the run does not exist.
        """

    @abstractmethod
    def get_qc_precursors(self, run_tag : str) -> List[QCPrecursorResponseModel]:
        """
        Returns the QCPrecursors that were recorded for a QC run.

        Parameters
        ----------
        run_tag : str
            The tag of the QC run.

        Returns
        -------
        List[QCPrecursorResponseModel]
            The recorded precursors of the run.
        """

    @abstractmethod
    def get_rt_drift(self, precursor_tag : str, instrument_name_tag : str = None, qc_standard_tag : str = None,
                     condition_application_tag : str = None, start : int = None, end : int = None) -> List[Dict]:
        """
        Returns the retention time drift of a QCPrecursor over QC runs, i.e. the observed
        retention time per run ordered by the run creation time. Optionally filtered by
        instrument, QC standard, condition application and a time frame.

        Parameters
        ----------
        precursor_tag : str
            The tag of the precursor (sequence.charge).
        instrument_name_tag : str, optional
            The tag of the instrument the runs were acquired on, by default None.
        qc_standard_tag : str, optional
            The tag of the QC standard that was used to generate the runs, by default None.
        condition_application_tag : str, optional
            The tag of a condition application (e.g. column, gradient) the runs must have applied, by default None.
        start : int, optional
            The start of the time frame as a unix timestamp in milliseconds (inclusive), by default None.
        end : int, optional
            The end of the time frame as a unix timestamp in milliseconds (exclusive), by default None.

        Returns
        -------
        List[Dict]
            A list of dictionaries with the run tag, the run creation time (created_at) and
            the observed retention time (retention_time) ordered by created_at.
        """
