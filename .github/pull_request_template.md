<!--
  Obrigado por contribuir para SYMBIOTA / MUTACORE!
  Preencha as seções abaixo. Remova seções não aplicáveis.
-->

## 📋 Resumo

<!-- Descreva brevemente o que este PR faz -->

## 🎯 Tipo de Mudança

- [ ] 🐛 Bug fix (correção que não quebra API)
- [ ] ✨ Nova feature (funcionalidade que não quebra API)
- [ ] 💥 Breaking change (correção/feature que quebra API existente)
- [ ] 📝 Documentação
- [ ] 🔧 Refatoração / Manutenção
- [ ] ⚡ Performance
- [ ] 🧪 Testes

## 🔗 Issues Relacionadas

Closes #<!-- issue number -->
Relates to #<!-- issue number -->

## 🧪 Como Testar

<!-- Passos para validar localmente -->

```bash
# Rust
cd src/rust
cargo test

# Python
cd src/python
python -m pytest tests/ -v
python hodge_automation.py
```

## ✅ Checklist de Qualidade

### Obrigatório (CI deve passar)
- [ ] `cargo fmt --all --check` passa
- [ ] `cargo clippy --all-targets --all-features -- -D warnings` passa
- [ ] `cargo test --all-features` passa
- [ ] `ruff format --check .` passa (Python)
- [ ] `ruff check .` passa (Python)
- [ ] `mypy --strict .` passa (Python)
- [ ] `pytest --cov=. --cov-fail-under=80` passa (Python)

### Recomendado
- [ ] Testes adicionados para nova funcionalidade
- [ ] Testes de regressão para bug fixes
- [ ] Documentação atualizada (`docs/`, docstrings)
- [ ] `CHANGELOG.md` atualizado (se aplicável)
- [ ] Commits atômicos com mensagens convencionais

## 📸 Screenshots / Logs (se aplicável)

<!-- Cole output de testes, screenshots de UI, etc. -->

## 📝 Notas para Revisores

<!-- Contexto adicional, decisões de design, trade-offs -->

---

**Para IAs revisoras**: Verifique invariantes em `docs/CONTINUITY.md` — Alpha-isomorfismo, limiar Krajicek, ortogonalidade Hodge, isolamento de falhas.