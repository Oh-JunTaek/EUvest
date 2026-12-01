"""AI Provider 연동 테스트 - HTTP 요청 모킹으로 검증.

이 테스트는 실제 Ollama/OpenAI 서버를 호출하지 않고,
httpx 요청을 모킹하여 AI Provider의 동작을 검증한다.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from invest_agent.ai.ollama import OllamaProvider
from invest_agent.ai.protocol import AIRequest, LLMProvider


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
