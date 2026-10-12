# Documento de Continuidade — SYMBIOTA / MUTACORE

> **Última atualização**: 12 de Outubro de 2026  
> **Versão**: 1.0  
> **Estado**: Fundação validada — pronto para expansão

---

## 📍 Estado Atual do Desenvolvimento

### ✅ Concluído e Validado

| Componente | Status | Validação |
|------------|--------|-----------|
| **ast_validator.rs** (Rust) | ✅ Completo | `cargo test` passa — isomorfismo alfa + limiares Krajicek |
| **hodge_automation.py** (Python) | ✅ Completo | `python hodge_automation.py` → "Sucesso" (exit 0) |
| **Documentação base** | ✅ Completa | SYMBIOTA.md, ai_continuity_handbook.md |
| **Estrutura de repositório** | ✅ Organizada | Separação src/rust, src/python, docs, tests |

### 🔧 Correções Aplicadas (CI Fixes - 12/10/2026)

#### Rust: Vazamento de Contexto em AlphaContext
- **Problema**: Variáveis sombreadas (*shadowing*) vazavam entre escopos de Abstração Lambda
- **Solução**: Rebobinamento estrito — `depth++` na entrada, restauração de `bindings_left/right` na saída
- **Testes adicionados**: Isomorfismo idêntico, falha por sombreamento, contenção Krajicek

#### Python: Precisão de Ponto Flutuante em Matrizes Hodge
- **Problema**: `== 0` falhava por resíduos decimais em partições fora da diagonal
- **Solução**: `np.allclose(b12, 0, atol=1e-7)` — tolerância controlada sem relaxar invariância geométrica

---

## 🎯 Próximos Passos Prioritários (Roadmap)

### Fase 1: Fundação MUTACORE Core (Imediato)
- [ ] Implementar `MutacoreEngine` completo (Python) — classe base do loop homeostático
- [ ] Implementar `read_environment_via_rea()` — consumir stream REA real
- [ ] Implementar `adapt_interface()` — seleção dinâmica de protocolo por entropia
- [ ] Criar `Cargo.toml` workspace unificado (Rust + Python via PyO3/maturin)

### Fase 2: REA Integration (Curto prazo)
- [ ] Definir contrato de dados REA → Mutacore (JSON Schema / Protocol Buffers)
- [ ] Implementar `REAInterceptor` base — captura syscalls, memory signatures, sinais
- [ ] Criar `MCPClient` para comunicação com servidor REA externo

### Fase 3: Life-Harness & Volo-UI (Médio prazo)
- [ ] `RuntimeAdaptationEngine` — geração dinâmica de bindings Python/Julia
- [ ] `VoloUIRenderer` — terminal reativo com glyphs adaptativos
- [ ] Sandbox lógico por componente (isolamento de falhas *tail latency collapse*)

### Fase 4: Ecossistema & Governança (Contínuo)
- [ ] Pipeline CI/CD GitHub Actions (Rust + Python + docs)
- [ ] Documentação automática via `cargo doc` / `pdoc`
- [ ] Benchmarks de latência de adaptação (< 10ms target)
- [ ] Testes de caos: injeção de hardware/software aleatório

---

## 🧠 Decisões Arquiteturais Registradas

| Decisão | Racional | Alternativas Rejeitadas |
|---------|----------|------------------------|
| **Rust para Core/Validação** | Segurança de memória, zero-cost abstractions, trait system para isomorfismo | C++ (complexidade), Go (sem HKT), Zig (imaturidade ecossistema) |
| **Python para Numérico/Hodge** | Ecossistema científico (numpy/scipy), prototipagem rápida, integração ML | Julia (curva adoção), Rust ndarray (menos maduro) |
| **np.allclose(atol=1e-7)** | Tolerância física realista, mantém rigor matemático | `atol=1e-10` (frágil), SVD rank check (overkill) |
| **AlphaContext com rebobinamento** | Correção formal de shadowing, O(1) push/pop | De Bruijn indices (complexidade), fresh name gen (alocação) |
| **Krajicek threshold (rho_T)** | Limite teórico de complexidade de prova, previne colagem lógica | Cyclomatic complexity (semântica fraca), LOC (irrelevante) |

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
3. RODE: cargo test (em src/rust) — deve passar
4. RODE: python hodge_automation.py (em src/python) — deve imprimir "Sucesso"
5. LEIA: docs/DEVELOPMENT.md — workflow de desenvolvimento
6. ESCOLHA: Próxima tarefa da Fase 1 (Roadmap acima)
7. DOCUMENTE: Atualize este CONTINUITY.md com suas decisões
```

---

**Assinatura de Continuidade**: *MUTACORE v1.0 — Fundação Isomórfica Estável*