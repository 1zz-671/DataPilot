import json
from decimal import Decimal

import httpx
import pytest

from datapilot import compare
from datapilot.config import MODELS, Settings, provider_settings
from datapilot.evaluate import CASES, SUITE_PROMPT, model_response


@pytest.mark.parametrize("name", MODELS)
def test_provider_payload_and_credential_isolation(name):
    settings = Settings(
        _env_file=None,
        model_name="original",
        model_url="https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
        model_api_key="mock-bailian",
        ark_api_key="mock-ark",
    )
    selected = provider_settings(settings, name)

    def respond(request):
        data = json.loads(request.content)
        assert data["model"] == MODELS[name]
        assert data["temperature"] == 0
        assert data["response_format"] == {"type": "json_object"}
        if name == "doubao":
            assert request.url.host == "ark.cn-beijing.volces.com"
            assert request.headers["Authorization"] == "Bearer mock-ark"
            assert data["thinking"] == {"type": "disabled"}
            assert "enable_thinking" not in data
        else:
            assert request.headers["Authorization"] == "Bearer mock-bailian"
            assert request.url.host == "demo.cn-beijing.maas.aliyuncs.com"
            assert data["enable_thinking"] is False
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model_response(client, selected, CASES[0], SUITE_PROMPT)
    assert settings.model_name == "original"


@pytest.mark.parametrize(
    "name,model_id",
    [
        ("Doubao-Seed-2.1-lite", "doubao-seed-2-1-lite-260915"),
        ("Doubao-Seed-2.0-lite", "doubao-seed-2-0-lite-260428"),
    ],
)
def test_ark_display_names(name, model_id):
    settings = Settings(_env_file=None, ark_model=name, ark_api_key="mock")
    assert provider_settings(settings, "doubao").model_name == model_id


def test_missing_ark_key_never_reuses_other_credential():
    settings = Settings(_env_file=None, model_api_key="mock", ark_api_key=None)
    with pytest.raises(ValueError, match="ARK_API_KEY"):
        provider_settings(settings, "doubao")


def test_ark_endpoint_override_and_price():
    settings = Settings(_env_file=None, ark_api_key="mock", ark_model="ep-example")
    assert provider_settings(settings, "doubao").model_name == "ep-example"
    usage = dict(
        prompt_tokens=100,
        completion_tokens=20,
        total_tokens=120,
        prompt_tokens_details=dict(cached_tokens=80),
    )
    rows = [dict(usage=usage, served="ep-example")]
    assert compare.usage_summary("doubao", rows)["cost"] is None
    rows[0]["served"] = "doubao-seed-2-1-lite-260915"
    assert Decimal(compare.usage_summary("doubao", rows)["cost"][0]) == Decimal("0.0000828")
    rows[0]["served"] = "doubao-seed-2-0-lite-260428"
    assert Decimal(compare.usage_summary("doubao", rows)["cost"][0]) == Decimal("0.0000936")


def test_cache_billing_and_missing_usage():
    usage = dict(
        prompt_tokens=100,
        completion_tokens=20,
        total_tokens=120,
        prompt_tokens_details=dict(cached_tokens=80),
    )
    rows = [dict(usage=usage)]
    low, high = compare.usage_summary("deepseek", rows)["cost"]
    assert Decimal(low) == Decimal("0.0001016")
    assert Decimal(high) == 2 * Decimal(low)
    assert compare.usage_summary("qwen", rows)["cached"] == 80
    del usage["prompt_tokens_details"]
    assert compare.usage_summary("qwen", rows)["cost"] is None
    assert compare.usage_summary("qwen", [dict(usage=None)]) is None


def test_latency_and_error_summary():
    records = {
        str(i): dict(
            ms=i,
            usage=None,
            system="通过" if i != 1 else "行为不符",
            served="fake",
            strict="通过",
            raw="通过",
        )
        for i in range(1, 21)
    }
    result = compare.summarize("deepseek", records)
    assert (result["median_ms"], result["p95_ms"]) == (10.5, 19)
    assert result["passed"] == 19
    assert result["errors"] == {"行为不符": 1}


def test_reject_unmatched_reports(monkeypatch, tmp_path):
    monkeypatch.setattr(compare, "OUTPUTS", tmp_path)
    path = tmp_path / "model.dev.deepseek.json"
    report = dict(
        planner=MODELS["deepseek"],
        suite="dev",
        temperature=0,
        system_prompt="different",
        guard_enabled=True,
    )
    path.write_text(json.dumps(report), encoding="utf8")
    with pytest.raises(ValueError, match="参数"):
        compare.load_run("deepseek", "dev")
    report.update(system_prompt=SUITE_PROMPT, cases=[], planned=75)
    path.write_text(json.dumps(report), encoding="utf8")
    with pytest.raises(ValueError):
        compare.load_run("deepseek", "dev")
