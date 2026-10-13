// Testes de integração para origo-overlay
// tests/alpha_isomorphism_tests.rs
//
// Estes testes usam APENAS a API pública do crate e validam
// o comportamento end-to-end do validador.

use origo_overlay::{AlphaContext, AstNode, OrigoAstValidator};

// ============================================================
// Helpers de construção de AST
// ============================================================

fn identity(var: &str) -> AstNode {
    AstNode::Abstraction(
        var.to_string(),
        Box::new(AstNode::Variable(var.to_string())),
    )
}

fn k_combinator() -> AstNode {
    AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction(
            "y".to_string(),
            Box::new(AstNode::Variable("x".to_string())),
        )),
    )
}

fn identity_application() -> AstNode {
    AstNode::Application(Box::new(identity("x")), Box::new(identity("y")))
}

fn y_combinator() -> AstNode {
    // λf.(λx.f (x x)) (λx.f (x x))
    let inner = |f: &str| {
        AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Application(
                Box::new(AstNode::Variable(f.to_string())),
                Box::new(AstNode::Application(
                    Box::new(AstNode::Variable("x".to_string())),
                    Box::new(AstNode::Variable("x".to_string())),
                )),
            )),
        )
    };
    AstNode::Abstraction(
        "f".to_string(),
        Box::new(AstNode::Application(
            Box::new(inner("f")),
            Box::new(inner("f")),
        )),
    )
}

// ============================================================
// Testes de integração: workflow completo (validação + iso)
// ============================================================

#[test]
fn integration_validate_then_check_identity() {
    // Workflow: validar complexidade E verificar α-iso
    let validator = OrigoAstValidator::new(100);
    let mut ctx = AlphaContext::new();

    let complexity = validator.validate_proof_complexity(&identity("x")).unwrap();
    assert_eq!(complexity, 3);

    assert!(ctx.check_alpha_isomorphism(&identity("x"), &identity("y")));
}

#[test]
fn integration_combinator_iso_and_complexity() {
    let validator = OrigoAstValidator::new(100);
    let mut ctx = AlphaContext::new();

    // K-combinador é α-isomórfico a si mesmo
    assert!(ctx.check_alpha_isomorphism(&k_combinator(), &k_combinator()));

    // Y-combinador tem complexidade maior mas dentro do threshold
    let c = validator
        .validate_proof_complexity(&y_combinator())
        .unwrap();
    assert!(c > 5);
}

#[test]
fn integration_reject_on_complexity_before_iso() {
    // Se complexidade excede Krajicek, rejeitar sem checar iso
    let strict = OrigoAstValidator::new(4);
    assert!(strict.validate_proof_complexity(&k_combinator()).is_err());
}

#[test]
fn integration_public_accessors() {
    let v = OrigoAstValidator::new(77);
    assert_eq!(v.rho_t(), 77);
}

#[test]
fn integration_complexity_of_all_node_types() {
    let v = OrigoAstValidator::new(usize::MAX);
    assert_eq!(v.complexity_of(&AstNode::Constant(1)), 1);
    assert_eq!(v.complexity_of(&AstNode::Variable("v".to_string())), 1);
    assert_eq!(v.complexity_of(&identity("x")), 3);
    assert_eq!(v.complexity_of(&identity_application()), 7);
}

#[test]
fn integration_alpha_iso_application_chain() {
    let mut ctx = AlphaContext::new();
    // ((λx.x) (λy.y)) (λz.z) ≡ renomeado
    let app = AstNode::Application(Box::new(identity_application()), Box::new(identity("z")));
    let renamed = AstNode::Application(
        Box::new(AstNode::Application(
            Box::new(identity("a")),
            Box::new(identity("b")),
        )),
        Box::new(identity("c")),
    );
    assert!(ctx.check_alpha_isomorphism(&app, &renamed));
}

#[test]
fn integration_higher_order_abstraction() {
    let mut ctx = AlphaContext::new();
    // λf.λx.f x ≡ (higher-order currying)
    let left = AstNode::Abstraction(
        "f".to_string(),
        Box::new(AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Application(
                Box::new(AstNode::Variable("f".to_string())),
                Box::new(AstNode::Variable("x".to_string())),
            )),
        )),
    );
    let right = AstNode::Abstraction(
        "g".to_string(),
        Box::new(AstNode::Abstraction(
            "y".to_string(),
            Box::new(AstNode::Application(
                Box::new(AstNode::Variable("g".to_string())),
                Box::new(AstNode::Variable("y".to_string())),
            )),
        )),
    );
    assert!(ctx.check_alpha_isomorphism(&left, &right));
}

#[test]
fn integration_shadowing_regression() {
    // Regressão: vazamento de escopo entre binders homônimos
    let mut ctx = AlphaContext::new();

    // λx.λx.x vs λx.λx.x — idênticos, devem passar
    let shadowed = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Variable("x".to_string())),
        )),
    );
    assert!(ctx.check_alpha_isomorphism(&shadowed, &shadowed.clone()));

    // λx.λy.x vs λx.λy.y — binder interno referencia variável diferente
    let k1 = k_combinator();
    let k2 = AstNode::Abstraction(
        "x".to_string(),
        Box::new(AstNode::Abstraction(
            "y".to_string(),
            Box::new(AstNode::Variable("y".to_string())),
        )),
    );
    assert!(!ctx.check_alpha_isomorphism(&k1, &k2));
}

#[test]
fn integration_y_combinator_self_iso() {
    let mut ctx = AlphaContext::new();
    let y1 = y_combinator();
    assert!(ctx.check_alpha_isomorphism(&y1, &y1));
}

#[test]
fn integration_mixed_ops_no_state_corruption() {
    // Sequência de operações mistas não deve corromper estado interno
    let validator = OrigoAstValidator::new(50);
    let mut ctx = AlphaContext::new();

    assert!(validator.validate_proof_complexity(&identity("x")).is_ok());
    assert!(ctx.check_alpha_isomorphism(&k_combinator(), &k_combinator()));
    assert!(validator.validate_proof_complexity(&k_combinator()).is_ok());

    // Após falha de validação, ctx continua funcional
    let strict = OrigoAstValidator::new(10); // complexidade(Y) = 15 > 10
    assert!(strict.validate_proof_complexity(&y_combinator()).is_err());
    assert!(ctx.check_alpha_isomorphism(&identity("a"), &identity("b")));
}

#[test]
fn integration_alpha_iso_symmetry() {
    // Invariante: α-iso(A,B) ⟺ α-iso(B,A)
    let mut ctx1 = AlphaContext::new();
    let mut ctx2 = AlphaContext::new();

    let a = k_combinator();
    let b = AstNode::Abstraction(
        "p".to_string(),
        Box::new(AstNode::Abstraction(
            "q".to_string(),
            Box::new(AstNode::Variable("p".to_string())),
        )),
    );

    let ab = ctx1.check_alpha_isomorphism(&a, &b);
    let ba = ctx2.check_alpha_isomorphism(&b, &a);
    assert_eq!(ab, ba, "Alpha-isomorfismo deve ser simétrico");
}
