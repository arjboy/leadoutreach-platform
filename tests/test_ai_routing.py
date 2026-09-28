from leadgen.services import ai_routing


def test_empty_routing_returns_none(repo):
    assert ai_routing.get_default_provider_id(repo) is None
    assert ai_routing.get_task_route(repo, "lead_insight") is None
    assert ai_routing.provider_id_for_task(repo, "lead_insight") is None


def test_default_provider_round_trip(repo):
    ai_routing.set_default_provider_id(repo, "prov-1")
    assert ai_routing.get_default_provider_id(repo) == "prov-1"
    assert ai_routing.provider_id_for_task(repo, "lead_insight") == "prov-1"


def test_task_route_overrides_default(repo):
    ai_routing.set_default_provider_id(repo, "prov-default")
    ai_routing.set_task_route(repo, "lead_insight", "prov-special")
    assert ai_routing.provider_id_for_task(repo, "lead_insight") == "prov-special"
    assert ai_routing.provider_id_for_task(repo, "other_task") == "prov-default"


def test_clearing_task_route(repo):
    ai_routing.set_task_route(repo, "lead_insight", "prov-special")
    ai_routing.set_task_route(repo, "lead_insight", None)
    assert ai_routing.get_task_route(repo, "lead_insight") is None


def test_clear_provider_everywhere_removes_default_and_task_routes(repo):
    ai_routing.set_default_provider_id(repo, "prov-x")
    ai_routing.set_task_route(repo, "lead_insight", "prov-x")
    ai_routing.set_task_route(repo, "other_task", "prov-y")
    ai_routing.clear_provider_everywhere(repo, "prov-x")
    assert ai_routing.get_default_provider_id(repo) is None
    assert ai_routing.get_task_route(repo, "lead_insight") is None
    assert ai_routing.get_task_route(repo, "other_task") == "prov-y"


def test_malformed_setting_value_is_ignored(repo):
    repo.set_setting(ai_routing.SETTING_KEY, "not json")
    assert ai_routing.get_default_provider_id(repo) is None


def test_routing_persists_across_repo_instances(repo, data_dir):
    from leadgen.db.repo import Repo

    ai_routing.set_default_provider_id(repo, "prov-persist")
    r2 = Repo()
    try:
        assert ai_routing.get_default_provider_id(r2) == "prov-persist"
    finally:
        r2.close()
