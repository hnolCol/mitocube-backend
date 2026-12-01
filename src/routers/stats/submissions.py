from fastapi import APIRouter, Depends
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import Dict, List, Literal

# 
import pandas as pd 
from config.models.user import UserModel
# from config.models.attributes import AttributeValueModel
# from config.enums.states import SubmissionStatesEnums
from services.users import get_user_from_token, is_user_at_least_curator
from services.submission import check_submission_access
from config.enums.states import SubmissionStatesEnums 
from config.models.plots.stats import DistResponseModel, GroupedCountResponseModel, YearQuantileResponseModel, HeartbeatResponseModel, HeartbeatSubmissionModel, HeartbeatEventModel, HeartbeatCumulativeModel
from lib.cache.cache import db_cache_runtime
from datetime import timedelta, datetime, timezone
import pandas as pd


def parse_semicolon_list(value : str = None) -> List[str] | None:
    if value is None or len(value) == 0 or value == "null" or value == "None":
        return None
    return [v.strip() for v in value.split(";") if len(v.strip()) > 0]

def parse_semicolon_ints(value : str = None) -> List[int] | None:
    parsed = parse_semicolon_list(value)
    if parsed is None:
        return None
    return [int(v) for v in parsed]

SUBMISSION_STATS_CACHE_NAMESPACE = "submission_stats"
SUBMISSION_STATS_CACHE_TIME = timedelta(minutes=10)

def get_submission_stats_cached(key_data : dict, compute_fn):
    """Caches a submission statistics result under the submission_stats namespace.
    The key must include every filter parameter of the endpoint, since results are
    identical for all authenticated users but differ per filter combination."""
    cache_key = db_cache_runtime.make_cache_key(key_data=key_data, namespace=SUBMISSION_STATS_CACHE_NAMESPACE)
    return db_cache_runtime.get_or_compute(cache_key=cache_key, compute_fn=compute_fn, cache_time=SUBMISSION_STATS_CACHE_TIME)
  
def parse_semicolon_states(value : str = None) -> List[SubmissionStatesEnums] | None:
    parsed = parse_semicolon_list(value)
    if parsed is None:
        return None
    states = []
    for v in parsed:
        try:
            states.append(SubmissionStatesEnums(int(v)))
        except ValueError:
            try:
                states.append(SubmissionStatesEnums[v.upper()])
            except KeyError:
                raise ValueError(f"Unknown submission state: {v}")
    return states

router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/stats/submissions",
    tags=["Submissions","Statistics"]
    )




