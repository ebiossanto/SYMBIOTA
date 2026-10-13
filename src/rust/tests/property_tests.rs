// tests/property_tests.rs
// Property-based testing (proptest) para o validador de Isomorfismo Alfa.
//
// Verifica propriedades que devem valer para QUALQUER AST gerado:
//   P1. Simetria:      a ≡ b  ⟺  b ≡ a
//   P2. Reflexividade: a ≡ a
//   P3. Idempotência:  isomorfismo com renomeação preserva resultado
//   P4. Complexidade:  monótona ao aninhar abstrações
//   P5. Integridade:   AlphaContext volta ao estado inicial após qualquer check
//   P6. Determinismo:  complexity é função pura da AST

use origo_overlay::{AlphaContext, AstNode, OrigoAstValidator};
use proptest::prelude::*;

// ------------------------------------------------------------
// Estratégias (ASTs aleatórias)
// ------------------------------------------------------------

fn arb_variable() -> impl Strategy<Value = AstNode> {
    "[a-z]{1,3}".prop_map(AstNode::Variable)
}

fn arb_constant() -> impl Strategy<Value = AstNode> {
    any::<i64>().prop_map(AstNode::Constant)
}

fn arb_leaf() -> impl Strategy<Value = AstNode> {
    prop_oneof![arb_variable(), arb_constant()]
}

/// AST com profundidade limitada (evita estouro de pilha em recursão).
fn arb_ast() -> impl Strategy<Value = AstNode> {
    arb_leaf().prop_recursive(4, 64, 3, |inner| {
        prop_oneof![
            ("[a-z]{1,3}", inner.clone(),)
                .prop_map(|(name, body)| AstNode::Abstraction(name, Box::new(body))),
            (inner.clone(), inner.clone())
                .prop_map(|(f, x)| AstNode::Application(Box::new(f), Box::new(x))),
        ]
    })
}

/// AST com nomes todos distintos (usa um reservoir fixo de identificadores).
fn arb_ast_fresh() -> impl Strategy<Value = AstNode> {
    let name = "[a-j]{1}".prop_map(|s| s.to_string());
    arb_leaf().prop_recursive(4, 64, 3, move |inner| {
        prop_oneof![
            (name.clone(), inner.clone())
                .prop_map(|(n, body)| { AstNode::Abstraction(n, Box::new(body)) }),
            (inner.clone(), inner.clone())
                .prop_map(|(f, x)| AstNode::Application(Box::new(f), Box::new(x))),
        ]
    })
}

/// Nome FRESCO (prefixo "_"), ausente de qualquer AST gerado por
/// `arb_ast_fresh`. Frescor é essencial: renomear uma variável LIVRE para
/// um nome já ligado provoca captura e a propriedade deixa de valer.
fn fresh_name() -> impl Strategy<Value = String> {
    "_[a-j]{1}".prop_map(|s| s.to_string())
}

/// Substitui todo nome de variável por um novo (renomeação uniforme).
fn rename(node: &AstNode, from: &str, to: &str) -> AstNode {
    match node {
        AstNode::Constant(c) => AstNode::Constant(*c),
        AstNode::Variable(name) => {
            if name == from {
                AstNode::Variable(to.to_string())
            } else {
                AstNode::Variable(name.clone())
            }
        }
        AstNode::Abstraction(param, body) => {
            let new_param = if param == from { to } else { param.as_str() };
            AstNode::Abstraction(new_param.to_string(), Box::new(rename(body, from, to)))
        }
        AstNode::Application(f, x) => {
            AstNode::Application(Box::new(rename(f, from, to)), Box::new(rename(x, from, to)))
        }
    }
}

/// Coleta os nomes livres (variáveis não ligadas) de uma AST.
fn free_variables(node: &AstNode, bound: &mut Vec<String>, out: &mut Vec<String>) {
    match node {
        AstNode::Constant(_) => {}
        AstNode::Variable(name) => {
            if !bound.contains(name) {
                out.push(name.clone());
            }
        }
        AstNode::Abstraction(param, body) => {
            bound.push(param.clone());
            free_variables(body, bound, out);
            bound.pop();
        }
        AstNode::Application(f, x) => {
            free_variables(f, bound, out);
            free_variables(x, bound, out);
        }
    }
}

fn collect_variables(node: &AstNode, out: &mut Vec<String>) {
    match node {
        AstNode::Constant(_) => {}
        AstNode::Variable(name) => out.push(name.clone()),
        AstNode::Abstraction(_, body) => collect_variables(body, out),
        AstNode::Application(f, x) => {
            collect_variables(f, out);
            collect_variables(x, out);
        }
    }
}

// ------------------------------------------------------------
// P1 — Simetria
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_alpha_isomorphism_is_symmetric(ast1 in arb_ast(), ast2 in arb_ast()) {
        let mut ctx_a = AlphaContext::new();
        let mut ctx_b = AlphaContext::new();
        let ab = ctx_a.check_alpha_isomorphism(&ast1, &ast2);
        let ba = ctx_b.check_alpha_isomorphism(&ast2, &ast1);
        prop_assert_eq!(ab, ba, "isomorfismo alfa deve ser simétrico");
    }
}

// ------------------------------------------------------------
// P2 — Reflexividade
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_alpha_isomorphism_is_reflexive(ast in arb_ast()) {
        let mut ctx = AlphaContext::new();
        prop_assert!(ctx.check_alpha_isomorphism(&ast, &ast));
    }
}

