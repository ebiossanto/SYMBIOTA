# Documento de Continuidade — SYMBIOTA / MUTACORE

> **Última atualização**: 12 de Outubro de 2026  
> **Versão**: 1.1  
> **Estado**: Fase 1 parcialmente completa — MutacoreEngine operacional

---

## 📍 Estado Atual do Desenvolvimento

### ✅ Concluído e Validado

| Componente | Status | Validação |
|------------|--------|-----------|
| **ast_validator.rs** (Rust) | ✅ Completo | `cargo test` → 38 testes (27 unit + 11 integração), clippy `-D warnings` limpo, fmt limpo |
| **hodge_automation.py** (Python) | ✅ Completo | `pytest` → 22 testes; `python hodge_automation.py` → "Sucesso" (exit 0) |
| **mutacore_engine.py** (Python) | ✅ **NOVO — v1.1** | `pytest` → 37 testes; loop homeostático operacional; mypy limpo |
| **Documentação base** | ✅ Completa | SYMBIOTA.md, ai_continuity_handbook.md |
| **Estrutura de repositório** | ✅ Organizada | Separação src/rust, src/python, docs, tests |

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
- [ ] Criar workspace unificado (Rust + Python via PyO3/maturin) — pendente
- [ ] Serializar `EnvironmentProfile`/`InterfaceContract` (JSON Schema / Protocol Buffers)

### Fase 2: REA Integration (Curto prazo)
- [ ] Definir contrato de dados REA → Mutacore (JSON Schema formal)
- [ ] Implementar `REAInterceptor` base — captura syscalls, memory signatures, sinais
- [ ] Criar `MCPClient` para comunicação com servidor REA externo

### Fase 3: Life-Harness & Volo-UI (Médio prazo)
- [ ] `RuntimeAdaptationEngine` — geração dinâmica de bindings Python/Julia (substituir stub `spawn_harness`)
- [ ] `VoloUIRenderer` — terminal reativo com glyphs adaptativos
- [ ] Sandbox lógico por componente (isolamento de falhas *tail latency collapse*)

### Fase 4: Ecossistema & Governança (Contínuo)
- [x] Pipeline CI/CD GitHub Actions (Rust + Python + docs) ✅ v1.0
- [ ] Benchmarks de latência de adaptação (< 10ms target)
- [ ] Testes de caos: injeção de hardware/software aleatório
- [ ] Property-based testing (proptest / hypothesis) — dívida técnica #5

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
5. **Banda de entropia**: `entropy > 4.5` (estrito) → caótico; `entropy == 4.5` → estável (v1.1)
6. **Fonte da verdade REA**: entropia sempre computada de `signals`, nunca de `entropy_estimate`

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
3. RODE: cargo test (em src/rust) — 38 testes devem passar
4. RODE: python -m pytest tests/ (em src/python) — 59 testes devem passar
5. RODE: python hodge_automation.py (em src/python) — deve imprimir "Sucesso"
6. LEIA: docs/DEVELOPMENT.md — workflow de desenvolvimento
7. ESCOLHA: Próxima tarefa da Fase 1/2 (Roadmap acima)
8. DOCUMENTE: Atualize este CONTINUITY.md com suas decisões (versionar)
```

### Notas de Ambiente (build local Windows)
- **Linker MinGW não suporta paths não-ASCII** — o diretório do usuário contém `é`.
  Espelhe o repo em path ASCII (ex.: `C:\SYMBIOTA`) para `cargo test` local.
  CI (Linux runners) não é afetado.

---

**Assinatura de Continuidade**: *MUTACORE v1.1 — Núcleo Homeostático Operacional*