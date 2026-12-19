def test_app_imports_and_routes_registered():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    import app  # noqa: F401 - importing the full app catches router wiring errors

    from routers.submission.analysis import sites
    site_paths = [getattr(route, "path", None) for route in sites.router.routes]
    assert "/api/submissions/analysis/{submission_tag}/sites" in site_paths

    from routers.features.ptms import ptms
    ptm_paths = [getattr(route, "path", None) for route in ptms.router.routes]
    assert "/api/features/ptms/{ptm_site_tag}/precursors/count" in ptm_paths

    from routers.submission.analysis import volcano, heatmap
    assert all(
        "level" in getattr(route.endpoint, "__annotations__", {})
        for route in volcano.router.routes + heatmap.router.routes
        if getattr(route, "endpoint", None) is not None
    )
