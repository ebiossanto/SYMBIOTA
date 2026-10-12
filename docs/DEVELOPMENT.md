# Guia de Desenvolvimento — SYMBIOTA / MUTACORE

> Para contribuidores humanos e IAs — workflow, padrões, ferramentas

---

## 🛠️ Ambiente de Desenvolvimento

### Pré-requisitos Obrigatórios
```bash
# Rust
rustup update stable
cargo --version  # >= 1.70

# Python
python3 --version  # >= 3.10
pip install -r src/python/requirements.txt

# Opcional: ferramentas de qualidade
cargo install cargo-nextest cargo-audit cargo-outdated
pip install pytest pytest-cov hypothesis
```

### Estrutura de Branches
```
main           # Protegida — apenas merges via PR aprovado
develop        # Integração contínua — base para features
feature/*      # Uma feature por branch
fix/*          # Correções de bug
docs/*         # Atualizações documentação
```

---

## 🔄 Workflow de Desenvolvimento

### 1. Iniciar Nova Task
```bash
git checkout develop
git pull origin develop
git checkout -b feature/nome-da-feature
# ou fix/nome-do-bug
```

### 2. Desenvolver com Testes Locais
```bash
# Rust
cd src/rust
cargo test --lib           # Testes unitários
cargo test --test "*"      # Testes de integração
cargo nextest run          # Mais rápido, melhor output

# Python
cd src/python
python -m pytest tests/ -v
python hodge_automation.py # Sanity check rápido
```

### 3. Qualidade de Código (Obrigatório antes de PR)
```bash
# Rust
cargo fmt --all --check
cargo clippy --all-targets --all-features -- -D warnings
cargo audit
cargo deny check

# Python
ruff check src/python/
ruff format src/python/
mypy src/python/ --strict
pytest --cov=src/python --cov-fail-under=80
```

### 4. Commit & Push
```bash
# Commits atômicos, mensagens convencionais
git add -A
git commit -m "feat(core): adiciona MutacoreEngine com loop homeostático

- Implementa read_environment_via_rea()
- Implementa adapt_interface() com seleção por entropia
- Adiciona testes para transição de protocolo

Closes #12"
git push origin feature/nome-da-feature
```

### 5. Pull Request
- Base: `develop`
- Template: `.github/pull_request_template.md`
- Checks obrigatórios: CI passing, 1 aprovação, docs atualizadas

---

## 🧪 Padrões de Testes

### Rust: `origo-overlay`
```rust
// Testes unitários inline (ast_validator.rs)
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn alpha_isomorphism_identical() { ... }
    
    #[test]
    fn alpha_isomorphism_shadowing_failure() { ... }
    
    #[test]
    fn krajicek_threshold_exceeded() { ... }
    
    // Property-based (adicionar proptest)
    #[test]
    fn complexity_monotonic_in_abstraction_depth() { ... }
}
```

### Python: `hodge_automation`
```python
# tests/test_hodge.py
import pytest
import numpy as np
from hodge_automation import HodgeBlockTester

class TestHodgeBlockTester:
    def test_valid_matrix_passes(self):
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(mat)
    
    def test_invalid_matrix_fails(self):
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        mat[0, 4] = 1.0  # Quebra ortogonalidade
        assert not tester.verify_orthogonal_decomposition(mat)
    
    @pytest.mark.parametrize("dim", [2, 4, 8, 16])
    def test_various_dimensions(self, dim):
        tester = HodgeBlockTester(dimension=dim)
        mat = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(mat)
    
    # Property-based (adicionar hypothesis)
    @given(st.integers(min_value=1, max_value=32))
    def test_dimension_property(self, dim): ...
```

---

## 📝 Padrões de Código

### Rust
- **Edition 2021**, `rustfmt` default, `clippy` pedantic
- `Result<T, E>` para erros recuperáveis, `panic!` apenas para bugs invariantes
- `#[must_use]` em `Result` e tipos de validação
- Documentação pública: `///` com exemplos `doctest`

### Python
- **Type hints obrigatórios** — `mypy --strict` passa
- `numpy.typing.NDArray` para arrays, `Protocol` para interfaces
- `dataclasses` / `pydantic` para dados estruturados
- Docstrings `Google style` ou `NumPy style`

---

## 🔧 Configuração de IDE (Recomendado)

### VS Code / Cursor
```json
// .vscode/settings.json
{
  "rust-analyzer.checkOnSave.command": "clippy",
  "rust-analyzer.cargo.allFeatures": true,
  "python.linting.mypyEnabled": true,
  "python.linting.ruffEnabled": true,
  "editor.formatOnSave": true,
  "editor.codeActionsOnSave": {
    "source.organizeImports": "explicit"
  }
}
```

### Extensões Essenciais
- `rust-analyzer` + `Even Better TOML`
- `Python` + `Pylance` + `Ruff`
- `GitLens`, `Error Lens`

---

## 📦 Publicação & Versionamento

### SemVer Estrito
- `MAJOR`: Quebra de API pública / invariantes (Krajicek, Alpha-iso)
- `MINOR`: Nova funcionalidade compatível (novo protocolo, UI mode)
- `PATCH`: Bugfix, docs, refatoração interna

### Changelog
- `CHANGELOG.md` mantido manualmente (Keep a Changelog format)
- Entradas no PR description → copiadas no merge

---

## 🚨 Troubleshooting Comum

| Problema | Causa Provável | Solução |
|----------|----------------|---------|
| `cargo test` falha em `shadowing` | Variável não restaurada no `AlphaContext` | Verificar `bindings_left.remove/insert` no `Abstraction` case |
| `hodge_automation.py` exit 1 | Matriz não ortogonal | Verificar `atol=1e-7`, aumentar se ruído numérico maior |
| `mypy` erros em numpy | Stubs desatualizados | `pip install --upgrade numpy types-numpy` |
| CI timeout | Testes lentos / deadlock | `cargo nextest`, `pytest -x --timeout=30` |

---

## 🔐 Segurança & Compliance

- **Nenhum segredo no código** — usar `git-secrets`, `.env` (gitignored)
- `cargo audit` / `pip-audit` em todo PR
- Dependências: `cargo deny` / `pip check` para licenças incompatíveis
- Código proprietário — **não publicar crates/pypi públicos**

---

## 📚 Referências Técnicas

- **Isomorfismo Alfa**: Barendregt, *The Lambda Calculus* (1984)
- **Limiares Krajicek**: Krajicek, *Bounded Arithmetic, Propositional Logic, and Complexity Theory* (1995)
- **Decomposição Hodge**: Griffiths & Harris, *Principles of Algebraic Geometry* (1978)
- **Homeostase Computacional**: Ashby, *Design for a Brain* (1952) + conceitos modernos de *autonomic computing*

---

## 🤖 Para IAs Contribuidoras

1. **Leia `docs/CONTINUITY.md` primeiro** — contexto completo
2. **Execute testes antes de modificar** — baseline conhecido
3. **Mantenha invariantes** (ver seção em CONTINUITY.md)
4. **Atualize `CONTINUITY.md`** ao final — decisões, riscos, próximos passos
5. **Commits atômicos** — uma mudança lógica por commit
6. **Docstrings/comentários em português** — consistência do projeto

---

**Versão do Guia**: 1.0 | **Atualizado**: 12/10/2026