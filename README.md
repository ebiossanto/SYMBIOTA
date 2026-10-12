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
- **Testes**: Cobertura para isomorfismos idênticos, falhas por sombreamento incorreto, contenção baseada em limites de Krajicek

### Python: `hodge_automation.py`
Automação numérica para **Matrizes de Hodge** — decomposição harmônica do hipercubo de estados.

- **Problema resolvido**: Falhas de ortogonalidade por resíduos de ponto flutuante
- **Solução**: Validação por proximidade assintótica via `np.allclose(..., atol=1e-7)` em vez de igualdade booleana exata
- **Estabilidade**: Testes de decomposição resistentes a imperfeições de truncamento numérico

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
python hodge_automation.py
# Saída esperada: "Sucesso" com exit code 0
```

## 📁 Estrutura do Projeto

```
SYMBIOTA/
├── src/
│   ├── rust/
│   │   ├── ast_validator.rs      # Validador Isomorfismo Alfa + Krajicek
│   │   └── Cargo.toml            # Configuração do crate origo-overlay
│   └── python/
│       ├── hodge_automation.py   # Testes de matrizes Hodge
│       └── requirements.txt      # numpy
├── docs/
│   ├── SYMBIOTA.md               # Especificação técnica completa
│   ├── ai_continuity_handbook.md # Manual de alinhamento IA-IA
│   ├── DEVELOPMENT.md            # Guia de desenvolvimento
│   ├── CONTINUITY.md             # Documento de continuidade
│   └── SUMMARY_SIMPLE.md         # Resumo em linguagem simples
├── tests/
│   ├── rust/                     # Testes adicionais Rust
│   └── python/                   # Testes adicionais Python
├── .gitignore
└── LICENSE
```

## 🔄 Protocolo de Continuidade IA-IA

Para sincronização entre instâncias de IA:

1. **Execute o Script de Hodge**: Valide saída numérica com `sys.exit(0)`
2. **Isolamento de Sessão**: Carregue documentos em sessões/abas apartadas
3. **Leia `docs/CONTINUITY.md`**: Estado atual e próximos passos
4. **Consulte `docs/DEVELOPMENT.md`**: Decisões arquiteturais e TODO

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