# 11 — 로컬 Ollama 연동 준비 상태

## 개요
로컬 GPU 환경(Ryzen 7 5700X3D + RX 9060 XT 16GB + RAM 32GB)에서 qwen3.5:9b 모델을 Ollama로 실행하고, 투자 판단 엔진(AI Provider)에 연결하기 위한 준비 상태 문서다.

## 환경 설정

### Ollama 서버
- **주소**: `http://localhost:11434` (기본값)
- **모델**: `qwen3.5:9b` (또는 `qwen2.5:7b-instruct-q4_k_m` 등 호환 모델)
- **필수 기능**: `/api/generate` (스트리밍/비스트리밍), `/api/tags` (모델 목록), JSON 모드 지원

### 설정 파일 (`config/settings.local.yaml`)
```yaml
ai:
  provider: "ollama"
  model: "qwen3.5:9b"
  fallback_enabled: false
  max_calls_per_run: 4
  max_calls_per_day: 20
  max_input_tokens: 12000
  max_output_tokens: 2500
  timeout_seconds: 120
  endpoint: "http://localhost:11434"
  api_key: null  # Ollama는 인증 불필요
```

### 환경변수 (`.env`)
```bash
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen3.5:9b
INVEST_LLM_BASE_URL=http://localhost:11434
INVEST_LLM_MODEL=qwen3.5:9b
```

## JSON 구조화 응답 계약

Ollama의 `format: "json"` 옵션을 사용하여 다음 스키마 준수를 강제한다.

### 입력 스키마 (AIRequest)
```json
{
  "system_prompt": "You are an investment decision engine...",
  "user_prompt": "Thesis: ...\nMarket Context: ...",
  "temperature": 0.1,
  "max_tokens": 1000,
  "response_format": "json",
  "stop_sequences": null
}
```

### 출력 스키마 (DecisionProposal)
```json
{
  "type": "object",
  "properties": {
    "outcome": {"type": "string", "enum": ["TRADE", "NO_TRADE"]},
    "side": {"type": "string", "enum": ["BUY", "SELL"]},
    "target_weight_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
    "current_weight_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
    "rationale": {"type": "string", "minLength": 10},
    "evidence_ids": {"type": "array", "items": {"type": "string"}}
  },
  "required": ["outcome", "rationale"],
  "additionalProperties": false
}
```

**주의**: `outcome=TRADE`일 때만 `side` 필수. `outcome=NO_TRADE`면 `side` 생략.

## 응답 유효성 검증

### 필수 검증 항목
1. **JSON 파싱 성공**: `json.loads(response.content)` 예외 없음
2. **스키마 준수**: `jsonschema.validate(instance, schema)` 통과
3. **필수 필드 존재**: `outcome`, `rationale` 필수
4. **Enum 값 검증**: `outcome` ∈ {TRADE, NO_TRADE}, `side` ∈ {BUY, SELL}
5. **범위 검증**: `target_weight_bps` ∈ [0, 10000]
5. **이유 길이**: `rationale` ≥ 10자

### 실패 시 처리
- 파싱/검증 실패 → `NO_TRADE`로 폴백, 사유 기록
- 응답 타임아웃/연결 실패 → `ProviderRouter`가 FAKE provider로 폴백

## 타임아웃 및 연결 실패 처리

| 상황 | 처리 |
|------|------|
| 연결 거부 (`ConnectError`) | 즉시 FAKE provider 폴백, 로그 기록 |
| 타임아웃 (`TimeoutException`) | 재시도 3회 후 FAKE 폴백 |
| HTTP 5xx | 지수 백오프 재시도 (최대 3회) 후 FAKE 폴백 |
| HTTP 4xx (400, 401, 403) | 즉시 실패, 재시도 안 함, 알림 |
| JSON 파싱 실패 | FAKE 폴백, 원문 로그 저장 |
| 스키마 검증 실패 | FAKE 폴백, 검증 오류 로그 저장 |

## 모델명과 공급자 기록

모든 AI 응답은 `AIResponse`에 다음 메타데이터 포함:
- `provider`: `LLMProvider.OLLAMA`
- `model`: 실제 사용된 모델명 (예: `qwen3.5:9b`)
- `input_tokens`, `output_tokens`: 추정 토큰 수
- `latency_ms`: 응답 지연 시간
- `timestamp`: UTC ISO8601
- `raw_response`: 원본 HTTP 응답 (민감 정보 필터링 후)

## OFFLINE_SIM과 MockBroker 유지

