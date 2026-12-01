"""AI Provider 연동 테스트 - HTTP 요청 모킹으로 검증.

이 테스트는 실제 Ollama/OpenAI 서버를 호출하지 않고,
httpx 요청을 모킹하여 AI Provider의 동작을 검증한다.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from invest_agent.ai.fake_provider import FakeProvider
from invest_agent.ai.ollama import OllamaProvider
from invest_agent.ai.protocol import AIRequest, LLMProvider, get_registry
from invest_agent.ai.router import BudgetConfig, ProviderRouter


class TestOllamaProvider:
    """OllamaProvider 테스트 - HTTP 모킹."""

    @pytest.fixture
    def provider(self):
        return OllamaProvider(
            base_url="http://localhost:11434",
            model="qwen3.5:9b",
            timeout=30.0,
        )

    @pytest.mark.asyncio
    async def test_generate_success(self, provider):
        """정상 AI 응답 테스트."""
        mock_response = {
            "model": "qwen3.5:9b",
            "response": '{"outcome": "TRADE", "side": "BUY", "target_weight_bps": 1000, "rationale": "Test buy"}',
            "done": True,
        }

        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=httpx.Response(
                200, json=mock_response, request=MagicMock()
            ))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )
            response = await provider.generate(request)

            assert response is not None
            assert response.provider == LLMProvider.OLLAMA
            assert response.model == "qwen3.5:9b"
            assert "TRADE" in response.content
            assert response.finish_reason == "stop"
            mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_generate_structured_success(self, provider):
        """구조화된 출력(JSON 스키마) 테스트."""
        mock_response = {
            "model": "qwen3.5:9b",
            "response": '{"outcome": "TRADE", "side": "BUY", "target_weight_bps": 1000, "rationale": "Structured test"}',
            "done": True,
        }

        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=httpx.Response(
                200, json=mock_response, request=MagicMock()
            ))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )
            schema = {"type": "object", "properties": {"outcome": {"type": "string"}}}
            response = await provider.generate_structured(request, schema)

            assert response is not None
            assert response.provider == LLMProvider.OLLAMA
            assert "TRADE" in response.content
            mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_health_check(self, provider):
        """헬스체크 테스트."""
        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.get = AsyncMock(return_value=httpx.Response(
                200, json={"models": []}, request=MagicMock()
            ))
            mock_get_client.return_value = mock_client

            result = await provider.health_check()
            assert result is True

    @pytest.mark.asyncio
    async def test_invalid_json_response(self, provider):
        """잘못된 JSON 응답 테스트."""
        mock_response = {
            "model": "qwen3.5:9b",
            "response": "not a json",
            "done": True,
        }

        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=httpx.Response(
                200, json=mock_response, request=MagicMock()
            ))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )
            response = await provider.generate(request)

            assert response is not None
            assert response.provider == LLMProvider.OLLAMA
            assert response.content == "not a json"

    @pytest.mark.asyncio
    async def test_connection_error(self, provider):
        """연결 실패 테스트."""
        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(side_effect=httpx.ConnectError("Connection refused"))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )

            with pytest.raises(RuntimeError, match="Failed after"):
                await provider.generate(request)

    @pytest.mark.asyncio
    async def test_timeout_error(self, provider):
        """타임아웃 에러 테스트."""
        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("Request timeout"))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )

            with pytest.raises(RuntimeError, match="Failed after"):
                await provider.generate(request)

    @pytest.mark.asyncio
    async def test_http_500_error(self, provider):
        """HTTP 500 에러 테스트."""
        with patch.object(provider, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(side_effect=httpx.HTTPStatusError(
                "500 Internal Server Error", request=MagicMock(), response=httpx.Response(500)
            ))
            mock_get_client.return_value = mock_client

            request = AIRequest(
                system_prompt="Test system",
                user_prompt="Test user",
                response_format="json",
            )

            with pytest.raises(RuntimeError, match="Failed after"):
                await provider.generate(request)
class TestProviderRouterStrictSelection:
    """ProviderRouter 엄격한 공급자 선택 정책 테스트."""

    @pytest.fixture
    def router(self):
        """fallback 비활성화된 라우터 생성."""
        budget = BudgetConfig(max_calls_per_run=10)
        return ProviderRouter(budget=budget, fallback_enabled=False)

    @pytest.fixture(autouse=True)
    def clear_registry(self):
        """각 테스트 전 레지스트리 초기화."""
        registry = get_registry()
        registry._providers.clear()
        yield
        registry._providers.clear()

    @pytest.mark.asyncio
    async def test_configured_provider_called_first(self, router):
        """설정된 공급자가 최우선으로 호출되는지 확인."""
        fake = FakeProvider(default_response={
            "outcome": "TRADE",
            "side": "BUY",
            "target_weight_bps": 1000,
            "rationale": "test",
        })
        registry = get_registry()
        registry.register(fake)

        router._primary_provider_type = LLMProvider.FAKE
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )
        response = await router.generate(request)

        assert response.provider == LLMProvider.FAKE
        assert "TRADE" in response.content

    @pytest.mark.asyncio
    async def test_fallback_disabled_no_other_provider_called(self, router):
        """fallback 비활성화 시 다른 공급자 호출 안 함."""
        fake = FakeProvider(default_response={
            "outcome": "TRADE",
            "side": "BUY",
            "target_weight_bps": 1000,
            "rationale": "test",
        })
        registry = get_registry()
        registry.register(fake)

        router._primary_provider_type = LLMProvider.OLLAMA
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )

        with pytest.raises(RuntimeError, match="Configured provider not available"):
            await router.generate(request)

    @pytest.mark.asyncio
    async def test_ollama_failure_no_fake_fallback(self, router):
        """Ollama 연결 실패 시 FakeProvider로 전환 안 함."""
        router._primary_provider_type = LLMProvider.OLLAMA
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )

        with pytest.raises(RuntimeError, match="Configured provider not available"):
            await router.generate(request)

    @pytest.mark.asyncio
    async def test_ai_failure_no_order_generated(self, router):
        """AI 응답 오류 시 주문 생성 안 함 (예외 발생)."""
        fake = FakeProvider(default_response=None, fail_after_calls=0)
        registry = get_registry()
        registry.register(fake)

        router._primary_provider_type = LLMProvider.FAKE
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )

        with pytest.raises(Exception):
            await router.generate(request)
class TestProviderRouterFallbackEnabled:
    """ProviderRouter fallback 활성화 시 동작 테스트."""

    @pytest.fixture
    def router(self):
        """fallback 활성화된 라우터 생성."""
        budget = BudgetConfig(max_calls_per_run=10)
        return ProviderRouter(budget=budget, fallback_enabled=True)

    @pytest.fixture(autouse=True)
    def clear_registry(self):
        registry = get_registry()
        registry._providers.clear()
        yield
        registry._providers.clear()

    @pytest.mark.asyncio
    async def test_fallback_to_fake_when_primary_unavailable(self, router):
        """주 공급자 사용 불가 시 FakeProvider로 폴백."""
        fake = FakeProvider(default_response={
            "outcome": "TRADE",
            "side": "BUY",
            "target_weight_bps": 1000,
            "rationale": "fallback test",
        })
        registry = get_registry()
        registry.register(fake)

        router._primary_provider_type = LLMProvider.OLLAMA
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )
        response = await router.generate(request)

        assert response.provider == LLMProvider.FAKE
        assert "fallback test" in response.content


class TestProviderRouterGenerateStructured:
    """ProviderRouter generate_structured 엄격한 선택 정책 테스트."""

    @pytest.fixture
    def router(self):
        budget = BudgetConfig(max_calls_per_run=10)
        return ProviderRouter(budget=budget, fallback_enabled=False)

    @pytest.fixture(autouse=True)
    def clear_registry(self):
        registry = get_registry()
        registry._providers.clear()
        yield
        registry._providers.clear()

    @pytest.mark.asyncio
    async def test_structured_same_policy_as_generate(self, router):
        """generate_structured도 동일한 엄격한 선택 정책 적용."""
        fake = FakeProvider(default_response={
            "outcome": "TRADE",
            "side": "BUY",
            "target_weight_bps": 1000,
            "rationale": "structured test",
        })
        registry = get_registry()
        registry.register(fake)

        router._primary_provider_type = LLMProvider.FAKE
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )
        schema = {"type": "object", "properties": {"outcome": {"type": "string"}}}

        response = await router.generate_structured(request, schema)

        assert response.provider == LLMProvider.FAKE
        assert "structured test" in response.content

    @pytest.mark.asyncio
    async def test_structured_fallback_disabled_no_fallback(self, router):
        """generate_structured도 fallback 비활성화 시 폴백 안 함."""
        router._primary_provider_type = LLMProvider.OLLAMA
        router._initialized = True

        request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
        )
        schema = {"type": "object"}

        with pytest.raises(RuntimeError, match="Configured provider not available"):
            await router.generate_structured(request, schema)
# 실제 Ollama 서버 연동 테스트는 별도 마커로 분리
# pytest -m real_ollama 로만 실행됨
@pytest.mark.real_ollama
class TestRealOllamaIntegration:
    """실제 로컬 Ollama 서버 연동 테스트.

    이 테스트는 실제 로컬 Ollama 서버(http://127.0.0.1:11434)와
    qwen3.5:9b 모델을 사용하여 연결을 검증한다.

    주의: Ollama 서버가 실행 중이고 모델이 설치되어 있어야 한다.
    """

    @pytest.fixture
    def provider(self):
        return OllamaProvider(
            base_url="http://127.0.0.1:11434",
            model="qwen3.5:9b",
            timeout=60.0,
        )

    @pytest.fixture(autouse=True)
    async def check_ollama_available(self, provider):
        """Ollama 서버가 사용 가능한지 확인하고, 아니면 테스트를 건너뜀."""
        try:
            is_healthy = await provider.health_check()
            if not is_healthy:
                pytest.skip("Ollama 서버가 응답하지 않음")
        except Exception:
            pytest.skip("Ollama 서버에 연결할 수 없음")

    @pytest.mark.asyncio
    async def test_real_connection(self, provider):
        """실제 Ollama 서버 연결 테스트."""
        is_healthy = await provider.health_check()
        assert is_healthy, "Ollama 서버가 응답하지 않음"

    @pytest.mark.asyncio
    async def test_real_generate_text(self, provider):
        """실제 텍스트 생성 테스트."""
        request = AIRequest(
            system_prompt="You are a helpful assistant.",
            user_prompt="Say hello in Korean.",
            response_format="text",
            max_tokens=50,
            temperature=0.7,
        )

        response = await provider.generate(request)

        assert response is not None
        assert response.provider == LLMProvider.OLLAMA
        assert response.model == "qwen3.5:9b"
        assert len(response.content) > 0
        assert response.latency_ms > 0
        assert response.input_tokens > 0
        assert response.output_tokens > 0
        print(f"Text response: {response.content}")
        print(f"Latency: {response.latency_ms}ms")

    @pytest.mark.asyncio
    async def test_real_generate_json(self, provider):
        """실제 JSON 생성 테스트 (투자 판단 형식)."""
        request = AIRequest(
            system_prompt="You are an investment analyst. Respond with valid JSON only.",
            user_prompt="Analyze AAPL stock. Return JSON with outcome, side, target_weight_bps, rationale.",
            response_format="json",
            max_tokens=200,
            temperature=0.3,
        )

        response = await provider.generate(request)

        assert response is not None
        assert response.provider == LLMProvider.OLLAMA
        assert response.model == "qwen3.5:9b"
        assert len(response.content) > 0
        assert response.latency_ms > 0

        # JSON 파싱 가능 여부 확인
        import json
        try:
            parsed = json.loads(response.content)
            assert "outcome" in parsed
            assert "side" in parsed
            assert "target_weight_bps" in parsed
            assert "rationale" in parsed
            print(f"JSON response: {parsed}")
        except json.JSONDecodeError:
            pytest.fail(f"Response is not valid JSON: {response.content}")

    @pytest.mark.asyncio
    async def test_real_generate_structured(self, provider):
        """실제 구조화된 출력 테스트."""
        request = AIRequest(
            system_prompt="You are an investment analyst. Respond with valid JSON only.",
            user_prompt="Analyze TSLA stock. Return JSON with outcome, side, target_weight_bps, rationale.",
            response_format="json",
            max_tokens=200,
            temperature=0.3,
        )

        schema = {
            "type": "object",
            "properties": {
                "outcome": {"type": "string", "enum": ["TRADE", "NO_TRADE", "BLOCKED"]},
                "side": {"type": "string", "enum": ["BUY", "SELL"]},
                "target_weight_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
                "rationale": {"type": "string"}
            },
            "required": ["outcome", "side", "target_weight_bps", "rationale"]
        }

        response = await provider.generate_structured(request, schema)

        assert response is not None
        assert response.provider == LLMProvider.OLLAMA
        assert response.model == "qwen3.5:9b"
        assert len(response.content) > 0
        assert response.latency_ms > 0

        import json
        try:
            parsed = json.loads(response.content)
            assert "outcome" in parsed
            assert "side" in parsed
            assert "target_weight_bps" in parsed
            assert "rationale" in parsed
            assert parsed["outcome"] in ["TRADE", "NO_TRADE", "BLOCKED"]
            assert parsed["side"] in ["BUY", "SELL"]
            assert 0 <= parsed["target_weight_bps"] <= 10000
            print(f"Structured response: {parsed}")
        except json.JSONDecodeError:
            pytest.fail(f"Response is not valid JSON: {response.content}")

    @pytest.mark.asyncio
    async def test_response_time_within_limit(self, provider):
        """응답 시간이 제한 내인지 확인."""
        request = AIRequest(
            system_prompt="You are a helpful assistant.",
            user_prompt="Say hello.",
            response_format="text",
            max_tokens=20,
            temperature=0.7,
        )

        response = await provider.generate(request)

        assert response.latency_ms < 60000, f"응답 시간이 너무 김: {response.latency_ms}ms"
        print(f"Response time: {response.latency_ms}ms")

    @pytest.mark.asyncio
    async def test_model_name_and_provider_recorded(self, provider):
        """모델명과 공급자가 올바르게 기록되는지 확인."""
        request = AIRequest(
            system_prompt="Test",
            user_prompt="Test",
            response_format="text",
        )

        response = await provider.generate(request)

        assert response.provider == LLMProvider.OLLAMA
        assert response.model == "qwen3.5:9b"
        assert response.raw_response is not None
        assert response.raw_response.get("model") == "qwen3.5:9b"
