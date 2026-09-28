from leadgen.ai_keystore import AIKeystore, AIProviderConfig


def _cfg(**overrides) -> AIProviderConfig:
    fields = dict(
        id="",
        kind="openai",
        label="My OpenAI",
        base_url="",
        api_key="sk-super-secret-TESTKEY91A2",
        model="gpt-4o-mini",
        created_at="",
        last_tested_at=None,
        last_test_ok=None,
    )
    fields.update(overrides)
    return AIProviderConfig(**fields)


def test_add_list_get_round_trip(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg())

    listed = ks.list()
    assert len(listed) == 1
    assert listed[0].label == "My OpenAI"
    assert listed[0].kind == "openai"
    # list() must never carry the raw key
    assert listed[0].api_key == ""
    assert listed[0].id  # generated
    assert listed[0].created_at  # generated

    provider_id = listed[0].id
    got = ks.get(provider_id)
    assert got is not None
    assert got.api_key == "sk-super-secret-TESTKEY91A2"


def test_get_unknown_id_returns_none(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    assert ks.get("does-not-exist") is None


def test_update_replaces_fields(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg())
    provider_id = ks.list()[0].id

    ks.update(provider_id, label="Renamed", api_key="sk-new-key-ZZZZ")
    got = ks.get(provider_id)
    assert got.label == "Renamed"
    assert got.api_key == "sk-new-key-ZZZZ"


def test_remove(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg())
    provider_id = ks.list()[0].id
    ks.remove(provider_id)
    assert ks.list() == []
    assert ks.get(provider_id) is None


def test_masked_key_never_returns_full_key(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg(api_key="sk-super-secret-TESTKEY91A2"))
    provider_id = ks.list()[0].id

    masked = ks.masked_key(provider_id)
    assert "sk-super-secret-TESTKEY91A2" not in masked
    assert masked.endswith("91A2")
    assert "•" in masked


def test_masked_key_generic_for_short_opaque_key(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg(api_key="abc"))
    provider_id = ks.list()[0].id
    masked = ks.masked_key(provider_id)
    assert "abc" not in masked


def test_on_disk_file_does_not_contain_plaintext_key(tmp_path):
    """Proves the api_key is actually sealed, not just base64-encoded / stored in the clear."""
    ks = AIKeystore(data_dir=tmp_path)
    secret = "sk-VERY-UNIQUE-PLAINTEXT-MARKER-0xdeadbeef"
    ks.add(_cfg(api_key=secret))

    raw_bytes = ks.path.read_bytes()
    assert secret.encode("utf-8") not in raw_bytes

    import base64
    assert base64.b64encode(secret.encode("utf-8")) not in raw_bytes


def test_multiple_providers_independent(tmp_path):
    ks = AIKeystore(data_dir=tmp_path)
    ks.add(_cfg(label="One", api_key="sk-one-AAAA"))
    ks.add(_cfg(label="Two", api_key="sk-two-BBBB"))

    listed = ks.list()
    assert {c.label for c in listed} == {"One", "Two"}
    for c in listed:
        raw = ks.get(c.id)
        assert raw.api_key.startswith("sk-")
