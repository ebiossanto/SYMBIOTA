# MUTACORE — Manual Simples

## O que é

MUTACORE é um sistema multi-fase para adaptação consciente de hardware. Pense nele como um sistema que monitora o que seu computador faz, testa a robustez e adapta o comportamento baseado em dados reais de hardware.

## As 4 Fases (Estágios)

### Fase 1: JSON Schema Contracts
- Define regras rigorosas de formato de dados
- Previne "drift de schema" (mudanças incompatíveis entre partes do sistema)
- Todo dado que passa pelo sistema deve obedecer a esses contratos

### Fase 2: REAInterceptor Base
- Componente base que intercepta e processa eventos
- Exemplos: chamadas de API, métricas do sistema
- Comportamento determinístico (mesmo resultado em mesma entrada)

### Fase 3: MCPClient + Engine Integration
- Conecta o sistema via JSON-RPC 2.0 (protocolo de mensagens)
- Transportes: loopback (mesma máquina), arquivos, rede
- Integração com bindings gerados automaticamente

### Fase 4: Benchmarks + Chaos + Property-Based Testing + Hardware Sensors
- **Benchmarks:** Mede performance (latência p95 < 10ms garantido)
- **Caos (Chaos Testing):** Injeta 386 faults intencionais para ver se o sistema quebra — todos são contidos
- **Property-based testing:** Usa matemática para testar propriedades do sistema automaticamente — já pegou bugs reais durante desenvolvimento (erro de offset de GUID, layout de EVENT_HEADER, espaços em caminhos de imagem)
- **Sensores de hardware (T0):** Monitora métricas reais de processador (psapi/procfs em Windows, eBPF em Linux)

## Como Usar (Instalação)

```bash
# Instalar o pacote
pip install -e "C:\CAMINHO\PARA\SYMBIOTA\src\python"

# Ou rodar testes diretamente
python -m pytest tests/  # Roda 439 testes

# Rodar benchmarks
python -m pytest benchmarks.py  # Confirma p95 < 10ms

# Rodar chaos testing
python -m pytest chaos.py  # 0 violações de invariante
```

## Importância (Pertinência)

MUTACORE é pertinente porque resolve problemas reais de desenvolvimento de software:

1. **Detecta bugs reais** — testing property-based já descobriu erros de layout de memória, offsets de GUID, espaços em caminhos que poderiam causar falhas em produção

2. **GaranteOrçamento de performance** — benchmarks comprovam p95 < 10ms, essencial para sistemas de tempo real

3. **Contém falhas** — testing de chaos injeta 386 faults e nenhum propagate ao núcleo (isolamento de falhas)

4. **Funciona em ambos Windows + Linux** — sensores T0 com psapi/procfs em Windows, eBPF em Linux; política de auditoria auditável honestamente

5. **Contratos JSON Schema** — impede que mudanças em uma parte do sistema quebrem outra parte sem aviso

## Arquivos de Desenvolvimento

O repositório contém:

- **439 testes Python** cobrindo todos os módulos
- **49 testes Rust** (validação de isomorphism α)
- **Mypy clean** em 32 arquivos (--strict)
- **Módulos implementados:**
  - audit_api_names.py: Nomes de API NT via política de auditoria Windows
  - ebpf_consumer.py: Contagem eBPF de syscalls Linux
  - hardware_sensor.py: Métricas T0 (idle vs loaded)
  - etw_consumer.py: Consumo profundo ETW ProcessTrace
  - contracts.py: Serialização/validação de contratos JSON Schema
  - rea_interceptor.py: ABC interceptor com backends simulado e syscall tracing
  - mcp_client.py: Cliente JSON-RPC 2.0 em 4 transportes
  - runtime_adaptation.py: Motor de adaptação gera bindings Python/Julia
  - volo_ui.py: Renderizador com degradação de UI (sem cor → sem ANSI, etc.)
  - sandbox.py: Sandbox regulado com circuit breaker
  - benchmarks.py: 8 operações p95 < 10ms (pipeline ~1.3ms)
  - chaos.py: 4 campanhas, 0 violações de invariante
  - contracts.py, schemas/: 3 esquemas Draft 2020-12

## Status Atual

- ✅ 439 testes Python passing
- ✅ 49 testes Rust passing
- ✅ Mypy --strict clean
- ✅ Benchmarks: 8/8 operações dentro do orçamento 10ms
- ✅ Caos: 0 violações em 386 faults injetados
- ✅ CI: Windows-latest (ETW) + ubuntu-latest (eBPF com sudo)

## Contato

Projeto MUTACORE — Engenharia de adaptação hardware-aware com Rust+Python integração, contratos JSON Schema, monitoramento real de hardware, testing de consumo ETW, benchmarks, chaos testing e validação property-based across 4 phases.