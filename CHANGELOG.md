# Changelog — SYMBIOTA / MUTACORE

Todas as mudanças notáveis deste projeto serão documentadas neste arquivo.

O formato é baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/),
e este projeto adere a [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [Unreleased] - Em desenvolvimento

### Adicionado
- Estrutura inicial do repositório organizado
- Documentação completa: SYMBIOTA.md, CONTINUITY.md, DEVELOPMENT.md, SUMMARY_SIMPLE.md
- CI/CD pipelines (Rust + Python) com GitHub Actions
- Templates de PR, Issues (bug, feature, task)
- Configurações de qualidade: ruff, mypy, clippy, rustfmt, cargo-audit, cargo-deny

## [0.8.0] - 2026-10-13

### Adicionado
- **Python**: consumo profundo de ETW (`etw_consumer.py`) — Camada 1
  - Ciclo completo: `StartTraceW` → `EnableTraceEx2` → `OpenTraceW` → `ProcessTrace`
    → `ControlTraceW(STOP)` → `CloseTrace`
  - Estruturas `GUID`/`EVENT_TRACE_HEADER`/`EVENT_HEADER`/`EVENT_RECORD` com
    tamanhos conferidos contra a documentação (16/4/72/96)
  - Parsing de payload: `read_counted_string()` (UTF-16), `parse_process_start()`
    (ProcStart_V2 → PID/PPID/diretório/command line), `image_name_from_path()`
  - Callback `EVENT_RECORD` com filtro por PID e isolamento de payload corrompido
  - `capture_kernel_events()` / `capture_syscall_names()` com degradação honesta
  - `enable_api_audit_policy()` para nomes de API NT (admin)
  - Integração em `HardwareReaInterceptor` via `REAInterceptorConfig.etw_duration_ms`
  - 40 testes (38 locais com payloads sintéticos + 2 de sessão real no CI)
- **CI**: job dedicado de ETW em `windows-latest` (admin) — valida sessão real
  e captura de eventos de imagem

### Corrigido
- `GUID.parse`: `from_buffer_copy(raw, 16)` passava *offset* em vez de ler 16 bytes
- `EVENT_HEADER`: `ThreadId`/`ProcessId` são `ULONG` (4 bytes), não `ULONG64` —
  layout errado desalinharia a leitura de registros do kernel
- `image_name_from_path`: quebrava em caminhos com espaços (`C:\Program Files\...`)
- Rótulo de `syscall_source` distingue nomes reais (ETW) de contadores

## [0.7.0] - 2026-10-13

### Adicionado
- **Python**: sensor de hardware real (`hardware_sensor.py`) — substitui o sensor simulado
  - T0 `PROCESS_METRICS`: `psapi.GetProcessMemoryInfo`, `kernel32.GetProcessTimes`,
    `GetProcessIoCounters`, `VirtualQueryEx` (Windows); `/proc/{stat,statm,io,maps}` (Linux)
  - Tiers T1/T2/T3: ETW, eBPF, strace — com **detecção por tentativa real**
  - `HardwareReaInterceptor`: janelas de amostragem real → sinais por deltas quantizados
  - `probe_capabilities()` / `describe_environment()`: relatório honesto do ambiente
  - Assinatura de memória = SHA-256 do mapa real do processo
  - 32 testes + demo `demo_hardware_sensor.py` (prova de leitura real)
- **CI**: execução do sensor real e relatório de disponibilidade ETW em `windows-latest`
  (runners rodam como administrador)

### Corrigido
- `VirtualQueryEx`: avanço incorreto por região (regiões `MEM_FREE` de terabytes travavam o
  scan) e struct/argtypes explícitos — agora lê 256 regiões / 172 MB reais
- `process_name()` falhava após `stop()` (handle já fechado) — nome cacheado na abertura
- `probe_capabilities()` assumia "admin ⇒ ETW disponível"; agora **abre uma sessão real** e
  propaga o `WinError` original
- Cache da sonda ETW perdia o motivo da falha (mensagem genérica)
- Rótulos de `syscalls` honestos: contadores do kernel (`read_ops:573`), nunca nomes inventados

## [0.6.0] - 2026-10-13

### Adicionado
- **Python**: Fase 3 — Camada 3 (Interface Harness) e Camada 4 (Volo-UI)
  - `runtime_adaptation.py`: `RuntimeAdaptationEngine` gera bindings dinâmicos
    Python/Julia a partir do contrato; cache por fingerprint SHA-256; métricas;
    `make_harness_factory()` injetável em `MutacoreEngine`
  - `volo_ui.py`: `VoloUIRenderer` com detecção de capacidades reais, degradação
    (sem cor → sem ANSI, sem unicode → ASCII, estreito → matriz) e **invariante
    de largura** verificada
  - `sandbox.py`: `LogicalSandbox` + `SandboxRegistry` — contenção total de falhas,
    reinício com orçamento, circuit breaker, guarda de payload
  - `MutacoreEngine`: novo parâmetro `harness_factory`; `ActiveHarness.artifact`
    carrega o binding gerado
- **Python**: Fase 4 — benchmarks, caos e property-based testing
  - `benchmarks.py`: 8 operações com p50/p95/p99 e orçamento **p95 < 10ms**
    (pipeline completo ≈1.3ms); CLI com saída texto/JSON
  - `chaos.py`: 4 campanhas de injeção reprodutível de falhas verificando 5 invariantes
  - 28 propriedades Hypothesis + 11 propriedades proptest (Rust)
- **Rust**: `proptest` como dev-dependency; API pública `AlphaContext::depth()`/`is_balanced()`

### Corrigido
- **Binding gerado inválido** para componentes chamados `True`/`class` (keywords Python)
- **Normalização de nomes**: `sensor-i2c.v2` → `SensorI2cV2` (antes `SensorI2c_v2`)
- **Binding com transporte**: usa `getattr(t, "write", t)` em vez de chamar cegamente
- **Volo-UI `_fit()`**: cutava sequências ANSI ao meio; agora reaplica os códigos
- **Dívida técnica #5 (property-based testing)**: resolvida

## [0.5.0] - 2026-10-12

### Adicionado
- **Python**: MCPClient — comunicação com servidor REA externo (`mcp_client.py`)
  - Protocolo MCP: JSON-RPC 2.0 sobre framing JSONL
  - Métodos: `initialize` (handshake/versionamento), `ping`, `rea/subscribe`,
    `rea/capture`, `rea/release`
  - 4 transportes: `LoopbackMcpTransport` (memória), `StdioMcpTransport`
    (subprocesso), `TcpMcpTransport` (asyncio streams), `ProcessStdioTransport`
    (stdio do processo, lado servidor)
  - `McpReaInterceptor`: compõe o cliente como backend do `REAInterceptor`
  - Taxonomia unificada: `McpError` herda `REAInterceptionError`
  - Validação de payload de captura contra `rea_stream.schema.json`
- **Python**: `fake_rea_server.py` — servidor REA de referência executável
  (`python fake_rea_server.py --seed N`) para testes e experimentação manual
- 24 testes MCP: handshake, versionamento, ciclo de sessão, erros JSON-RPC,
  sessão inválida, timeout, 4 transportes (subprocess real + TCP efêmero),
  queda de servidor contida

### Corrigido
- **Bug real**: `REAInterceptor.start()`/`stop()` chamavam hooks sincronamente —
  hooks async (handshake MCP) eram nunca executados. Hooks agora são `async def`
- `feed_engine` resiliente a falha de inicialização do sensor (`strict=True` para propagar)
- `ProcessStdioTransport`: workaround para bug do ProactorEventLoop no Windows

## [0.4.0] - 2026-10-12

### Adicionado
- **Python**: Camada 1 (Sensor Layer) — `reа_interceptor.py` (`REAInterceptor` base)
  - Ciclo de vida completo: `start()`, `stop()`, context manager async
  - `intercept_once()` (captura única validada) e `stream()` (stream contínuo p/ núcleo)
  - `SimulatedReaInterceptor`: backend determinístico com amostragem balanceada
    (entropia empírica exata quando `sample_size` múltiplo do alfabeto)
  - `SyscallTracingReaInterceptor`: interface de captura real por plataforma
    (Linux strace/eBPF, Windows ETW, macOS dtrace) com `UnsupportedPlatformError` honesto
  - `ComponentProfile` + `PRESET_PROFILES` (stable_sensor H=0 → quantum_jitter H=6)
  - `feed_engine()`: glue sensor → loop homeostático com gestão de ciclo de vida
  - Isolamento do sensor: falhas contidas no stream; `max_consecutive_failures`
    encerra stream de sensor degenerado (invariante #7)
  - 38 testes incluindo end-to-end (sensor → núcleo → contrato)

## [0.3.0] - 2026-10-12

### Adicionado
- **Python**: contratos JSON Schema dos dados MUTACORE (`src/python/contracts.py` + `src/python/schemas/`)
  - Schemas Draft 2020-12: `rea_stream.schema.json`, `environment_profile.schema.json`, `interface_contract.schema.json`
  - `serialize/deserialize` com validação na fronteira para ReaStream, EnvironmentProfile, InterfaceContract
  - `ContractValidationError` (herda ValueError) com schema, campo e mensagem
  - Auto-verificação: schemas são validados no load (`Draft202012Validator.check_schema`)
  - 31 testes cobrindo roundtrips, rejeição de entrada inválida e transporte
- **Python**: packaging `py-modules` com `package-data` dos schemas; dependências `jsonschema>=4.0`
- **Docs**: decisão arquitetural sobre PyO3 deferido (ver CONTINUITY.md)

## [0.2.0] - 2026-10-12

### Adicionado
- **Python**: `MutacoreEngine` — núcleo vôlo-adaptativo (`src/python/mutacore_engine.py`)
  - Loop homeostático assíncrono (`run()`) com isolamento de harness — falha no harness não propaga ao núcleo
  - `read_environment_via_rea()`: consome `ReaStream` ou Mapping JSON-like, valida campos obrigatórios
  - `adapt_interface()`: seleção dinâmica de protocolo por banda de entropia (threshold 4.5)
  - `compute_structural_entropy()`: entropia de Shannon base-2 via `np.unique` (robusto a sinais negativos/esparsos)
  - Dataclasses: `ReaStream`, `EnvironmentProfile`, `InterfaceContract` (frozen), `ActiveHarness`
  - 37 testes cobrindo entropia, leitura REA, adaptação, loop, isolamento e fronteiras
- **Rust**: 27 testes unitários inline (`#[cfg(test)]`) + 11 testes de integração
  - `AlphaContext::default()` (clippy compliance)
  - Acessores públicos `rho_t()` e `complexity_of()`
- **Python**: hardening de `HodgeBlockTester` — validação de `dimension >= 1` e matriz quadrada par (ValueError)

### Corrigido
- Rust Cargo.toml: `[[test]]` com path incorreto impedia execução dos testes de integração
- Python pyproject.toml: TOML inválido em `per-file-ignores` (comentário em inline table) → `[tool.ruff.lint.per-file-ignores]`
- Testes Rust: semântica α-iso de shadowing (`λx.λx.x` ≡ `λa.λb.b`) e fronteira Krajicek (complexidade == rho_T passa)

## [0.1.0] - 2026-10-12

### Adicionado
- **Rust**: `origo-overlay` crate com validador de Isomorfismo Alfa
  - `AlphaContext` com rebobinamento estrito de escopo
  - `OrigoAstValidator` com limiares de complexidade Krajicek
  - Testes unitários: isomorfismo idêntico, shadowing, contenção Krajicek
- **Python**: `hodge_automation` para matrizes de Hodge
  - `HodgeBlockTester` com geração de matrizes em bloco diagonal
  - Verificação de decomposição ortogonal com `np.allclose`
  - Script principal com exit code 0/1 para CI
- **Documentação**: `ai_continuity_handbook.md` para handoff IA-IA
- **Spec**: `MutaCore_Symbiota_Especificacao_Fonte_Unica_v1.0.docx` (documento fonte)

### Técnico
- Isomorfismo Alfa: correção formal de vazamento de variáveis ligadas/livres
- Krajicek threshold: limite teórico `rho_T` previne colagem lógica inválida
- Hodge orthogonality: tolerância `1e-7` baseada em precisão double IEEE 754

---

## Legenda

- **Adicionado** — nova funcionalidade
- **Alterado** — mudança em funcionalidade existente
- **Obsoleto** — funcionalidade marcada para remoção futura
- **Removido** — funcionalidade removida
- **Corrigido** — correção de bug
- **Segurança** — correção de vulnerabilidade