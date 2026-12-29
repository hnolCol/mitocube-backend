import string
import warnings
from itertools import chain
from datetime import datetime

import pandas as pd 
import numpy as np 
from typing import List, Dict, Any

from config.models.submissions.runs import RunListModel, AnalyticRunModel, RunListResponseModel, QCRunSpecModel
from config.models.user import UserModel
from services.date import validate_date_string
from services.random_generators import get_random_string

class RunListCreator:
    """
    Run List Creator Class 

    Create an analytical run list that can be used to actually start the runs in the LC-MS/MS or any other type of
    instrument. Please note that a sample and a run are not the same. If you pool for example two samples, it results
    in a single run. Therefore, you a) define a sample attribute that you can use to ``aggregate_on`` (e.g. pooling samples).
    Moreover, the sample could be fractionated by offline or online methods resulting in more runs than samples. This can
    be set up by defining ``fractionate=True`` and providing the number of fractions by the parameter ``n_fractions``. 

    Parameters
    ----------

    submission_tag : str 
        An unique identifier for the submission (dataset). 

    sample_list : pd.DataFrame
        The sample list in which the sample names are the index of the data frame and the columns contain the samples attributes.
        Should be obtained using the MCDataset.getSamplesAttributes() function. 

    aggregated_on : str, optional 
        A column name that is used to aggregate the sample list on. This happens if samples can be pooled, when using SILAC or TMT or easiTAG for protein quantification. 

    free_plate_positions : list[list[list[bool]]]
        List of plates (for example 96, 384) indicating which positions are free using bools. Each plate is again a list
        of lists (row1, row2, row3) where each row (column1, column 2). A 2 x 3 plate with the last well blocked would be:
        ``
        plate = [[True, True, True],[True, True, False]]
        ``
        The plate design can be different but for each plate the number of columns must be equal throughout the rows. 

    rows_first : bool 
        If true, rows will be filled first when creating the run list (e.g. A1, A2 for sample 1 - 2 instead of A1, B1, B2)
        
    scramble : bool, default True
        Scrambles the runs in the ``RunList`` will be in random order. Useful to avoid time batch effects by measuring for example all genotypes in a row while
        the analytical method such as LC-MS/MS performance changes over time. 
    
    scramble_across_plates : bool, default False 
        If scrambled is performance and the number of runs requires that the samples are spread over multiple plates, then the scrambling will be performed within each please (False, default)
        while if ``True`` all runs across plates are scrambled. It defaults to False since some analytical systems can only host a single well plate. 
    
    aggregate_on : str, default None
        The tag of the samples attributes that should be used for aggregating the sample list on. This would mean that you can pool numerous samples together and would result in 
        less runs than samples. As an example, a SILAC based quantification experiment in proteomics could be such an example.

    fractionate : bool, default False 
        If samples are fractionated, than the number of runs is higher than the number of samples. The number of fractions can be defined using ``n_fractions`` parameter. 
    
    n_fractions : int, default 0 
        The number of fractions each sample is fractionated in to. As an example, if an offline fractionation is performed that results in six fractions, each sample then requires
        6 analytical runs. Please note that you can combine this with the ``aggregated_on``parameter which is allows to define a pooling of the sample. As a practical example, 
        assume that a TMT-12 plex quantification strategy is performed, hence the samples are ``aggregated_on`` the TMT-batch and then the pooled samples is fractionated via 
        offline high-pH fractionation, which results in a 24 fractions. 

    add_user_initials : bool, default True
        Adds the initials (e.g. first two characters) of the firstname and lastname to each runname to indicate in the raw/run nanme who created (and started) the run. 
        The resulting run name will be {YYYYMMDD}_{submission_tag}_{index}_{sample_tag}_{user_initials}_{run_tag} with an additional '_PO' (pooling), '_FR' (fractionation) or '_PO_FR' (both) marker after the run tag.

    Raises
    ----------
    ValueError 
        If *aggregate_on* is not None but is not found in the sample_list pd.DataFrame as a column name.
    ValueError 
        If the number of free_plate_positions contains less True than the number of runs. 
    ValueError
        If the number of columns is different for row within a plate (e.g. different length.)

    """
    def __init__(self, 
                submission_tag : str, 
                sample_list : pd.DataFrame, 
                free_plate_positions : List[List[List[bool]]],
                user : UserModel,
                rows_first : bool = True,
                scramble : bool = True,
                scramble_across_plates : bool = False,
                aggregate_on : str | None = None, 
                fractionate : bool = False, 
                n_fractions : int = 0,
                add_user_initials : bool = True,
                qc_standards : List[QCRunSpecModel] | None = None,
                qc_interval : int = 0
                ) -> None:
        
        self._submission_tag = submission_tag 
        self._sample_list = sample_list 
        self._aggregated_on = aggregate_on
        self._fractionate = fractionate 
        self._n_fractions = n_fractions
        self._rows_first = rows_first
        self._scramble = scramble
        self._scramble_across_plates = scramble_across_plates
        self._free_plate_positions = free_plate_positions 
        self._user = user
        self._add_user_initials = add_user_initials
        self._qc_standards = qc_standards or []
        self._qc_interval = qc_interval if isinstance(qc_interval, int) and qc_interval > 0 else 0

        self._check()

    def _check(self) -> None:
        """
        Check user input and raise ValueErrors if parameters do not fit.
        
        Raises
        ----------
        ValueError 
            - If *aggregate_on* is not None but is not found in the sample_list pd.DataFrame as a column name.
            - If the number of free_plate_positions contains less True than the number of runs. 
            - If the number of columns is different for row within a plate (e.g. different length.)
            - If fractionate is enabled, but n_fractions is either not an integer or it is below or equal 0.

        """
        if self._aggregated_on is not None and self._aggregated_on not in self._sample_list.columns:
            raise ValueError("'aggregated_on' is provided but not found in the sample_list dataframe.")
        if self._fractionate and not isinstance(self._n_fractions,int):
            raise ValueError("'fractionate' was enabled, but the number of 'n_fractions' is not an int.")
        if self._fractionate and self._n_fractions <= 0:
            raise ValueError("'fractionate' was enabled, but the number of 'n_fractions' is equal or smaller 0.")
        if not all(validate_date_string(sample_name.split("_",maxsplit=1)[0]) for sample_name in self._sample_list.index):
            raise ValueError("The index of the sample_list must be sample names and it must lead with a date_string in format %Y%m%d")

        #check if number of columns is equal throughout all rows in a plate 
        if not (all(all(len(row) == len(plate_positions[0]) for row in plate_positions) for plate_positions in self._free_plate_positions)):
            raise ValueError("Each item list in free_plate_positions must have the same length (e.g. number of columns.).")

        if self._aggregated_on is not None:
            unique_values_to_aggregate_on = self._sample_list.loc[:,self._aggregated_on].unique()
            self._number_samples = unique_values_to_aggregate_on.size
        else:
            self._number_samples = self._sample_list.index.size
        if self._fractionate:
            #if sample are fractionated, multiply each sample with n_fractions
            self._number_samples = self._number_samples * self._n_fractions

        #check if enough space on plates for the sample runs (QC runs are placed best-effort
        # in the remaining free wells, limited by their number)
        free_wells_per_plate = [np.sum(plate) for plate in self._free_plate_positions]
        free_wells_total = np.sum(free_wells_per_plate)
        if free_wells_total < self._number_samples: 
            raise ValueError(f"Number of free wells in plate positions ({free_wells_total}) is smaller than the number of runs ({self._number_samples}).")


    def _assign_runs_to_plate_wells(self, run_names : List[str], suffix : str, aggregated_samples : List[List[int]] = [], from_end : bool = False) -> pd.DataFrame:
        """
        Assigns each run to a free position in the plates.

        Parameters
        ----------
        run_names : List[str]
            The run names stored in a list 

        suffix : str
            Suffix appended to each run name after the run tag, indicating pooling ('_PO'),
            fractionation ('_FR') or both ('_PO_FR'). Empty string if none applies. 

        aggregated_samples : List[List[int]], optional
            The sample indices that were pooled for a run (if aggregated_on is not None). If an empty list is provided, the
            aggregated_samples column in the output list of dicts will be an empty list. 

        from_end : bool, default False
            If True, the runs are assigned to the LAST free wells in fill order (clustered at the
            end of the plate: the last row when filling rows first, the last column when filling
            columns first) instead of the first free wells. Used for the QC runs, whose
            surrounding happens in the runlist measurement order (which may be scrambled), not
            by their plate position.
        
        Returns
        -------
        pd.DataFrame
            Data Frame of the assigned runs to plate wells. Contains the following columns and types. 
            ```
            {
                "plate_index" : int, #the plate index if multiple are required
                "column_index" : int, #the column index inferred from 'free_plate_positions'
                "row_index" : int, #the row index inferred from 'free_plate_positions'
                "position" : str, #position label such as A1 for row_index = 0 and column_index = 0 
                "name" : str, #the name of the run, if aggregate_on  or fractionate is enabled, not equal to sample name
                "aggregated_samples" : list #the sample indices that were aggregated.
            }
            ```
                
        """
        if from_end:
            # collect the free wells in fill order and assign the runs to the LAST free wells
            free_positions = []
            for plate_index, plate in enumerate(self._free_plate_positions):
                n_columns = len(plate[0]) #number of columns 
                n_rows = len(plate) #number of rows
                column_labels = np.arange(1,n_columns+1)
                row_labels = string.ascii_uppercase[:n_rows]

                if self._rows_first:
                    for row_index,rows in enumerate(plate):
                        for column_idx, is_well_free in enumerate(rows):
                            if is_well_free:
                                free_positions.append((plate_index, column_idx, row_index,
                                    f"{row_labels[row_index]}{column_labels[column_idx]}"))
                else:
                    for column_idx in np.arange(n_columns):
                        for row_index in np.arange(n_rows):
                            if plate[row_index][column_idx]:
                                free_positions.append((plate_index, column_idx, row_index,
                                    f"{row_labels[row_index]}{column_labels[column_idx]}"))

            free_positions = free_positions[max(0, len(free_positions) - len(run_names)):]
            assigned_runs = [self._get_run_well_assignment(
                                plate_index, column_idx, row_index, position,
                                run_names[index], suffix,
                                aggregated_samples[index] if len(aggregated_samples) else [])
                            for index, (plate_index, column_idx, row_index, position) in enumerate(free_positions)]
            return pd.DataFrame().from_dict(assigned_runs)

        index = 0
        assigned_runs = []
        for plate_index, plate in enumerate(self._free_plate_positions):
            n_columns = len(plate[0]) #number of columns 
            n_rows = len(plate) #number of rows
            column_labels = np.arange(1,n_columns+1)
            row_labels = string.ascii_uppercase[:n_rows]

            if self._rows_first:
                for row_index,rows in enumerate(plate):
                    for column_idx, is_well_free in enumerate(rows):
                        if index == len(run_names):
                            break 
                        if is_well_free:
                            position = f"{row_labels[row_index]}{column_labels[column_idx]}"
                            assigned_runs.append(
                                self._get_run_well_assignment(
                                        plate_index,
                                        column_idx,
                                        row_index,
                                        position,
                                        run_names[index],
                                        suffix,
                                        aggregated_samples[index] if len(aggregated_samples) else []))
                            index += 1

            else:
                for column_idx in np.arange(n_columns):
                    for row_index in np.arange(n_rows):
                        is_well_free : bool = plate[row_index][column_idx]
                        if index == len(run_names):
                            break 
                        if is_well_free:
                            position = f"{row_labels[row_index]}{column_labels[column_idx]}"
                            assigned_runs.append(
                                self._get_run_well_assignment(
                                        plate_index,
                                        column_idx,
                                        row_index,
                                        position,
                                        run_names[index],
                                        suffix,
                                        aggregated_samples[index] if len(aggregated_samples) else []))
                            index += 1
        
        return pd.DataFrame().from_dict(assigned_runs)
    
    def _get_run_well_assignment(self, 
                                  plate_index : int, 
                                  column_idx : int, 
                                  row_index : int, 
                                  position : str, 
                                  name : str, 
                                  suffix : str,
                                  aggregated_samples : List[int]) -> Dict[str,Any]:
        """
        Creates a dictionary that is used to save a run. 

        Parameters
        ----------
        plate_index : int 
            The index of the plate. The plate is defined by its free positions. 
            Also the dimensions are inferred from there.
        column_index : int 
            The column index on the plate. 
        row_index : int
            The row index on the plate. 
        position : str 
            The position label. row_index = 0 and column_index = 1 equals 'A2', row_index=2, column_index = 0 equals 'C0'. 
        name : str 
            The base run name (the sample name plus optional user initials). The final name is
            '<name>_<run_tag><suffix>' with a unique random run tag and an optional
            pooling/fractionation suffix. 
        suffix : str
            Suffix appended after the run tag, indicating pooling ('_PO'), fractionation ('_FR')
            or both ('_PO_FR'). Empty string if none applies. 
        aggregated_samples : List[int]
            A list of samples indices that are pooled for this analytical run. 

        Returns
        -------
        dict 
            The run parameters.
            ```
            {
                "plate_index" : int,
                "column_index" : int, 
                "row_index" : int, 
                "position" : str, 
                "name" : str,
                "tag" : str,
                "aggregated_samples" : List[int]
            }
            ```
        """
        run_tag = get_random_string(N=4)
        return {
                    "plate_index" : plate_index,
                    "column_index" : column_idx, 
                    "row_index" : row_index, 
                    "position" : position, 
                    "name" : f"{name}_{run_tag}{suffix}",
                    "tag" : run_tag,
                    "aggregated_samples" : aggregated_samples
                    }

    def _base_run_name(self, sample_name : str) -> str:
        """
        Generates the base run name from a sample name: '{sample_name}_(initials)'.

        The run name matches the sample name pattern YYYYMMDD_<submission_tag>_<index>_<sample_tag>
        and appends the initials of the creating user (if enabled). Pooling/fractionation markers
        and the run tag are appended downstream. 
        """
        if self._add_user_initials:
            user_initials = f"{self._user.firstname[:2]}{self._user.lastname[:2]}"
            return f"{sample_name}_{user_initials}"
        return sample_name

    def _run_suffix(self) -> str:
        """Pooling/fractionation marker appended after the run tag."""
        if self._aggregated_on is not None and self._fractionate:
            return "_PO_FR"
        if self._aggregated_on is not None:
            return "_PO"
        if self._fractionate:
            return "_FR"
        return ""

    def _insert_surrounding_qc_runs(self, sample_runs : List[Dict]) -> List[Dict]:
        """
        Inserts the QC runs around the sample runs in measurement order: one QC run at the
        beginning, one at the end and — if qc_interval > 0 and there are more sample runs than
        the interval — one QC run after every qc_interval sample runs. The QC standards are
        cycled in order across the QC runs (measurement order). The number of QC runs is
        limited by the free wells: intermediate QC runs are dropped first, then the end QC run.
        The QC runs are clustered in the LAST free wells in fill order (the last row when
        filling rows first, the last column when filling columns first): their surrounding
        happens in the runlist measurement order (which may be scrambled), not by plate
        position. They are named YYYYMMDD_<prefix of the standard>_<index>_<run_tag>, with
        the date taken from the sample names (all sample names lead with the same YYYYMMDD
        date string).
        """
        n_samples = len(sample_runs)
        free_total = int(sum(int(np.sum(plate)) for plate in self._free_plate_positions))
        free_for_qc = max(0, free_total - n_samples)
        if free_for_qc == 0:
            return sample_runs
        interval = self._qc_interval
        n_intermediate_desired = ((n_samples - 1) // interval) if (interval > 0 and n_samples > interval) else 0
        n_qc = min(2 + n_intermediate_desired, free_for_qc)
        has_begin = n_qc >= 1
        has_end = n_qc >= 2
        n_intermediate = max(0, n_qc - 2) if has_end else 0
        n_qc_total = (1 if has_begin else 0) + n_intermediate + (1 if has_end else 0)

        # QC specs cycled in measurement order (beginning, intermediates, end)
        specs = [self._qc_standards[k % len(self._qc_standards)] for k in range(n_qc_total)]
        date_string = self._sample_list.index[0].split("_", maxsplit=1)[0]
        qc_run_names = [f"{date_string}_{spec.prefix or 'QC'}_{k + 1}" for k, spec in enumerate(specs)]
        qc_assigned = self._assign_runs_to_plate_wells(qc_run_names, "", from_end=True)
        qc_records = qc_assigned.reset_index(drop=True).to_dict(orient="records")
        for record, spec in zip(qc_records, specs):
            record["qc_standard_tag"] = spec.qc_standard_tag
            record["sample_index"] = None
            record["fraction_index"] = None

        # interleave the QC runs into the measurement sequence
        sequence = []
        qc_iter = iter(qc_records)
        if has_begin:
            sequence.append(next(qc_iter))
        remaining = n_intermediate
        for i, run in enumerate(sample_runs):
            sequence.append(run)
            if remaining > 0 and interval > 0 and (i + 1) % interval == 0 and (i + 1) < n_samples:
                sequence.append(next(qc_iter))
                remaining -= 1
        if has_end:
            sequence.append(next(qc_iter))
        return sequence

    def create(self) -> RunListModel:
        """
        Creates a Runlist based on the init parameters. 
        
        Returns
        -------
        RunListModel
            The created run list as a pydantic RunListModel.
        """
        n_plates = len(self._free_plate_positions) 
        aggregated_samples = []
        if self._aggregated_on is None and not self._fractionate:
            run_names = [self._base_run_name(sample_name) for sample_name in self._sample_list.index]
            n = len(run_names)
            sample_indices, fraction_indices = list(range(n)), [0] * n

        elif self._aggregated_on is None and self._fractionate:
            run_names = list(chain.from_iterable(
                [self._base_run_name(sample_name)] * self._n_fractions
                for sample_name in self._sample_list.index))
            n, nf = len(self._sample_list.index), self._n_fractions
            sample_indices = [i for i in range(n) for _ in range(nf)]
            fraction_indices = [f for _ in range(n) for f in range(1, nf + 1)]

        elif self._aggregated_on is not None:
            #groupby the sample list by the aggregate_on column => pooling 
            groupByAggregate = self._sample_list.groupby(by=self._aggregated_on, sort=False)
            aggregated_samples = [[self._sample_list.index.get_loc(sample_name) for sample_name in groupData.index] for _, groupData in groupByAggregate]
            #a pooled run is named after the first sample it pools 
            run_names = [self._base_run_name(groupData.index[0]) for _, groupData in groupByAggregate]
            sample_indices, fraction_indices = [None] * len(run_names), [0] * len(run_names)

            if self._fractionate:
                #if fractionated, repeat each pooled run n_fractions times 
                aggregated_samples = [[self._sample_list.index.get_loc(sample_name) for sample_name in groupData.index] for _, groupData in groupByAggregate for frac in range(self._n_fractions)]
                run_names = list(chain.from_iterable([run_name] * self._n_fractions for run_name in run_names))
                sample_indices = [None] * len(run_names)
                fraction_indices = [f for _ in range(groupByAggregate.ngroups) for f in range(1, self._n_fractions + 1)]

        #finally assign each run to a plate well 
        assigned_runs = self._assign_runs_to_plate_wells(run_names, self._run_suffix(), aggregated_samples)
        assigned_runs["sample_index"] = sample_indices
        assigned_runs["fraction_index"] = fraction_indices

        if self._scramble:
            #if scramble within one plate, first group by plate_index, then scramble
            if self._scramble_across_plates:
                scrambled_runs = assigned_runs.sample(frac=1.0)
            else:
                scrambled_runs = assigned_runs.groupby(by = "plate_index").sample(frac=1.0).reset_index(drop=True)
            run_list = scrambled_runs.reset_index(drop=True).to_dict(orient="records")
        else:
            run_list = assigned_runs.reset_index(drop=True).to_dict(orient="records")

        if len(self._qc_standards) > 0:
            run_list = self._insert_surrounding_qc_runs(run_list)

        runs = [AnalyticRunModel(**run, measurement_index=idx, index=idx) for idx, run in enumerate(run_list)]
        return RunListModel(
            aggregated_on=self._aggregated_on,
            fractionated=self._fractionate,
            n_fractions=self._n_fractions,
            runs=runs,
            scrambled=self._scramble,
            scrambled_across_plates=self._scramble_across_plates,
            n_runs=len(runs),
            n_plates=n_plates,
            submission_tag=self._submission_tag,
            user_tag=self._user.tag,
            )

    
if __name__ == "__main__":
    sample_list = pd.DataFrame({"sample" : ["a_01","a_02","a_03","a_04"], "batch" : [1,1,0,0]})
    runsList = RunListCreator("abc",sample_list,
                   #aggregate_on="batch", 
                   n_fractions=2, 
                   user_tag="abac23",
                   rows_first=False,
                   scramble=False,
                   fractionate=False, 
                   free_plate_positions=[[[False, False, False],[True, True, False]],[[True, True, True,True],[True, True, False, False]]]).create()
    print(runsList)
 