// ------------------------------------------------------------
// P3 — Renomeação uniforme preserva o resultado
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_uniform_rename_preserves_isomorphism(
        ast1 in arb_ast_fresh(),
        ast2 in arb_ast_fresh(),
        from in "[a-j]{1}",
        to in fresh_name(),
    ) {
        let renamed1 = rename(&ast1, &from, &to);
        let renamed2 = rename(&ast2, &from, &to);

        let mut ctx_before = AlphaContext::new();
        let mut ctx_after = AlphaContext::new();
        let before = ctx_before.check_alpha_isomorphism(&ast1, &ast2);
        let after = ctx_after.check_alpha_isomorphism(&renamed1, &renamed2);

        prop_assert_eq!(before, after, "renomear uniformemente não altera o resultado");
    }
}

// ------------------------------------------------------------
// P4 — Complexidade monótona ao aninhar abstrações
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_complexity_monotonic_in_abstraction_depth(body in arb_ast()) {
        let validator = OrigoAstValidator::new(usize::MAX);
        let inner = validator.complexity_of(&body);
        let wrapped = AstNode::Abstraction("x".to_string(), Box::new(body.clone()));
        let outer = validator.complexity_of(&wrapped);

        prop_assert_eq!(outer, inner + 2, "abstração adiciona exatamente 2");
    }
}

// ------------------------------------------------------------
// P5 — Integridade do contexto após qualquer verificação
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_context_state_restored(ast1 in arb_ast(), ast2 in arb_ast()) {
        let mut ctx = AlphaContext::new();
        let _ = ctx.check_alpha_isomorphism(&ast1, &ast2);
        prop_assert_eq!(ctx.depth(), 0, "profundidade deve voltar a zero");
        prop_assert!(ctx.is_balanced(), "contexto deve estar equilibrado após o check");
    }
}

// ------------------------------------------------------------
// P6 — Determinismo da complexidade
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_complexity_is_deterministic(ast in arb_ast()) {
        let validator = OrigoAstValidator::new(usize::MAX);
        let first = validator.complexity_of(&ast);
        let second = validator.complexity_of(&ast);
        prop_assert_eq!(first, second);
    }
}

// ------------------------------------------------------------
// P7 — Variáveis livres devem coincidir em termos isomórficos
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_free_variables_must_correspond(ast in arb_ast(), from in "[a-j]{1}", to in fresh_name()) {
        let mut bound = Vec::new();
        let mut free_before = Vec::new();
        free_variables(&ast, &mut bound, &mut free_before);

        let renamed = rename(&ast, &from, &to);
        let mut bound2 = Vec::new();
        let mut free_after = Vec::new();
        free_variables(&renamed, &mut bound2, &mut free_after);

        // Conjunto de livres é renomeado pelo mesmo mapa
        let expected: Vec<String> = free_before
            .iter()
            .map(|v| if v == &from { to.to_string() } else { v.clone() })
            .collect();
        prop_assert_eq!(&free_after, &expected);
    }
}

// ------------------------------------------------------------
// P8 — Limiar Krajicek é monotônico no threshold
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_krajicek_threshold_monotonic(ast in arb_ast(), delta in 0usize..64) {
        let complexity = OrigoAstValidator::new(usize::MAX).complexity_of(&ast);
        let rho_t = complexity.saturating_sub(delta);
        let result = OrigoAstValidator::new(rho_t).validate_proof_complexity(&ast);

        if rho_t >= complexity {
            prop_assert!(result.is_ok(), "rho_T >= complexidade deve passar");
        } else {
            prop_assert!(result.is_err(), "rho_T < complexidade deve falhar");
        }
    }
}

// ------------------------------------------------------------
// P9 — Isomorfismo implica mesma complexidade
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_isomorphic_asts_share_complexity(ast1 in arb_ast(), ast2 in arb_ast()) {
        let mut ctx = AlphaContext::new();
        let validator = OrigoAstValidator::new(usize::MAX);
        if ctx.check_alpha_isomorphism(&ast1, &ast2) {
            prop_assert_eq!(
                validator.complexity_of(&ast1),
                validator.complexity_of(&ast2),
                "ASTs isomórficas devem ter mesma complexidade"
            );
        }
    }
}

// ------------------------------------------------------------
// P10 — Nomes distintos implicam funções distintas
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_distinct_free_variables_are_not_isomorphic(
        ast in arb_ast_fresh(),
        other in arb_ast_fresh(),
    ) {
        let mut vars1 = Vec::new();
        let mut bound = Vec::new();
        let mut free1 = Vec::new();
        collect_variables(&ast, &mut vars1);
        free_variables(&ast, &mut bound, &mut free1);

        let mut bound2 = Vec::new();
        let mut free2 = Vec::new();
        free_variables(&other, &mut bound2, &mut free2);

        // Se os conjuntos de livres diferem por um nome exclusivo, não é isomórfico
        let exclusive1 = free1.iter().any(|v| !free2.contains(v));
        let exclusive2 = free2.iter().any(|v| !free1.contains(v));

        if exclusive1 || exclusive2 {
            let mut ctx = AlphaContext::new();
            prop_assert!(
                !ctx.check_alpha_isomorphism(&ast, &other),
                "variáveis livres exclusivas deveriam quebrar o isomorfismo"
            );
        }
    }
}

// ------------------------------------------------------------
// P11 — Estruturas sintaticamente diferentes não são isomórficas
// ------------------------------------------------------------
proptest! {
    #[test]
    fn prop_constants_and_abstractions_differ(
        name in "[a-j]{1}",
        value in any::<i64>(),
        body in arb_ast(),
    ) {
        let abstraction = AstNode::Abstraction(name.clone(), Box::new(body));
        let mut ctx = AlphaContext::new();
        prop_assert!(!ctx.check_alpha_isomorphism(&abstraction, &AstNode::Constant(value)));
    }
}
