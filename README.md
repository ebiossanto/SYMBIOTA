# IA RESEARCH SYMBIOTA

> **MUTACORE (Volo-Adaptive Engine)** — Um núcleo de acoplamento universal que lê assinaturas ambientais e instancia barramentos de comunicação adaptativos em tempo de execução, sem reinicialização.

## 🎯 Visão Geral

O **SYMBIOTA** implementa o **MUTACORE**, um motor de adaptação vôlo-adaptativo que permite ao software acoplar-se dinamicamente a qualquer hardware, protocolo ou componente de software desconhecido. O sistema opera em um loop de controle homeostático e metabólico que:

1. **Detecta** componentes desconhecidos via engenharia reversa passiva (REA)
2. **Mapeia** propriedades geométricas e contratuais via isomorfismo algébrico
3. **Gera** bindings, APIs e UI adaptados dinamicamente (Life-Harness)
4. **Renderiza** interfaces reativas baseadas nas restrições físicas do terminal

## 🏗️ Arquitetura em Camadas

| Camada | Componente | Função |
|--------|------------|--------|
| **1. Sensor Layer (REA)** | Interceptor Base / MCP Client | Engenharia reversa passiva: syscalls, logs binários, sinais elétricos |
| **2. Núcleo Abstrato (Core)** | Isomorfismo Algébrico | Traduz metadados brutos em representações funcionais puras via matrizes de transição probabilísticas |
| **3. Interface Harness** | Runtime Adaptation Engine | Cria bindings Python/Julia que se moldam à linguagem nativa do componente |
| **4. Volo-UI** | Renderizador Reativo Terminal | Monta UI visual baseada em restrições físicas do terminal e complexidade do hardware |

## 🔬 Componentes Técnicos

### Rust: `origo-overlay` (ast_validator.rs)
Validador de **Isomorfismo Alfa** com limiares de **Krajicek** para contenção de falhas de colagem lógica.

- **Problema resolvido**: Vazamento de contexto entre variáveis internas e sombreadas (*shadowing*)
- **Solução**: Mecanismo de rebobinamento estrito na estrutura `AlphaContext` com restauração de escopos ao sair de Abstrações Lambda
- **Testes**: 27 unitários + 11 integração — isomorfismos idênticos, falhas por sombreamento, contenção Krajicek

### Python: `hodge_automation.py`
Automação numérica para **Matrizes de Hodge** — decomposição harmônica do hipercubo de estados.

- **Problema resolvido**: Falhas de ortogonalidade por resíduos de ponto flutuante
- **Solução**: Validação por proximidade assintótica via `np.allclose(..., atol=1e-7)` em vez de igualdade booleana exata
- **Estabilidade**: Testes de decomposição resistentes a imperfeições de truncamento numérico

### Python: `mutacore_engine.py` — MUTACORE Core
**Núcleo vôlo-adaptativo** — o motor do loop homeostático.

