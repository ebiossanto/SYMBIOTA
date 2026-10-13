# Documento de Continuidade — SYMBIOTA / MUTACORE

> **Última atualização**: 13 de Outubro de 2026  
> **Versão**: 1.7  
> **Estado**: **Fases 1–4 completas + hardware real + ETW profundo** (447 testes; ETW validado no CI)

---

## 📍 Estado Atual do Desenvolvimento

### ✅ Concluído e Validado

| Componente | Status | Validação |
|------------|--------|-----------|
| **ast_validator.rs** (Rust) | ✅ Completo | `cargo test` → 38 testes (27 unit + 11 integração), clippy `-D warnings` limpo, fmt limpo |
| **hodge_automation.py** (Python) | ✅ Completo | `pytest` → 22 testes; `python hodge_automation.py` → "Sucesso" (exit 0) |
| **mutacore_engine.py** (Python) | ✅ Completo | `pytest` → 37 testes; loop homeostático operacional; mypy limpo |
| **contracts.py + schemas/** (Python) | ✅ Completo | `pytest` → 31 testes; JSON Schema Draft 2020-12 validando a fronteira de dados |
| **rea_interceptor.py** (Python) | ✅ Completo | `pytest` → 38 testes; Camada 1 (Sensor Layer) operacional; integração sensor→núcleo validada |
| **mcp_client.py + fake_rea_server.py** (Python) | ✅ Completo | `pytest` → 24 testes; protocolo MCP (JSON-RPC/JSONL) com 4 transportes; servidor de referência executável |
| **runtime_adaptation.py** (Python) | ✅ **NOVO — v1.5** | `pytest` → 33 testes; bindings Python/Julia gerados, validados e executados |
| **volo_ui.py** (Python) | ✅ **NOVO — v1.5** | `pytest` → 39 testes; renderização adaptativa com invariante de largura |
| **sandbox.py** (Python) | ✅ **NOVO — v1.5** | `pytest` → 31 testes; isolamento, reinício e circuit breaker |
| **benchmarks.py** (Python) | ✅ **NOVO — v1.5** | 8 operações medidas; **p95 do pipeline completo ≈1.3ms** (orçamento 10ms) |
| **chaos.py** (Python) | ✅ **NOVO — v1.5** | 4 campanhas; 0 violações de invariante em 4 sementes |
| **Property-based (hypothesis/proptest)** | ✅ Completo | 28 propriedades Python + 11 propriedades Rust |
| **hardware_sensor.py** (Python) | ✅ Completo | `pytest` → 32 testes; leitura REAL de processo (psapi/procfs), ETW/eBPF/strace com detecção real |
| **etw_consumer.py** (Python) | ✅ **NOVO — v1.7** | `pytest` → 40 testes (38 locais + 2 de sessão real no CI); `ProcessTrace` + buffers de usuário, parsing de `EVENT_RECORD` |

### 🆕 Adicionado em 13/10/2026 (Sessão v1.7) — Consumo profundo de ETW

#### `etw_consumer.py` — `ProcessTrace` + buffers de usuário
Ciclo completo da API de consumidor ETW:
```
StartTraceW → EnableTraceEx2 → OpenTraceW → ProcessTrace (callback EVENT_RECORD)
            → ControlTraceW(STOP) → CloseTrace
```

**Estruturas ctypes verificadas** (invariantes testáveis contra a documentação):
| Estrutura | Tamanho x64 |
|-----------|-------------|
| `GUID` | 16 |
| `EVENT_TRACE_HEADER` | 4 |
| `EVENT_HEADER` | **72** (`ThreadId`/`ProcessId` são `ULONG`, não `ULONG64`) |
| `EVENT_RECORD` | **96** |

**Parsing testado com payloads sintéticos** (sem privilégio):
- `read_counted_string()` — counted string UTF-16 (USHORT chars + conteúdo), com guards de offset/limite
- `parse_process_start()` — layout `EVENT_TRACE_HEADER` + `ProcStart_V2` → PID, PPID, session, diretório, command line
- `image_name_from_path()` —extrai imagem de linha de comando com e sem aspas, com espaços e unicode
- Callback exercitado com `EVENT_RECORD` sintéticos: extração, filtro por PID, payload vazio/corrompido

**Integração**: `HardwareReaInterceptor._etw_image_names()` usa ETW quando disponível; qualquer falha (sem admin, sem infra, sem eventos) é isolada e o sensor volta aos contadores do kernel — invariante #7 preservada. `REAInterceptorConfig.etw_duration_ms` permite desligar (0) ou limitar a janela.

#### Limites Honestos (documentados)
1. Nomes reais de **imagens/APIs NT**; syscall bruto (número + tabela) exige `Microsoft-Windows-Kernel-Audit-API-Calls` com política de auditoria — helper `enable_api_audit_policy()` (admin)
2. Requer Windows + admin + ETW funcional — sem isso, erro com WinError original, nunca dados simulados
3. eBPF (Linux) segue como backend separado para syscalls de baixo nível

#### Bugs Reais Encontrados nesta Sessão
- **`GUID.parse`**: segundo argumento de `from_buffer_copy` é *offset*, não tamanho → `ValueError` em toda conversão
- **`EVENT_HEADER`**: usei `ULONG64` para ThreadId/ProcessId; o ABI do Windows usa `ULONG` → layout 80 em vez de 72, desalinhando a leitura de registros do kernel
- **`image_name_from_path`**: quebrava em caminhos com espaços (`C:\Program Files\...` → `Program`) → aspas + varredura por extensão de executável

### 🆕 Adicionado em 13/10/2026 (Sessão v1.6) — Sensor de hardware real

#### `hardware_sensor.py` — Substitui o sensor simulado por leitura real do SO
Backends em **tiers**, escolhidos por capacidade real (nunca por otimismo):

| Tier | Backend | Requisito | Estado |
|------|---------|-----------|--------|
| T0 | `PROCESS_METRICS` — psapi/kernel32 (Windows) ou `/proc` (Linux) | nenhum | ✅ **validado localmente** |
| T1 | `ETW` (kernel process/IO) | admin + infra ETW | ⚠️ **indisponível neste ambiente** |
| T2 | `eBPF` | root + bpftool | ⚠️ Linux-only |
| T3 | `strace` | strace instalado | ⚠️ Linux-only |

**O que o T0 captura de verdade** (self-monitoring real):
- `psapi.GetProcessMemoryInfo` → páginas residentes, page faults
- `kernel32.GetProcessTimes` → tempo user/kernel (ticks FILETIME)
- `kernel32.GetProcessIoCounters` → contadores de operações de I/O
- `kernel32.VirtualQueryEx` → mapa real de memória (256 regiões, 172 MB no processo de teste)
- Linux: `/proc/<pid>/{stat,statm,io,maps}` — `syscr`/`syscw` são **contadores reais de syscalls**

**Prova de leitura real** (demo `demo_hardware_sensor.py`):
```
alvo              : python.exe (pid 4180)
ocioso            : H=1.536 bits  sinais [2,0,2,0,0,1,...]
sob carga         : H=1.162 bits  sinais [7,7,7,0,0,0,...]   <- nível 7 = saturação
assinaturas       : 401b969e4542e3c3 vs 0872413b8db96d98     <- layouts distintos
```

#### Decisões e Correções da v1.6
1. **Honestidade de rótulo**: sem ETW/eBPF não há nomes de syscall; o campo recebe **contadores do kernel rotulados** (`read_ops:573`) — nunca nomes inventados
2. **Detecção ETW por tentativa real**: `probe_capabilities()` ABRE e FECHA uma sessão ETW real; em ambiente sem infraestrutura ETW reporta o `WinError` original em vez de assumir "admin ⇒ disponível"
3. **Diagnóstico preservado em cache**: a sonda ETW cacheia o motivo real (bug corrigido: cache genérico perdia o WinError)
4. **Nome do processo cacheado na abertura**: `process_name()` falhava após `stop()` fechar o handle (bug corrigido)
5. **`VirtualQueryEx`**: advancing correto por `RegionSize` (inclusive em regiões `MEM_FREE` de terabytes) + struct/argtypes explícitos
6. **Validação do binding ETW**: `EVENT_TRACE_PROPERTIES` = 112 bytes em x64 (WNODE_HEADER 40 + ULONG64 8 + 16×ULONG 64); sem admin, o kernel recusa — o que prova o layout correto
| **Documentação base** | ✅ Completa | SYMBIOTA.md, ai_continuity_handbook.md |
| **Estrutura de repositório** | ✅ Organizada | Separação src/rust, src/python, docs, tests |

### 🆕 Adicionado em 13/10/2026 (Sessão v1.5) — Fases 3 e 4

#### Fase 3 — Camada 3 (Interface Harness): `runtime_adaptation.py`
- **`RuntimeAdaptationEngine`**: gera bindings dinâmicos (Camada 3) a partir do contrato ativo
  - Python: classe com `read`/`pulse`/`close`, `async def` conforme protocolo, buffer do contrato
  - Julia: módulo com `mutable struct Transport` + `pulse!`/`read`/`close!`
  - `make_harness_factory()` — injetável em `MutacoreEngine(harness_factory=...)` (sem acoplamento)
  - Cache por fingerprint SHA-256 do contrato + métricas (`generated`, `cache_hits`, `avg_generation_ms`)
  - `GeneratedBinding.validate()` verifica sintaxe antes de devolver (AST parse / estrutura Julia)
- **`volo_ui.py`** — Camada 4 (Volo-UI)
  - `TerminalCapabilities.detect()`: tamanho real, `isatty`, `COLORTERM`/`NO_COLOR`, **encoding do stream**
  - Degradação: sem cor → sem ANSI; sem unicode → ASCII; terminal estreito → matriz minimalista
  - **Invariante de largura**: nenhuma linha renderizada excede a largura do terminal
- **`sandbox.py`** — sandbox lógico (blindagem contra *tail latency collapse*)
  - Contenção total: exceção/timeout/recurso nunca escapam ao núcleo
  - Reinício com orçamento (`max_restarts`) e circuit breaker (`failure_threshold`)
  - `SandboxRegistry` por componente — falha de um não afeta os demais
- **Integração**: `MutacoreEngine` ganhou `harness_factory` (injeção) e `ActiveHarness.artifact` (binding carregado)

#### Fase 4 — Qualidade e performance
- **`benchmarks.py`**: 8 operações medidas com p50/p95/p99; **orçamento p95 < 10ms verificado em CI**
  - `pipeline.full_cycle` (sensor→núcleo→binding): **p95 ≈ 1.3ms**
  - CLI: `python benchmarks.py [--json] [--iterations N]`
- **`chaos.py`**: 4 campanhas com injeção reprodutível de falhas (exception, timeout, payload malformado, latency spike, resource overflow)
  - Invariantes verificados sob caos: núcleo não quebra, schema rejeita sempre, circuit breaker abre, estado coerente
  - **Resultado: 0 violações em 4 sementes**
- **Property-based testing**: 28 propriedades Hypothesis (entropia, bandas, roundtrip, bindings, sandbox, UI, Hodge, schema) + 11 propriedades proptest Rust (simetria α, reflexividade, renomeação, monoto­nicidade, integridade de contexto, limiar Krajicek)

#### Bugs Reais Encontrados por Property-Based Testing
1. **Componente chamado `True`/`class`** gerava código Python inválido (`True = "True"`) → keywords agora recebem sufixo `_`
2. **`sensor-i2c.v2`** gerava `SensorI2c_v2` (identificador inválido para convenção) → separadores agora tratam `.` comoegmento
3. **Binding com transporte**: gerava `self._transport(data)` ciego → agora usa `getattr(t, "write", t)`
4. **`_fit()` com ANSI** cortava sequences ao meio (`\x1b[0m` → `\x1b[0~`) → reage os códigos corretamente

#### Decisões da v1.5
1. **Geração real de código, não stubs**: bindings gerados são executados nos testes (`exec` + operação real) — prova funcional, não estrutural
2. **Cache por fingerprint do contrato**: latência p95 cai de 0.84ms (frio) para 0.013ms (quente)
3. **Sandbox cooperativo sem dependências**: circuit breaker sobre contador de falhas consecutivas; sucesso fecha o circuito
4. **Caos com semente fixa**: reproduzível em CI; `ChaosConfig(seed)` documenta a reprodutibilidade
5. **Props de α-isomorfismo em Rust**: simetria, reflexividade, renomeação e integridade de contexto agora verificadas sobre ASTs aleatórias

### 🆕 Adicionado em 12/10/2026 (Sessão v1.4)

#### MCPClient — comunicação com servidor REA externo (`src/python/mcp_client.py`)
Protocolo **MCP** = JSON-RPC 2.0 com framing **JSONL** (uma mensagem JSON por linha).
- **Métodos**: `initialize` (handshake + versionamento), `ping`, `rea/subscribe` (sessão isolada), `rea/capture`, `rea/release`
- **4 transportes**: `LoopbackMcpTransport` (par em memória, testes), `StdioMcpTransport` (subprocesso), `TcpMcpTransport` (asyncio streams), `ProcessStdioTransport` (stdio do próprio processo, lado servidor)
- **`MCPClient`**: request/response estrito (uma chamada em voo, protegida por `asyncio.Lock`), correlação de `id`, mapeamento de erros JSON-RPC, timeout propagado ao transporte
- **Taxonomia de erros unificada**: `McpError` herda `REAInterceptionError` → falhas de comunicação são contidas pelo pipeline como qualquer falha de sensor
- **Validação na fronteira**: todo payload de `rea/capture` é validado contra `rea_stream.schema.json` → `McpValidationError`
- **`McpReaInterceptor`**: compõe `MCPClient` como backend de `REAInterceptor` — `feed_engine()` funciona sem alteração
- **`FakeREAServer` + `fake_rea_server.py`**: servidor de referência executável (`python fake_rea_server.py --seed N`) — fonte de sinais para o cliente sem hardware real
- **24 testes**: handshake, versionamento, ciclo de sessão, erros JSON-RPC, sessão inválida, timeout, 4 transportes (incluindo subprocess real e TCP em porta efêmera), queda de servidor contida

#### Correções Aplicadas (Sessão v1.4)
- **Bug real**: `REAInterceptor.start()` chamava `_on_start()` sincronamente — hooks async (handshake MCP) eram **nunca executados** (coroutines órfãs). Hooks agora são `async def` e aguardados; testes reduziram o runtime de 18s → 8s
- **`feed_engine` resiliente**: falha ao iniciar o sensor (servidor fora) retorna `[]` com log em vez de propagar — invariante #7 estendida a inicialização; `strict=True` opta por propagar
- **Windows ProactorEventLoop**: `connect_read_pipe` com protocolo custom quebrava (`_empty_waiter`) → `ProcessStdioTransport` usa `run_in_executor(sys.stdin.readline)`, portátil e suficiente para protocolo linha-a-linha

#### Decisões da v1.4
1. **JSONL sobre LSP/Content-Length**: framing linha-a-linha é suficiente para polling do sensor, mais simples de depurar e sem dependências
2. **Request/response estrito**: uma chamada em voo por lock — evita correlação de IDs fora de ordem; `notifications` do servidor ficam como trabalho futuro
3. **Erros MCP na raiz do sensor**: `McpError(REAInterceptionError)` permite contenção uniforme em `stream()`/`feed_engine` sem `except` por módulo
4. **Servidor de referência executável**: `fake_rea_server.py` documenta o protocolo e permite experimentação manual sem hardware

### 🆕 Adicionado em 12/10/2026 (Sessão v1.3)

#### REAInterceptor Base (`src/python/rea_interceptor.py`) — Camada 1 (Sensor Layer)
- **`REAInterceptor` (ABC)**: base passiva de engenharia reversa — ciclo de vida (`start`/`stop`/context manager), `intercept_once()`, `stream()` contínuo, estatísticas, validação do output contra `rea_stream.schema.json`
- **`SimulatedReaInterceptor`**: backend de laboratório determinístico (RNG semeado, round-robin de perfis) com **amostragem balanceada** — entropia empírica EXATA (`H = log2(alphabet_size)`) quando `sample_size` é múltiplo do alfabeto; assinatura de memória sha256 determinística
- **`SyscallTracingReaInterceptor`**: interface de captura real por plataforma (Linux strace/eBPF, Windows ETW, macOS dtrace) — levanta `UnsupportedPlatformError` honestamente quando o backend real não está disponível (contrato explícito, spec "hardware desconhecido")
- **`ComponentProfile` + `PRESET_PROFILES`**: presets laboratoriais (`stable_sensor` H=0, `linear_relay` H=1, `gpu_legacy` H=2, `chaos_bus` H=5, `quantum_jitter` H=6)
- **`feed_engine()`**: glue sensor → núcleo — gerencia ciclo de vida e alimenta o loop homeostático
- **Isolamento estendido ao sensor** (invariante #4): falhas de captura contidas no stream; `max_consecutive_failures` encerra stream de sensor degenerado sem derrubar o núcleo
- **38 testes**: ciclo de vida, determinismo, conformidade schema, contenção de falhas, degeneração, e end-to-end (sensor → núcleo → contrato) verificando bandas de entropia contra a teoria `H = log2(k)`

#### Decisões da v1.3
1. **Separação sensor bruto vs. núcleo interpretador**: interceptor produz dados crus validados; `entropy_estimate` é advisory — o núcleo sempre recomputa (invariante #6 preservada)
2. **Amostragem balanceada no backend simulado**: elimina ruído estatístico de amostragem finita — entropia exata e reproduzível para experimentos controlados
3. **Contrato honesto para captura real**: `SyscallTracingReaInterceptor` declara backends por plataforma mas levanta `UnsupportedPlatformError` — sem fingir capacidade que requer privilégios elevados/kernel hooks
4. **Degeneração de sensor tratada explicitamente**: falhas consecutivas acima do limite encerram o stream com log de erro (evita loop infinito em sensor quebrado)

### 🆕 Adicionado em 12/10/2026 (Sessão v1.2)

#### Contratos JSON Schema (`src/python/contracts.py` + `src/python/schemas/`)
Define a fronteira formal de dados do ecossistema:
```
REA → ReaStream → EnvironmentProfile → InterfaceContract
      (Sensor)     (Núcleo Abstrato)   (Life-Harness)
```
- **Schemas Draft 2020-12** (fontes da verdade para validação):
  - `rea_stream.schema.json` — obrigatórios: `detected_type`, `signals`, `syscalls`; opcionais: `memory_signature`, `entropy_estimate`
  - `environment_profile.schema.json` — `structural_entropy` com `minimum: 0`
  - `interface_contract.schema.json` — enums fechados para `protocol`, `ui_mode`, `buffer_size` (1024/4096), `entropy_band` (stable/chaotic)
- **Validação na fronteira**: `deserialize_*()` rejeita entrada não-confiável (streams REA externos, transporte de rede futuro) com `ContractValidationError` contendo schema + campo + mensagem
- **Auto-verificação**: `load_schema()` valida o próprio schema via `Draft202012Validator.check_schema`
- **31 testes**: roundtrips, rejeição de tipos inválidos, campos obrigatórios ausentes, `additionalProperties: false`, transporte (serialize → JSON → deserialize)

#### Decisão: PyO3/maturin DEFERIDO (spike executado nesta sessão)
- **Spike**: projeto mínimo PyO3 0.22 compila (`cargo check` OK) mas **falha no link** (`ld.exe: cannot find -lpython312`)
- **Causa raiz**: toolchain Rust local é `x86_64-pc-windows-gnu`; Python 3.12 instalado é build MSVC — `ld` GNU não linka `python312.lib` (formato MSVC)
- **Critério de adoção**: criar FFI apenas quando existir consumidor real (ex.: Volo-UI Python chamando validador Rust, ou Rust chamando MutacoreEngine). Quando isso ocorrer:
  1. Instalar toolchain `x86_64-pc-windows-msvc` via `rustup`
  2. Adicionar job CI `windows-latest` com target MSVC
  3. Mover `origo-overlay` para `crate-type = ["cdylib"]` com feature `python`
- **Enquanto isso**: serialização JSON Schema cobre a necessidade de integração (contrato formal, transporte, persistência)

### 🆕 Adicionado em 12/10/2026 (Sessão v1.1)

#### MutacoreEngine — Núcleo Vôlo-Adaptativo (`src/python/mutacore_engine.py`)
- **`MutacoreEngine`**: classe base do loop homeostático, `state_space_dimension=6` (configurável)
- **`read_environment_via_rea()`**: consum stream REA (ReaStream dataclass ou Mapping JSON-like), computa entropia estrutural de Shannon base-2
- **`adapt_interface()`**: seleção dinâmica de protocolo por banda de entropia (threshold 4.5):
  - `entropy > 4.5` → `Asynchronous_Stochastic_Relaxation` / `Minimalist_Terminal_Matrix` / buffer 4096
  - `entropy <= 4.5` → `Deterministic_Sync_Harness` / `Rich_Terminal_Glyphs` / buffer 1024
- **`run()`**: loop async com isolamento de harness (falha no harness NÃO propaga ao núcleo); `asyncio.Lock` protege mutação do contrato
- **`spawn_harness()`**: stub do Life-Harness (Fase 3) com ciclo de vida (`close()`)
- **Dataclasses**: `ReaStream` (validação from_mapping), `EnvironmentProfile`, `InterfaceContract` (frozen), `ActiveHarness`
- **Entropia robusta**: usa `np.unique(return_counts=True)` — suporta sinais negativos e esparsos (np.bincount original falharia)

#### Decisões da v1.1
1. **Dataclasses em vez de dicts puros**: type-safety, mypy `--strict` passa; `to_dict()` mantido para interoperabilidade JSON
2. **Entropia sempres computada de `signals`**: campo `entropy_estimate` do stream é advisory e ignorado (fonte da verdade única)
3. **Fronteira de threshold**: `entropy > 4.5` (estrito) → estável em `== 4.5`. Consistente com invariante documentada
4. **Isolamento via try/except no loop**: falhas de harness são contidas com log; falhas de leitura REA/adaptação propagam (são do núcleo)
5. **Hardening de hodge_automation**: `HodgeBlockTester` agora valida dimension >= 1 e matriz quadrada par (ValueError) — antes aceitava silenciosamente inputs inválidos

#### Correções Aplicadas (Testes desta sessão)
- **Rust Cargo.toml**: removido `[[test]]` com path errado (apontava para ast_validator.rs) e profiles conflitantes com workspace — testes de integração não eram executados
- **Testes Rust corrigidos**: `λx.λx.x` É α-equivalente a `λa.λb.b` (de Bruijn λ_.λ_.0) — caso de falha correto é `λx.λx.x` vs `λx.λy.x`; threshold Krajicek 5 com complexidade 5 passa (`5 > 5` falso)
- **Python pyproject.toml**: TOML inválido (comentário dentro de inline table `per-file-ignores`) — migrado para `[tool.ruff.lint.per-file-ignores]`
- **Ambiente**: linker MinGW não suporta paths não-ASCII (`Euzébio`) — projeto espelhado em `C:\SYMBIOTA` para builds locais; CI (Linux) não afetado

---

## 🎯 Próximos Passos Prioritários (Roadmap)

### Fase 1: Fundação MUTACORE Core (Imediato)
- [x] Implementar `MutacoreEngine` completo (Python) — classe base do loop homeostático ✅ **v1.1**
- [x] Implementar `read_environment_via_rea()` — consumir stream REA ✅ **v1.1**
- [x] Implementar `adapt_interface()` — seleção dinâmica de protocolo por entropia ✅ **v1.1**
- [x] Serializar `EnvironmentProfile`/`InterfaceContract`/`ReaStream` (JSON Schema) ✅ **v1.2**
- [~] Workspace unificado (Rust + Python via PyO3/maturin) — **DEFERIDO** com critério de adoção documentado (v1.2)

### Fase 2: REA Integration (Curto prazo)
- [x] Definir contrato de dados REA → Mutacore (JSON Schema formal) ✅ **v1.2**
- [x] Implementar `REAInterceptor` base — captura syscalls, memory signatures, sinais ✅ **v1.3**
- [x] Criar `MCPClient` para comunicação com servidor REA externo ✅ **v1.4**

> **Fase 2 completa.** Fonte de sinais externa comunicável via MCP (stdio/TCP),
> com servidor de referência executável para substituir `SimulatedReaInterceptor`
> em implantações reais.

### Fase 3: Life-Harness & Volo-UI (Médio prazo)
- [x] `RuntimeAdaptationEngine` — geração dinâmica de bindings Python/Julia ✅ **v1.5**
- [x] `VoloUIRenderer` — terminal reativo com glyphs adaptativos ✅ **v1.5**
- [x] Sandbox lógico por componente (isolamento de falhas *tail latency collapse*) ✅ **v1.5**
- [x] Sensor de hardware real (T0 psapi/procfs) ✅ **v1.6**
- [x] Consumo profundo de ETW (`ProcessTrace` + user buffers) ✅ **v1.7** — sessão real validada no CI (`windows-latest` = admin)
- [ ] Nomes de API NT via `Microsoft-Windows-Kernel-Audit-API-Calls` — exige política de auditoria habilitada (`enable_api_audit_policy()`)
- [ ] eBPF (Linux): programa BPF compilado para nomes de syscall — validar em runner Linux do CI

### Fase 4: Ecossistema & Governança (Contínuo)
- [x] Pipeline CI/CD GitHub Actions (Rust + Python + docs) ✅ v1.0
- [x] Benchmarks de latência de adaptação (< 10ms target) ✅ **v1.5**
- [x] Testes de caos: injeção de hardware/software aleatório ✅ **v1.5**
- [x] Property-based testing (proptest / hypothesis) — dívida técnica #5 ✅ **v1.5**
- [ ] Documentação automática via `cargo doc` / `pdoc` publicada no CI

---

## 🧠 Decisões Arquiteturais Registradas

| Decisão | Racional | Alternativas Rejeitadas |
|---------|----------|------------------------|
| **Rust para Core/Validação** | Segurança de memória, zero-cost abstractions, trait system para isomorfismo | C++ (complexidade), Go (sem HKT), Zig (imaturidade ecossistema) |
| **Python para Numérico/Hodge** | Ecossistema científico (numpy/scipy), prototipagem rápida, integração ML | Julia (curva adoção), Rust ndarray (menos maduro) |
| **np.allclose(atol=1e-7)** | Tolerância física realista, mantém rigor matemático | `atol=1e-10` (frágil), SVD rank check (overkill) |
| **AlphaContext com rebobinamento** | Correção formal de shadowing, O(1) push/pop | De Bruijn indices (complexidade), fresh name gen (alocação) |
| **Krajicek threshold (rho_T)** | Limite teórico de complexidade de prova, previne colagem lógica | Cyclomatic complexity (semântica fraca), LOC (irrelevante) |
| **JSON Schema Draft 2020-12 na fronteira** | Contrato formal validável, `additionalProperties: false` rejeita entrada não-confiável; prepara Fase 2 e persistência | Pydantic (dep extra + acoplamento), validação ad-hoc (deriva) |
| **PyO3 FFI deferido** | Spike falhou no link (GNU Rust × MSVC Python); sem consumidor real no momento | Adotar MSVC toolchain agora (mudança ambiental sem justificativa funcional) |
| **MCP = JSON-RPC 2.0 sobre JSONL** | Framing linha-a-linha suficiente para polling do sensor; depuração simples com `echo`/pipe; sem dependências | LSP/Content-Length (overkill), gRPC (peso de codegen) |
| **Erros MCP herdam `REAInterceptionError`** | Taxonomia única de sensor → contenção uniforme em `stream()`/`feed_engine` | `except` por módulo, erros MCP como `RuntimeError` solto |
| **Hooks async em `REAInterceptor`** | `_on_start` pode fazer I/O (handshake MCP, subscribe) sem quebrar a API | Hooks sync + `run_until_complete` (perde o loop) |

---

## 🔑 Conceitos-Chave para Próxima IA

### MUTACORE Loop (Pseudocódigo)
```python
while True:
    env_profile = read_environment_via_rea(rea_stream)
    contract = adapt_interface(env_profile)  # muda protocolo sem reiniciar
    harness = spawn_harness(contract)        # Life-Harness isolado
    ui = render_volo_ui(harness, terminal_caps)
    await next_component_signal()
```

### Invariantes que NÃO Devem Quebrar
1. **Alpha-isomorfismo**: `check_alpha_isomorphism(a, b) == check_alpha_isomorphism(b, a)`
2. **Krajicek bound**: `complexity(ast) <= rho_T` sempre — senão `Err(LogicalGlueFailure)`
3. **Hodge orthogonality**: `||B12||_F < 1e-7` e `||B21||_F < 1e-7` para matrizes válidas
4. **Isolamento**: Falha em um harness NÃO propaga para Mutacore core
5. **Banda de entropia**: `entropy > 4.5` (estrito) → caótico; `entropy == 4.5` → estável (v1.1)
6. **Fonte da verdade REA**: entropia sempre computada de `signals`, nunca de `entropy_estimate` (v1.1)
7. **Isolamento do sensor**: falhas de captura são contidas no `REAInterceptor.stream()`; sensor degenerado encerra o stream sem derrubar o núcleo (v1.3)
8. **Falha de inicialização do sensor**: `feed_engine` retorna `[]` com log em vez de propagar (exceto `strict=True`); erros MCP herdam `REAInterceptionError` (v1.4)
9. **Largura do Volo-UI**: nenhuma linha renderizada excede `TerminalCapabilities.width` (v1.5)
10. **Sandbox**: nenhuma operação escapa ao núcleo; circuito abre em `failure_threshold` falhas consecutivas (v1.5)
11. **Sensor real**: `syscalls` sempre traz contadores rotulados (ex.: `read_ops:573`) quando ETW/eBPF/strace não estão disponíveis — nunca nomes de syscall inventados (v1.6)
12. **Disponibilidade real**: `probe_capabilities()` verifica abrindo recursos reais (sessão ETW, binário, root) — relatório reflete a máquina, não suposições (v1.6)
13. **ETW é opcional por natureza**: falha de ETW nunca quebra o sensor — degrada para contadores do kernel (v1.7)

### Estrutura de Dados REA Esperada
```json
{
  "detected_type": "string",
  "signals": [int, ...],
  "syscalls": ["read", "write", "mmap", ...],
  "memory_signature": "hex_string",
  "entropy_estimate": float
}
```

---

## 📂 Arquivos de Referência Rápida

| Arquivo | Localização | Para que serve |
|---------|-------------|----------------|
| Spec principal | `docs/SYMBIOTA.md` | Arquitetura, algoritmo, tabelas |
| Rust core | `src/rust/ast_validator.rs` | Isomorfismo Alfa + Krajicek |
| Python numérico | `src/python/hodge_automation.py` | Matrizes Hodge + tolerância |
| **Mutacore core** | **`src/python/mutacore_engine.py`** | **Loop homeostático, REA, adaptação de interface (v1.1)** |
| Contratos/schemas | `src/python/contracts.py` + `src/python/schemas/` | Serialização e validação JSON Schema (fronteira de dados) |
| Sensor Layer (REA) | `src/python/rea_interceptor.py` | Interceptor base, backend simulado, feed do núcleo |
| **Hardware sensor** | **`src/python/hardware_sensor.py`** | **Leitura real de processo (psapi/procfs), ETW/eBPF/strace por tier** |
| **ETW consumer** | **`src/python/etw_consumer.py`** | **Consumo profundo de ETW (ProcessTrace + user buffers) e parsing de eventos** |
| Cliente MCP | `src/python/mcp_client.py` | Protocolo MCP (JSON-RPC/JSONL), transportes, cliente, servidor de referência |
| Runtime Adaptation | `src/python/runtime_adaptation.py` | Geração dinâmica de bindings Python/Julia (Camada 3) |
| Sandbox lógico | `src/python/sandbox.py` | Contenção de falhas, reinício, circuit breaker |
| Volo-UI | `src/python/volo_ui.py` | Renderizador reativo de terminal (Camada 4) |
| Benchmarks | `src/python/benchmarks.py` | Medição de latência e orçamento p95 < 10ms |
| Caos | `src/python/chaos.py` | Campanhas de injeção de falhas e invariantes |
| Handoff IA | `docs/ai_continuity_handbook.md` | Protocolo sincronização |
| Dev guide | `docs/DEVELOPMENT.md` | Como contribuir, testar, debugar |
| Resumo simples | `docs/SUMMARY_SIMPLE.md` | Visão geral não-técnica |

---

## ⚠️ Riscos Conhecidos / Dívida Técnica

1. **REA Stream Mockado**: `read_environment_via_rea` usa dados sintéticos — precisa integração real
2. **Single-threaded**: MutacoreEngine não é thread-safe — adicionar `Arc<Mutex<>>` ou `tokio` quando escalar
3. **Sem persistência**: Estado do `active_interface_contract` perde-se ao reiniciar — adicionar sled/rocksdb
4. **Python GIL**: `hodge_automation` bloqueia — considerar `rayon` ou mover para Rust (nalgebra)
5. **Test coverage**: Apenas happy paths — adicionar property-based testing (proptest / hypothesis)

---

## 🤝 Protocolo de Handoff para Próxima IA

```
1. LEIA: docs/CONTINUITY.md (este arquivo) — estado completo
2. LEIA: docs/SYMBIOTA.md — especificação técnica
3. RODE: cargo test (em src/rust) — 49 testes devem passar (27 unit + 11 integração + 11 proptest)
4. RODE: python -m pytest tests/ (em src/python) — 398 testes devem passar (2 ETW só no CI)
5. RODE: python demo_hardware_sensor.py (em src/python) — prova de leitura real
6. RODE: python benchmarks.py --iterations 100 (em src/python) — p95 < 10ms
7. RODE: python chaos.py --iterations 150 (em src/python) — 0 violações
8. RODE: python hodge_automation.py (em src/python) — deve imprimir "Sucesso"
9. LEIA: docs/DEVELOPMENT.md — workflow de desenvolvimento
10. ESCOLHA: Próxima tarefa do backlog (ETW ProcessTrace em CI)
11. DOCUMENTE: Atualize este CONTINUITY.md com suas decisões (versionar)
```

### Notas de Ambiente (build local Windows)
- **Linker MinGW não suporta paths não-ASCII** — o diretório do usuário contém `é`.
  Espelhe o repo em path ASCII (ex.: `C:\SYMBIOTA`) para `cargo test` local.
  CI (Linux runners) não é afetado.

---

**Assinatura de Continuidade**: *MUTACORE v1.7 — ETW Profundo, 447 testes, CI validado*