"""Unit tests for the sample_state filter of the submission query (find_v2/count_v2).

sample_state restricts to submissions with at least one sample currently
in the given processing state (its latest IN_PROCESSING_STATE) -
complementing the submission state filter.
"""
from lib.database.neo4j.Submission import Neo4JSubmissionFilter


def _build(**kwargs):
    defaults = dict(
        scope_tags=None,
        search_string=None,
        state=None,
        trait_tags=None,
        attribute_tag=None,
        ca_tags=None,
        protein_tags=None,
        ca_search_string=None,
        user_tags=None,
        user_role="any",
        genotype_tag=None,
        consortium_tags=None,
        research_group_tags=None,
        include_sample_ca=False,
        ca_match_all=True,
        min_state=None,
        sample_state=None,
    )
    defaults.update(kwargs)
    return Neo4JSubmissionFilter._build_v2_where(object(), **defaults)


def test_sample_state_alone_adds_any_sample_clause():
    where, params = _build(sample_state=20)
    clause = [w for w in where if "p_tag = $sample_state" in w]
    assert len(clause) == 1
    assert "IN_PROCESSING_STATE" in clause[0]
    assert "ORDER BY psr.created_at DESC LIMIT 1" in clause[0]
    assert params["sample_state"] == 20


def test_sample_state_combines_with_submission_state():
    where, params = _build(state=[0], sample_state=50)
    assert any("latest.s IN $states" in w for w in where)
    assert any("p_tag = $sample_state" in w for w in where)
    assert params["states"] == [0]
    assert params["sample_state"] == 50


def test_no_sample_state_clause_without_filter():
    where, params = _build()
    assert not any("p_tag = $sample_state" in w for w in where)
    assert "sample_state" not in params