@router.get("/{submission_tag}/views")
def get_submission_views(submission_tag : str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    """
    Returns the view statistics for submissions.
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_views(tag=submission_tag)



@router.get("/durations")
def get_submission_durations(
    state_01: SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED,
    state_02: SubmissionStatesEnums = SubmissionStatesEnums.DONE,
    aggregate: Literal["mean", "sum", "std", "median", "min", "max", "dist"] = "mean",
    group_by_year: bool = False,
    years: str = None,
    state: str = None,
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token)
, db : DatabaseABC = Depends(get_db)) -> float | DistResponseModel | List[YearQuantileResponseModel]:
    """
    Returns the duration statistics for submissions. The durations are calculated as the difference between the timestamps of two states.
    The unit is in milliseconds.
    If aggregate is 'dist', returns a DistResponseModel with min, q1, median, q3, max. 
    The results are transformed to days. 
    If group_by_year is true, returns flat rows of quantile summaries in days, one per year bucket
    derived from the submission's created_at: [{ year, min, q25, median, q75, max, N }].
    The optional state parameter restricts the submissions to one of the given states (semicolon-delimited),
    the optional years parameter restricts the year buckets (semicolon-delimited years).
    """
    def compute():
        if group_by_year:
            df = db.submission_filter.get_quantiles_by_year(
                metric="duration",
                state_01=state_01,
                state_02=state_02,
                years=parse_semicolon_ints(years),
                states=parse_semicolon_states(state),
                user_tags=parse_semicolon_list(user_tags),
                ca_tags=parse_semicolon_list(ca_tags),
                include_sample_ca=include_sample_ca,
                genotype_tags=parse_semicolon_list(genotype_tags),
            )
            for col in ["min", "q25", "median", "q75", "max"]:
                df[col] = df[col] / (1000 * 60 * 60 * 24)
            return [YearQuantileResponseModel(**row) for row in df.to_dict(orient="records")]
        durations = db.submissions.get_durations_between_states(
            state_01=state_01, state_02=state_02,
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        )
        df = pd.DataFrame(columns=["submission_tag", "duration"]).from_dict(durations)
        df.loc[:,"duration"] = df["duration"] / (1000 * 60 * 60 * 24) #transform to days
        if aggregate == "dist":
            desc = df["duration"].describe(percentiles=[0.25, 0.5, 0.75])
            return DistResponseModel(
                min=desc["min"],
                q1=desc["25%"],
                median=desc["50%"],
                q3=desc["75%"],
                max=desc["max"],
                mean=desc["mean"],
                std=desc["std"],
                count=desc["count"]
            )
        else:
            agg_metric = df["duration"].agg(func=aggregate, skipna=True)
            return agg_metric

    return get_submission_stats_cached(
        key_data={
            "endpoint": "durations",
            "state_01": int(state_01),
            "state_02": int(state_02),
            "aggregate": aggregate,
            "group_by_year": group_by_year,
            "years": years,
            "state": state,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=compute,
    )

@router.get("/samples_per_submission")
def get_samples_per_submission(
    years: str = None,
    state: str = None,
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[YearQuantileResponseModel]:
    """
    Returns per-year quantile summaries of the number of samples per submission.
    The year bucket is derived from the submission's created_at, not from the samples.
    Rows are flat: [{ year, min, q25, median, q75, max, N }].
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "samples_per_submission",
            "years": years,
            "state": state,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [YearQuantileResponseModel(**row) for row in db.submission_filter.get_quantiles_by_year(
            metric="samples_per_submission",
            years=parse_semicolon_ints(years),
            states=parse_semicolon_states(state),
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )

    



@router.get("/counts/submissions")
def get_submission_counts(
    group_by: Literal["research_group", "trait"] = "research_group",
    years: str = None,
    state: str = None,
    attribute_tag: str = None,
    group_by_entity: Literal["trait", "condition_application"] = "trait",
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[GroupedCountResponseModel]:
    """
    Returns the number of submissions per research group or trait and year.
    For group_by = "trait", submissions are grouped by the trait tags of their condition applications
    ((Submission)-[:HAS_APPLICATION]->(ConditionApplication)-[:INSTANCE_OF]->(Trait)) or, with
    group_by_entity = "condition_application", by the condition application tags. attribute_tag restricts
    the counted condition applications to the given attribute (e.g. att_proteome).
    Each submission is counted at most once per trait and year, even if it has several condition applications
    for the same trait; a submission with multiple distinct traits contributes one count to each of its traits.
    Rows are flat: [{ group, year, value }]. Missing (group, year) combinations are absent.
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "counts/submissions",
            "group_by": group_by,
            "group_by_entity": group_by_entity,
            "years": years,
            "state": state,
            "attribute_tag": attribute_tag,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [GroupedCountResponseModel(**row) for row in db.submission_filter.get_counts_by_year(
            by=group_by,
            entity="submission",
            years=parse_semicolon_ints(years),
            states=parse_semicolon_states(state),
            attribute_tag=attribute_tag,
            group_entity=group_by_entity,
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )

@router.get("/counts/samples")
def get_sample_counts_by_research_group(
    group_by: Literal["research_group"] = "research_group",
    years: str = None,
    state: str = None,
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[GroupedCountResponseModel]:
    """
    Returns the number of samples per research group and year.
    Rows are flat: [{ group, year, value }]. Missing (group, year) combinations are absent.
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "counts/samples",
            "group_by": group_by,
            "years": years,
            "state": state,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [GroupedCountResponseModel(**row) for row in db.submission_filter.get_counts_by_year(
            by=group_by,
            entity="sample",
            years=parse_semicolon_ints(years),
            states=parse_semicolon_states(state),
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )

@router.get("/counts/users")
def get_submission_counts_by_user(
    years: str = None,
    state: str = None,
    research_group_tags: str = None,
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[GroupedCountResponseModel]:
    """
    Returns the number of submissions per user and year, optionally restricted to research groups.
    Rows are flat: [{ group, year, value }]. Missing (group, year) combinations are absent.
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "counts/users",
            "years": years,
            "state": state,
            "research_group_tags": research_group_tags,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [GroupedCountResponseModel(**row) for row in db.submission_filter.get_counts_by_year(
            by="user",
            entity="submission",
            years=parse_semicolon_ints(years),
            states=parse_semicolon_list(state),
            research_group_tags=parse_semicolon_list(research_group_tags),
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )


@router.get("/counts/states")
def get_submission_counts_by_state(
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[Dict[str, int]]:
    """
    Returns the number of submissions currently in each state, optionally restricted by the general filters.
    There is no state parameter since the state is the grouping variable.
    Rows are flat: [{ "state_tag": 2, "value": 31 }, ...]. Missing states are absent.
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "counts/states",
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [{"state_tag": int(row["state_tag"]), "value": int(row["value"])} for row in db.submission_filter.get_counts_by_state(
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )

@router.get("/counts/protein-groups")
def get_protein_group_counts_by_year(
    years: str = None,
    state: str = None,
    user_tags: str = None,
    ca_tags: str = None,
    include_sample_ca: bool = False,
    genotype_tags: str = None,
    user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)
) -> List[Dict[str, int]]:
    """
    Returns per-year protein group statistics: protein_groups is the sum of quantified protein
    groups of all submissions created in that year, submissions is the number of those submissions
    (lets the frontend compute the average without an aggregate parameter).
    Only submissions that have protein group quantifications are included, so
    protein_groups / submissions is the average per quantified submission.
    Rows are flat: [{ "year": 2024, "protein_groups": 158342, "submissions": 23 }, ...].
    """
    return get_submission_stats_cached(
        key_data={
            "endpoint": "counts/protein-groups",
            "years": years,
            "state": state,
            "user_tags": user_tags,
            "ca_tags": ca_tags,
            "include_sample_ca": include_sample_ca,
            "genotype_tags": genotype_tags,
        },
        compute_fn=lambda: [{"year": int(row["year"]), "protein_groups": int(row["protein_groups"]), "submissions": int(row["submissions"])} for row in db.submissions.get_protein_group_counts_by_year(
            years=parse_semicolon_ints(years),
            states=parse_semicolon_states(state),
            user_tags=parse_semicolon_list(user_tags),
            ca_tags=parse_semicolon_list(ca_tags),
            include_sample_ca=include_sample_ca,
            genotype_tags=parse_semicolon_list(genotype_tags),
        ).to_dict(orient="records")],
    )

@router.get("/heartbeat")
def get_submission_heartbeat(
    days: int = 180,
    user: UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)
) -> HeartbeatResponseModel:
    """
    Returns the data for the submission heartbeat view: the full state-change history
    of every submission (to draw the per-submission state trajectories), the total
    number of submissions in the database and the cumulative number of submissions
    per day in each state up to DONE (states DONE, ACTIVE and PUBLISHED are all
    counted as done) over the last `days` days ending today.
    This endpoint is restricted to curators.
    """
    days = min(max(days, 1), 3650)
    def compute():
        submissions = db.submissions.get_heartbeat()
        done_states = {int(SubmissionStatesEnums.DONE), int(SubmissionStatesEnums.ACTIVE), int(SubmissionStatesEnums.PUBLISHED)}
        heartbeat_states = [int(state) for state in [
            SubmissionStatesEnums.SUBMITTED, SubmissionStatesEnums.PROCESSED,
            SubmissionStatesEnums.MEASURING, SubmissionStatesEnums.ANALYSIS, SubmissionStatesEnums.DONE]]
        generated_at = datetime.now(timezone.utc).timestamp() * 1000
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        cumulative = []
        for day_offset in range(days, -1, -1):
            day = today - timedelta(days=day_offset)
            day_end_ms = (day.timestamp() + 86400 - 1) * 1000
            counts = {str(state): 0 for state in heartbeat_states}
            for submission in submissions:
                state_at_day = None
                for event in submission["history"]:
                    if event["since"] <= day_end_ms:
                        state_at_day = event["state_tag"]
                    else:
                        break
                if state_at_day is None:
                    continue
                if state_at_day in done_states:
                    state_at_day = int(SubmissionStatesEnums.DONE)
                if str(state_at_day) in counts:
                    counts[str(state_at_day)] += 1
            cumulative.append(HeartbeatCumulativeModel(
                date=day.strftime("%Y-%m-%d"),
                counts=counts))
        # return plain dicts: the Mongo-backed runtime cache cannot encode pydantic models
        return HeartbeatResponseModel(
            total_submissions=len(submissions),
            generated_at=generated_at,
            submissions=[HeartbeatSubmissionModel(
                submission_tag=submission["submission_tag"],
                created_at=submission["created_at"],
                user_tag=submission.get("user_tag"),
                sample_count=submission["sample_count"],
                history=[HeartbeatEventModel(state_tag=event["state_tag"], since=event["since"]) for event in submission["history"]]) for submission in submissions],
            cumulative=cumulative).model_dump()
    return get_submission_stats_cached(
        key_data={"endpoint": "heartbeat", "days": days},
        compute_fn=compute,
    )
