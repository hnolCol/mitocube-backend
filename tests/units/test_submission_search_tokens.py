from lib.database.neo4j.Submission import Neo4JSubmissionFilter


class TestTokenizeSearchString:
    def test_splits_on_whitespace_and_lowercases(self):
        assert Neo4JSubmissionFilter._tokenize_search_string("Knockdown parl") == ["knockdown", "parl"]

    def test_collapses_extra_whitespace(self):
        assert Neo4JSubmissionFilter._tokenize_search_string("  knockdown  \t parl  ") == ["knockdown", "parl"]

    def test_single_token(self):
        assert Neo4JSubmissionFilter._tokenize_search_string("PARL") == ["parl"]

    def test_empty_string_returns_no_tokens(self):
        assert Neo4JSubmissionFilter._tokenize_search_string("   ") == []


class TestBuildV2WhereResearchGroup:
    def _build(self, **kwargs):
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
        )
        defaults.update(kwargs)
        return Neo4JSubmissionFilter._build_v2_where(Neo4JSubmissionFilter, **defaults)

    def test_no_research_group_filter(self):
        where, params = self._build()
        assert not any("research_group_tags" in w for w in where)
        assert "research_group_tags" not in params

    def test_research_group_filter_added(self):
        where, params = self._build(research_group_tags=["rg1", "rg2"])
        assert any("ResearchGroup" in w and "$research_group_tags" in w for w in where)
        assert params["research_group_tags"] == ["rg1", "rg2"]

    def test_research_group_filter_combines_with_user_filter(self):
        where, params = self._build(user_tags=["u1"], research_group_tags=["rg1"])
        assert any("$user_tags" in w for w in where)
        assert any("$research_group_tags" in w for w in where)


class TestBuildV2WhereSearchString:
    def _build(self, **kwargs):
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
        )
        defaults.update(kwargs)
        return Neo4JSubmissionFilter._build_v2_where(Neo4JSubmissionFilter, **defaults)

    def test_search_string_includes_creator_name_match(self):
        where, params = self._build(search_string="john doe")
        assert len(params) == 2
        assert any("u.firstname" in w and "u.lastname" in w for w in where)
        assert params["search_token_0"] == "john"
        assert params["search_token_1"] == "doe"

    def test_search_string_keeps_title_tag_and_ca_match(self):
        where, _ = self._build(search_string="parl")
        assert any("toLower(submission.title)" in w for w in where)
        assert any("HAS_APPLICATION" in w for w in where)

    def test_no_search_string_adds_no_clause(self):
        where, params = self._build()
        assert not any("search_token" in w for w in where)
        assert params == {}


class TestReorderGroupsByInput:
    def test_preserves_input_order_within_groups(self):
        groups = {"state_a": ["sub_2", "sub_1", "sub_3"]}
        result = Neo4JSubmissionFilter._reorder_groups_by_input(groups, ["sub_1", "sub_2", "sub_3"])
        assert result == {"state_a": ["sub_1", "sub_2", "sub_3"]}

    def test_keeps_group_order_and_handles_missing_tags(self):
        groups = {"state_a": ["sub_1"], "state_b": ["sub_2", "sub_0"]}
        result = Neo4JSubmissionFilter._reorder_groups_by_input(groups, ["sub_0", "sub_2"])
        assert list(result.keys()) == ["state_a", "state_b"]
        assert result["state_b"] == ["sub_0", "sub_2"]
        assert result["state_a"] == ["sub_1"]

    def test_none_tags_returns_groups_unchanged(self):
        groups = {"state_a": ["sub_2", "sub_1"]}
        assert Neo4JSubmissionFilter._reorder_groups_by_input(groups, None) is groups
