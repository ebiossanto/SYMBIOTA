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
[Sensor Layer]     [Núcleo Abstrato]        [Life-Harness]
SimulatedReaInterceptor → ReaStream (schema) → MutacoreEngine → InterfaceContract → ActiveHarness
McpReaInterceptor ───────┘
    └→ servidor REA externo (MCP: JSON-RPC/JSONL, stdio ou TCP)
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
cargo test
```

### Validar Python
```bash
cd src/python
python -m pytest tests/    # 59 testes
python hodge_automation.py
# Saída esperada: "Sucesso" com exit code 0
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
│       ├── mutacore_engine.py    # MUTACORE Core (loop homeostático)
│       ├── contracts.py          # Serialização/validação JSON Schema
│       ├── rea_interceptor.py    # Camada 1: Sensor Layer (REA)
│       ├── mcp_client.py         # Cliente MCP (servidor REA externo)
│       ├── fake_rea_server.py    # Servidor REA de referência (executável)
│       ├── hodge_automation.py   # Testes de matrizes Hodge
│       ├── conftest.py           # Config pytest (seed fixa)
│       ├── requirements.txt      # numpy, jsonschema
│       ├── pyproject.toml        # ruff, mypy, pytest, coverage
│       ├── schemas/              # JSON Schema Draft 2020-12 (3 contratos)
│       └── tests/                # 152 testes (hodge + mutacore + contratos + REA + MCP)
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

1. **Execute os testes**: `cargo test` (38) + `pytest tests/` (152) — todos devem passar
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