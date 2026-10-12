# Manual de Alinhamento e Integração do Ecossistema MutaCore
### Correções aplicadas com base nas falhas de CI de 12 de Outubro de 2026.
1. No validador Rust, foi corrigido o vazamento de contexto limpando estritamente as amarrações do mapa ao fechar o escopo de uma Abstração Lambda.
2. No script Python, corrigiu-se falhas de ponto flutuante usando aproximação matemática via tolerância controlada em vez de operadores de igualdade booleana direta.