- `read_environment_via_rea()`: consome stream REA (dataclass ou JSON), extrai entropia estrutural de Shannon
- `adapt_interface()`: seleciona protocolo por banda de entropia (> 4.5 → `Asynchronous_Stochastic_Relaxation`; ≤ 4.5 → `Deterministic_Sync_Harness`)
- `run()`: loop assíncrono — adapta interface **sem reinicializar**, instanciando harnesses logicamente isolados
- **Isolamento**: falha em um harness não propaga ao núcleo (invariante #4)

### Python: `etw_consumer.py` — Consumo profundo de ETW (Windows)
Nomes **reais** de imagem/API lidos do kernel, não agregados.

- Ciclo completo: `StartTraceW` → `EnableTraceEx2` → `OpenTraceW` → `ProcessTrace` (callback `EVENT_RECORD`) → `ControlTraceW` → `CloseTrace`
- Parsing de payload de kernel: counted strings UTF-16 e layout `ProcStart_V2` (PID/PPID/diretório/command line)
- Requer Windows + admin + ETW funcional — sem isso, erro com o `WinError` real (nunca dados simulados)
- Nomes de API NT opcionais via `Microsoft-Windows-Kernel-Audit-API-Calls` (`enable_api_audit_policy()`)

```python
from etw_consumer import capture_syscall_names, etw_requirements
print(etw_requirements())                      # o que esta máquina suporta
nomes = capture_syscall_names(duration_ms=300) # nomes reais (admin)
```

### Python: `hardware_sensor.py` — Sensor de HARDWARE REAL
Leitura efetiva do sistema operacional (não simulação).

- **T0 (sem privilégio, validado)**: `psapi.GetProcessMemoryInfo`, `GetProcessTimes`, `GetProcessIoCounters`, `VirtualQueryEx` (Windows) · `/proc/{stat,statm,io,maps}` (Linux)
- **Tiers superiores**: ETW (admin), eBPF (root), strace — detectados por **tentativa real**, com o motivo exato quando indisponíveis
- Sinais = deltas reais quantizados (memória/tempo/falhas/IO); a entropia reflete a atividade real do processo
- `memory_signature` = SHA-256 do mapa de memória real
- Demo: `python demo_hardware_sensor.py`

```python
from hardware_sensor import HardwareReaInterceptor, describe_environment
print(describe_environment())          # o que esta máquina realmente suporta

sensor = HardwareReaInterceptor(target_pid=os.getpid())   # observação de processo real
```

### Python: `runtime_adaptation.py` — Camada 3 (Interface Harness)
Gera **bindings dinâmicos** que falam a linguagem nativa do componente.

- `RuntimeAdaptationEngine`: gera classe Python (`read`/`pulse`/`close`, `async` conforme protocolo) ou módulo Julia
- Código gerado é **executável e validado** (sintaxe verificada antes de devolver)
- Cache por fingerprint do contrato: p95 0.84ms (frio) → 0.013ms (quente)
- `make_harness_factory()` — `MutacoreEngine(harness_factory=...)` carrega o binding no harness

### Python: `sandbox.py` — Sandbox Lógico
**Blindagem contra efeito dominó** (`tail latency collapse`).

- Contenção total: exceção, timeout e abuso de recurso **nunca** chegam ao núcleo
- Reinício com orçamento + **circuit breaker** (falhas consecutivas → fast-fail)
- `SandboxRegistry` por componente: falha de um não afeta os demais

### Python: `volo_ui.py` — Camada 4 (Volo-UI)
Renderizador reativo que respeita as restrições físicas do terminal.

- Detecta capacidades reais (tamanho, cor, unicode, encoding do stream)
- Degrada honestamente: sem cor → sem ANSI; console legado → ASCII
- **Invariante**: nenhuma linha excede a largura do terminal

### Python: `benchmarks.py` e `chaos.py` — Fase 4
```bash
python benchmarks.py          # p95 do pipeline completo ≈1.3ms (orçamento 10ms)
python chaos.py --iterations 200
```

### Python: `mcp_client.py` — Cliente MCP (servidor REA externo)
**Protocolo MCP** = JSON-RPC 2.0 sobre JSONL — conecta o MUTACORE a servidores REA externos.

- Métodos: `initialize` (handshake + versionamento de protocolo), `ping`, `rea/subscribe` (sessão isolada), `rea/capture`, `rea/release`
- **4 transportes**: loopback (memória), stdio (subprocesso), TCP, e stdio do próprio processo (lado servidor)
- `McpReaInterceptor` compõe o cliente como backend do sensor — `feed_engine()` funciona sem alteração
- Taxonomia unificada (`McpError` ⊂ `REAInterceptionError`): falha de comunicação é contida como falha de sensor
- Servidor de referência executável: `python fake_rea_server.py` (documenta o protocolo, permite experimentação sem hardware)

### Python: `rea_interceptor.py` — Camada 1 (Sensor Layer)
**Engenharia reversa passiva** — a fronteira de coleta do MUTACORE.

- `REAInterceptor` (base abstrata): ciclo de vida, captura única e stream contínuo, validação do output contra o schema
- `SimulatedReaInterceptor`: backend de laboratório determinístico com amostragem balanceada (entropia exata, sem ruído de amostragem)
- `SyscallTracingReaInterceptor`: interface de captura real (strace/eBPF, ETW, dtrace) — declara backends por plataforma, levanta `UnsupportedPlatformError` honestamente
- `feed_engine()`: conecta o sensor ao loop homeostático — **pipeline end-to-end funcional**
- **Isolamento**: falhas de captura não propagam ao núcleo; sensor degenerado é encerrado com segurança

### Pipeline Completo Funcionando
```
[Sensor Layer]      [Núcleo Abstrato]     [Interface Harness]      [Volo-UI]
REA (simulado/MCP) → MutacoreEngine      → RuntimeAdaptationEngine → Terminal
   ou HARDWARE REAL                        + sandbox isolado        adaptativo
   ReaStream          InterfaceContract     binding Python/Julia
   (schema)           + sandbox isolado     + circuit breaker
```

### Script completo (sensor → núcleo → binding → sandbox → UI)
```python
import asyncio, sys
from mcp_client import MCPClient, StdioMcpTransport, McpReaInterceptor
from mutacore_engine import MutacoreEngine
from rea_interceptor import REAInterceptorConfig, feed_engine
from runtime_adaptation import RuntimeAdaptationEngine
from sandbox import SandboxPolicy, SandboxRegistry
from volo_ui import VoloUIRenderer

adaptation = RuntimeAdaptationEngine()
mutacore = MutacoreEngine(harness_factory=adaptation.make_harness_factory())

client = MCPClient(StdioMcpTransport([sys.executable, "fake_rea_server.py"]))
sensor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=64))

harnesses = asyncio.run(feed_engine(sensor, mutacore, cycles=10))

# Binding real gerado, executando dentro do sandbox
binding = harnesses[0].artifact
ns = {}
exec(binding.source, ns)
instance = ns[binding.entrypoint]()

sandbox = SandboxRegistry(SandboxPolicy(operation_timeout=1.0)).wrap(harnesses[0])
result = asyncio.run(sandbox.execute("chaos_bus", lambda h: h.artifact.pulse(b"dados")))

ui = VoloUIRenderer()
print(ui.render(
    component_type=binding.component_type,
    protocol=mutacore.get_active_contract().protocol,
    entropy=5.0, entropy_band="chaotic",
    buffer_size=binding.buffer_size,
    ui_mode="Rich_Terminal_Glyphs",
))
```

### Python: `contracts.py` + `schemas/` — Fronteira de Dados
**Contratos formais JSON Schema (Draft 2020-12)** — a fonte da verdade para validação de entrada.

- `ReaStream` / `EnvironmentProfile` / `InterfaceContract` serializáveis e validados na fronteira
- `ContractValidationError` detalha schema, campo e violação — rejeita entrada não-confiável (streams REA externos, transporte de rede)
- Prepara Fase 2 (REAInterceptor/MCPClient) e persistência de estado

## 🚀 Início Rápido

### Pré-requisitos
- **Rust** 1.70+ (`cargo --version`)
- **Python** 3.10+ com `numpy`

### Validar Rust
```bash
cd src/rust
cargo test    # 49 testes (27 unit + 11 integração + 11 property-based)
```

### Validar Python
```bash
cd src/python
python -m pytest tests/       # 398 testes (2 de ETW real só no CI)
python hodge_automation.py    # "Sucesso" (exit 0)
python demo_hardware_sensor.py # leitura real de hardware
python benchmarks.py          # orçamento de latência p95 < 10ms
python chaos.py               # 0 violações de invariante
```

### Instalação (dev)
```bash
cd src/python
pip install -r requirements.txt
pip install -e .[dev]        # inclui hypothesis, pytest, mypy, ruff
```

### Usar o MutacoreEngine
```python
import asyncio
from mutacore_engine import MutacoreEngine

engine = MutacoreEngine()

# 1. Ler assinatura ambiental via REA
profile = engine.read_environment_via_rea({
    "detected_type": "gpu_legacy",
    "signals": [i % 32 for i in range(64)],  # entropia alta → ambiente caótico
    "syscalls": ["read", "mmap", "ioctl"],
})

# 2. Adaptar interface SEM reinicializar
contract = engine.adapt_interface(profile)
print(contract.protocol)  # Asynchronous_Stochastic_Relaxation

# 3. Loop homeostático com harnesses isolados
async def stream():
    yield {"detected_type": "dev", "signals": [1, 2, 3], "syscalls": []}
harnesses = asyncio.run(engine.run(stream()))
```

### Pipeline Completo (Sensor → Núcleo)
```python
import asyncio
from rea_interceptor import SimulatedReaInterceptor, feed_engine, CHAOS_PROFILE

# Sensor simulado capturando componentes caóticos
interceptor = SimulatedReaInterceptor(
    (CHAOS_PROFILE,), seed=42, config=REAInterceptorConfig(sample_size=64)
)
engine = MutacoreEngine()

# Pipeline: sensor → schema-validado → núcleo → contrato → harnesses
harnesses = asyncio.run(feed_engine(interceptor, engine, cycles=5))
print(engine.get_active_contract().protocol)  # Asynchronous_Stochastic_Relaxation
```

### Conectar a um servidor REA externo (MCP)
```bash
# Terminal 1: inicia o servidor de referência
cd src/python && python fake_rea_server.py --seed 42
```

```python
# Terminal 2: cliente MCP → núcleo homeostático
import asyncio, sys
from mcp_client import MCPClient, StdioMcpTransport, McpReaInterceptor
from mutacore_engine import MutacoreEngine
from rea_interceptor import REAInterceptorConfig, feed_engine

transport = StdioMcpTransport([sys.executable, "fake_rea_server.py"])
client = MCPClient(transport, timeout=10.0)
interceptor = McpReaInterceptor(client, config=REAInterceptorConfig(sample_size=64))
engine = MutacoreEngine()

harnesses = asyncio.run(feed_engine(interceptor, engine, cycles=10))
print(engine.get_active_contract().protocol)
```

## 📁 Estrutura do Projeto

```
SYMBIOTA/
├── src/
│   ├── rust/
│   │   ├── ast_validator.rs      # Validador Isomorfismo Alfa + Krajicek
│   │   ├── tests/                # Testes de integração (11)
│   │   └── Cargo.toml            # Configuração do crate origo-overlay
│   └── python/
│       ├── mutacore_engine.py    # Núcleo: loop homeostático (Camada 2)
│       ├── rea_interceptor.py    # Camada 1: Sensor Layer (REA)
│       ├── hardware_sensor.py    # Camada 1: Sensor de HARDWARE REAL (psapi/procfs/ETW)
│       ├── etw_consumer.py       # Camada 1: Consumo profundo de ETW (ProcessTrace)
│       ├── demo_hardware_sensor.py # Demo de leitura real
│       ├── mcp_client.py         # Cliente MCP (servidor REA externo)
│       ├── fake_rea_server.py    # Servidor REA de referência (executável)
│       ├── runtime_adaptation.py # Camada 3: bindings dinâmicos
│       ├── sandbox.py            # Sandbox lógico (isolamento)
│       ├── volo_ui.py            # Camada 4: renderizador de terminal
│       ├── contracts.py          # Serialização/validação JSON Schema
│       ├── hodge_automation.py   # Matrizes Hodge
│       ├── benchmarks.py         # Medição de latência (p95 < 10ms)
│       ├── chaos.py              # Campanhas de injeção de falhas
│       ├── schemas/              # JSON Schema Draft 2020-12 (3 contratos)
│       └── tests/                # 349 testes (unit + property-based + caos + benchmarks)
├── docs/
│   ├── SYMBIOTA.md               # Especificação técnica completa
│   ├── ai_continuity_handbook.md # Manual de alinhamento IA-IA
│   ├── CONTINUITY.md             # Estado, decisões, roadmap
│   ├── DEVELOPMENT.md            # Guia de desenvolvimento
│   └── SUMMARY_SIMPLE.md         # Resumo em linguagem simples
├── .github/
│   ├── workflows/                # CI: Rust (3 OS) + Python (3 OS)
│   ├── ISSUE_TEMPLATE/           # bug, feature, task
│   └── pull_request_template.md
├── tests/
├── .gitignore
├── Cargo.toml                    # Workspace
├── CHANGELOG.md
└── LICENSE
```

## 🔄 Protocolo de Continuidade IA-IA

Para sincronização entre instâncias de IA:

1. **Execute os testes**: `cargo test` (49) + `pytest tests/` (349) + `benchmarks.py` + `chaos.py`
2. **Execute o Script de Hodge**: Valide saída numérica com `sys.exit(0)`
3. **Isolamento de Sessão**: Carregue documentos em sessões/abas apartadas
4. **Leia `docs/CONTINUITY.md`**: Estado atual e próximos passos
5. **Consulte `docs/DEVELOPMENT.md`**: Decisões arquiteturais e TODO

## 📚 Documentação

| Documento | Propósito |
|-----------|-----------|
| `docs/SYMBIOTA.md` | Especificação técnica completa do MUTACORE |
| `docs/CONTINUITY.md` | Estado do desenvolvimento, decisões, próximos passos |
| `docs/DEVELOPMENT.md` | Guia técnico para contribuidores |
| `docs/SUMMARY_SIMPLE.md` | Resumo acessível para não-técnicos |
| `docs/ai_continuity_handbook.md` | Protocolo de handoff entre IAs |
## 🔒 Privacidade

Este é um repositório **privado** — pesquisa proprietária IA RESEARCH SYMBIOTA.

## 📄 Licença

Proprietário — Todos os direitos reservados.