- **OFFLINE_SIM**: 실제 주문 전송 없이 MockBroker로 모의 체결
- **MockBroker**: SQLite DB에 현금/포지션/체결 기록 영속화
- **위험관리**: `RiskGate`가 주문 전 검증 (한도, 중복, 노출)
- **실제 주문 차단**: `execution.allow_live_orders=false`, `kill_switch=true`

## 모델 응답 오류 발생 시 주문 차단

```
AI 응답 오류 (파싱/검증/타임아웃/연결 실패)
    ↓
ProviderRouter가 FAKE provider로 폴백
    ↓
FAKE provider는 기본 NO_TRADE 반환 (설정 가능)
    ↓
Orchestrator가 NO_TRADE 수신 → 주문 생성 안 함
    ↓
RunOnceResult: decision_outcome=NO_TRADE, orders_created=0
```

## 네트워크 제한과 안전 정책 충돌 시 해결 방안

### 문제
- OFFLINE_SIM은 외부 네트워크 차단 의도
- 로컬 Ollama는 `localhost:11434`로 루프백 접속 필요

### 해결 방안
1. **로컬호스트 예외**: 방화벽/네트워크 정책에서 `127.0.0.1:11434` 허용
2. **Docker 네트워크**: Ollama를 컨테이너로 실행 시 `host.docker.internal:11434` 또는 브리지 네트워크 사용
3. **설정 분리**: `config/settings.local.yaml`에서 `ai.endpoint`로 명시적 제어
4. **완전 오프라인 폴백**: Ollama 미가동 시 FAKE provider만 사용 (기본 동작)

> **안전 정책 준수**: 네트워크 제한을 임의 해제하지 않음. 로컬 루프백만 허용하며, 외부 인터넷 접속은 차단 유지.

## 실제 지원되는 CLI 실행 명령

### 설정 검증
```bash
uv run invest-agent config validate
uv run invest-agent config show --section ai
```

### 헬스 체크
```bash
uv run invest-agent health check
```

### 단일 실행 (모의)
```bash
# FAKE provider (기본)
uv run invest-agent run-once --asset KRX:005930

# Ollama provider (설정 필요)
uv run invest-agent run-once --asset KRX:005930 --config config/settings.local.yaml
```

### 실험용 DB 준비
```bash
# 빈 DB 생성 (자동 마이그레이션)
uv run invest-agent db init --path data/experiment.db

# 또는 기존 DB 사용
uv run invest-agent run-once --db-path data/experiment.db --asset KRX:005930
```

### 리포트 생성
```bash
uv run invest-agent report daily --db-path data/experiment.db
uv run invest-agent report evaluate --db-path data/experiment.db
uv run invest-agent report leaderboard --db-path data/experiment.db
```

## 실제 연동 전 해결할 문제

| 이슈 | 상태 | 비고 |
|------|------|------|
| Ollama JSON 모드 안정성 | 검증 필요 | `format: "json"` 강제 시 모델별 편차 존재 |
| 토큰 제한 내 프롬프트 구성 | 진행 중 | 컨텍스트 8192 토큰 내 프롬프트 압축 필요 |
| 한국어 금융 용어 이해도 | 검증 필요 | qwen3.5:9b 한글 성능 확인 |
| 응답 지연 시간 | 측정 필요 | 120초 타임아웃 적절성 평가 |
| 동시 실행 시 GPU 메모리 | 확인 필요 | 16GB VRAM에서 다중 모델 로드 가능 여부 |
| FAKE 폴백 동작 검증 | 완료 | 단위 테스트로 검증됨 |

## 테스트 현황

| 테스트 | 상태 |
|--------|------|
| `TestOllamaProvider.test_generate_success` | ✅ 통과 |
| `TestOllamaProvider.test_generate_structured_success` | ✅ 통과 |
| `TestOllamaProvider.test_generate_invalid_json` | ✅ 통과 |
| `TestOllamaProvider.test_generate_connection_error` | ✅ 통과 |
| `TestOllamaProvider.test_generate_timeout` | ✅ 통과 |
| `TestOllamaProvider.test_health_check_success` | ✅ 통과 |
| `TestProviderRouter.test_router_uses_fake_provider` | ✅ 통과 |
| `TestProviderRouter.test_budget_enforcement` | ✅ 통과 |
| `TestFakeProvider.test_fake_provider_default_response` | ✅ 통과 |
| `TestAIProviderIntegration.test_router_initialization_with_settings` | ✅ 통과 |

전체 테스트: **375 passed** (기존 371 + 신규 4 + AI Provider 테스트)

---

*문서 버전: 1.0 | 최종 갱신: 2026-11-29*