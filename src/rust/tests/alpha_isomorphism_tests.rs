// Testes adicionais para origo-overlay
// src/rust/tests/alpha_isomorphism_tests.rs

use origo_overlay::{AlphaContext, AstNode, OrigoAstValidator};

#[test]
fn test_alpha_isomorphism_identical_constants() {
    let mut ctx = AlphaContext::new();
    let left = AstNode::Constant(42);
    let right = AstNode::Constant(42);
    assert!(ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_different_constants() {
    let mut ctx = AlphaContext::new();
    let left = AstNode::Constant(42);
    let right = AstNode::Constant(43);
    assert!(!ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_identical_variables() {
    let mut ctx = AlphaContext::new();
    let left = AstNode::Variable("x".to_string());
    let right = AstNode::Variable("x".to_string());
    assert!(ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_different_free_variables() {
    let mut ctx = AlphaContext::new();
    let left = AstNode::Variable("x".to_string());
    let right = AstNode::Variable("y".to_string());
    assert!(!ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_abstraction_same_structure() {
    let mut ctx = AlphaContext::new();
    // λx.x ≡ λy.y
    let left = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Variable("x".to_string()))
    );
    let right = AstNode::Abstraction(
        "y".to_string(),
        Box::new(AstNode::Variable("y".to_string()))
    );
    assert!(ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_abstraction_shadowing_failure() {
    let mut ctx = AlphaContext::new();
    // λx.λx.x vs λx.λy.y — sombreamento interno diferente
    let left = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Variable("x".to_string()))
        ))
    );
    let right = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction(
            "y".to_string(),
            Box::new(AstNode::Variable("y".to_string()))
        ))
    );
    // Estes NÃO são alfa-isomórficos devido ao shadowing
    assert!(!ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_alpha_isomorphism_application() {
    let mut ctx = AlphaContext::new();
    // (λx.x) (λy.y) ≡ (λa.a) (λb.b)
    let left = AstNode::Application(
        Box::new(AstNode::Abstraction("x".to_string(), Box::new(AstNode::Variable("x".to_string())))),
        Box::new(AstNode::Abstraction("y".to_string(), Box::new(AstNode::Variable("y".to_string()))))
    );
    let right = AstNode::Application(
        Box::new(AstNode::Abstraction("a".to_string(), Box::new(AstNode::Variable("a".to_string())))),
        Box::new(AstNode::Abstraction("b".to_string(), Box::new(AstNode::Variable("b".to_string()))))
    );
    assert!(ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn test_krajicek_threshold_within_limit() {
    let validator = OrigoAstValidator::new(100);
    // λx.x — complexidade = 2 + 1 = 3
    let ast = AstNode::Abstraction("x".to_string(), Box::new(AstNode::Variable("x".to_string())));
    let result = validator.validate_proof_complexity(&ast);
    assert!(result.is_ok());
    assert_eq!(result.unwrap(), 3);
}

#[test]
fn test_krajicek_threshold_exceeded() {
    let validator = OrigoAstValidator::new(5);
    // Complexidade alta: λf.λx.f (f (f x))
    let ast = AstNode::Abstraction(
        "f".to_string(),
        Box::new(AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Application(
                Box::new(AstNode::Variable("f".to_string())),
                Box::new(AstNode::Application(
                    Box::new(AstNode::Variable("f".to_string())),
                    Box::new(AstNode::Variable("x".to_string()))
                ))
            ))
        ))
    );
    let result = validator.validate_proof_complexity(&ast);
    assert!(result.is_err());
    assert!(result.unwrap_err().contains("Krajicek"));
}

#[test]
fn test_complexity_calculation_constants() {
    let validator = OrigoAstValidator::new(100);
    assert_eq!(validator.calculate_complexity(&AstNode::Constant(0)), 1);
    assert_eq!(validator.calculate_complexity(&AstNode::Constant(42)), 1);
}

#[test]
fn test_complexity_calculation_variables() {
    let validator = OrigoAstValidator::new(100);
    assert_eq!(validator.calculate_complexity(&AstNode::Variable("x".to_string())), 1);
}

#[test]
fn test_complexity_calculation_abstraction() {
    let validator = OrigoAstValidator::new(100);
    // λx.x = 2 + 1 = 3
    let ast = AstNode::Abstraction("x".to_string(), Box::new(AstNode::Variable("x".to_string())));
    assert_eq!(validator.calculate_complexity(&ast), 3);
    
    // λx.λy.x = 2 + (2 + 1) = 5
    let ast = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction("y".to_string(), Box::new(AstNode::Variable("x".to_string()))))
    );
    assert_eq!(validator.calculate_complexity(&ast), 5);
}

#[test]
fn test_complexity_calculation_application() {
    let validator = OrigoAstValidator::new(100);
    // (λx.x) (λy.y) = 1 + 3 + 3 = 7
    let ast = AstNode::Application(
        Box::new(AstNode::Abstraction("x".to_string(), Box::new(AstNode::Variable("x".to_string())))),
        Box::new(AstNode::Abstraction("y".to_string(), Box::new(AstNode::Variable("y".to_string()))))
    );
    assert_eq!(validator.calculate_complexity(&ast), 7);
}

#[test]
fn test_nested_abstraction_depth_restoration() {
    let mut ctx = AlphaContext::new();
    // Testa que depth é restaurado corretamente após múltiplos níveis
    // λa.λb.λc.a b c
    let ast = AstNode::Abstraction(
        "a".to_string(),
        Box::new(AstNode::Abstraction(
            "b".to_string(),
            Box::new(AstNode::Abstraction(
                "c".to_string(),
                Box::new(AstNode::Application(
                    Box::new(AstNode::Application(
                        Box::new(AstNode::Variable("a".to_string())),
                        Box::new(AstNode::Variable("b".to_string()))
                    )),
                    Box::new(AstNode::Variable("c".to_string()))
                ))
            ))
        ))
    );
    // Auto-isomorfismo deve funcionar
    assert!(ctx.check_alpha_isomorphism(&ast, &ast));
    // Depth deve voltar a 0
    assert_eq!(ctx.depth, 0);
    // Bindings devem estar limpos
    assert!(ctx.bindings_left.is_empty());
    assert!(ctx.bindings_right.is_empty());
}

#[test]
fn test_mixed_bound_and_free_variables() {
    let mut ctx = AlphaContext::new();
    // λx.y (y é livre) vs λz.y
    let left = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Variable("y".to_string()))
    );
    let right = AstNode::Abstraction(
        "z".to_string(),
        Box::new(AstNode::Variable("y".to_string()))
    );
    assert!(ctx.check_alpha_isomorphism(&left, &right));
    
    // y livre deve ser igual em ambos
    let left2 = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Variable("y".to_string()))
    );
    let right2 = AstNode::Abstraction(
        "z".to_string(),
        Box::new(AstNode::Variable("w".to_string())) // y != w
    );
    assert!(!ctx.check_alpha_isomorphism(&left2, &right2));
}