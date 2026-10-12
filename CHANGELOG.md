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

### Corrigido
- Vazamento de contexto em `AlphaContext` (shadowing em Abstrações Lambda)
- Validação de ortogonalidade Hodge com tolerância numérica (`atol=1e-7`)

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