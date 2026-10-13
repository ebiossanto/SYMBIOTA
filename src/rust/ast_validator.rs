// ast_validator.rs
// Crate: origo-overlay - Validador de Isomorfismo Alfa e Limiares de Krajicek
use std::collections::HashMap;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AstNode {
    Variable(String),
    Constant(i64),
    Abstraction(String, Box<AstNode>),
    Application(Box<AstNode>, Box<AstNode>),
}

pub struct AlphaContext {
    bindings_left: HashMap<String, usize>,
    bindings_right: HashMap<String, usize>,
    depth: usize,
}

impl Default for AlphaContext {
    fn default() -> Self {
        Self::new()
    }
}

impl AlphaContext {
    pub fn new() -> Self {
        Self {
            bindings_left: HashMap::new(),
            bindings_right: HashMap::new(),
            depth: 0,
        }
    }

    /// Profundidade atual de aninhamento (0 = contexto equilibrado).
    pub fn depth(&self) -> usize {
        self.depth
    }

    /// `true` quando não há escopos abertos — invariante de rebobinamento.
    pub fn is_balanced(&self) -> bool {
        self.depth == 0 && self.bindings_left.is_empty() && self.bindings_right.is_empty()
    }

    pub fn check_alpha_isomorphism(&mut self, left: &AstNode, right: &AstNode) -> bool {
        match (left, right) {
            (AstNode::Constant(l), AstNode::Constant(r)) => l == r,
            (AstNode::Variable(l_name), AstNode::Variable(r_name)) => {
                let l_bound = self.bindings_left.get(l_name);
                let r_bound = self.bindings_right.get(r_name);
                match (l_bound, r_bound) {
                    (Some(l_id), Some(r_id)) => l_id == r_id,
                    (None, None) => l_name == r_name,
                    _ => false,
                }
            }
            (AstNode::Abstraction(l_var, l_body), AstNode::Abstraction(r_var, r_body)) => {
                self.depth += 1;
                let old_l = self.bindings_left.insert(l_var.clone(), self.depth);
                let old_r = self.bindings_right.insert(r_var.clone(), self.depth);
                let result = self.check_alpha_isomorphism(l_body, r_body);
                if let Some(v) = old_l {
                    self.bindings_left.insert(l_var.clone(), v);
                } else {
                    self.bindings_left.remove(l_var);
                }
                if let Some(v) = old_r {
                    self.bindings_right.insert(r_var.clone(), v);
                } else {
                    self.bindings_right.remove(r_var);
                }
                self.depth -= 1;
                result
            }
            (AstNode::Application(l_f, l_x), AstNode::Application(r_f, r_x)) => {
                self.check_alpha_isomorphism(l_f, r_f) && self.check_alpha_isomorphism(l_x, r_x)
            }
            _ => false,
        }
    }
}

pub struct OrigoAstValidator {
    pub rho_t: usize,
}

impl OrigoAstValidator {
    pub fn new(rho_t: usize) -> Self {
        Self { rho_t }
    }

    pub fn rho_t(&self) -> usize {
        self.rho_t
    }

    pub fn validate_proof_complexity(&self, ast: &AstNode) -> Result<usize, String> {
        let complexity = self.calculate_complexity(ast);
        if complexity > self.rho_t {
            return Err(format!("CRITICAL ERROR: Falha de Colagem Lógica. Complexidade ({}) excede o limiar Krajicek rho_T ({}).", complexity, self.rho_t));
        }
        Ok(complexity)
    }

    /// Calcula a complexidade estrutural de um nó AST.
    /// Complexidade é monotônica em profundidade de abstração (invariante chave).
    pub fn complexity_of(&self, ast: &AstNode) -> usize {
        self.calculate_complexity(ast)
    }

    fn calculate_complexity(&self, ast: &AstNode) -> usize {
        match ast {
            AstNode::Constant(_) => 1,
            AstNode::Variable(_) => 1,
            AstNode::Abstraction(_, body) => 2 + self.calculate_complexity(body),
            AstNode::Application(f, x) => {
                1 + self.calculate_complexity(f) + self.calculate_complexity(x)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // ============================================================
    // Fábricas de AST (leituras semânticas: identidade, K-combinador)
    // ============================================================

    /// Identidade: λx.x
    fn identity(var: &str) -> AstNode {
        AstNode::Abstraction(
            var.to_string(),
            Box::new(AstNode::Variable(var.to_string())),
        )
    }

    /// K-combinador: λx.λy.x
    fn k_combinator() -> AstNode {
        AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Abstraction(
                "y".to_string(),
                Box::new(AstNode::Variable("x".to_string())),
            )),
        )
    }

    /// Aplicação de identidades: (λx.x) (λy.y)
    fn identity_application() -> AstNode {
        AstNode::Application(Box::new(identity("x")), Box::new(identity("y")))
    }

    // ============================================================
    // Testes: Isomorfismo Alfa — casos idênticos
    // ============================================================

    #[test]
    fn alpha_identical_constants() {
        let mut ctx = AlphaContext::new();
        assert!(ctx.check_alpha_isomorphism(&AstNode::Constant(42), &AstNode::Constant(42)));
    }

    #[test]
    fn alpha_different_constants() {
        let mut ctx = AlphaContext::new();
        assert!(!ctx.check_alpha_isomorphism(&AstNode::Constant(42), &AstNode::Constant(43)));
    }

    #[test]
    fn alpha_identical_free_variables() {
        let mut ctx = AlphaContext::new();
        let v = AstNode::Variable("x".to_string());
        assert!(ctx.check_alpha_isomorphism(&v, &v));
    }

    #[test]
    fn alpha_different_free_variables() {
        let mut ctx = AlphaContext::new();
        assert!(!ctx.check_alpha_isomorphism(
            &AstNode::Variable("x".to_string()),
            &AstNode::Variable("y".to_string())
        ));
    }

    #[test]
    fn alpha_bound_variables_renamable() {
        let mut ctx = AlphaContext::new();
        // λx.x ≡ λy.y (α-equivalente)
        assert!(ctx.check_alpha_isomorphism(&identity("x"), &identity("y")));
    }

    #[test]
    fn alpha_bound_variable_reference_swap() {
        let mut ctx = AlphaContext::new();
        // λx.λy.x ≡ λa.λb.a (K-combinador α-equivalente)
        let right = AstNode::Abstraction(
            "a".to_string(),
            Box::new(AstNode::Abstraction(
                "b".to_string(),
                Box::new(AstNode::Variable("a".to_string())),
            )),
        );
        assert!(ctx.check_alpha_isomorphism(&k_combinator(), &right));
    }

    #[test]
    fn alpha_application_structure() {
        let mut ctx = AlphaContext::new();
        // (λx.x)(λy.y) ≡ (λa.a)(λb.b)
        let right = AstNode::Application(Box::new(identity("a")), Box::new(identity("b")));
        assert!(ctx.check_alpha_isomorphism(&identity_application(), &right));
    }

    #[test]
    fn alpha_structural_mismatch_detected() {
        let mut ctx = AlphaContext::new();
        // Identidade vs constante — estruturas diferentes
        assert!(!ctx.check_alpha_isomorphism(&identity("x"), &AstNode::Constant(0)));
    }

    #[test]
    fn alpha_currying_mismatch_detected() {
        let mut ctx = AlphaContext::new();
        // Identidade vs aplicação — diferentes formas sintáticas
        assert!(!ctx.check_alpha_isomorphism(&identity("x"), &identity_application()));
    }

    // ============================================================
    // Testes: Isomorfismo Alfa — falhas por sombreamento (shadowing)
    // ============================================================

    #[test]
    fn alpha_shadowing_binding_target_differs() {
        let mut ctx = AlphaContext::new();
        // λx.λx.x (corpo → binder INTERNO, de Bruijn λ_.λ_.0)
        // vs λx.λy.x (corpo → binder EXTERNO, de Bruijn λ_.λ_.1)
        // NÃO são α-equivalentes: o alvo do sombreamento difere
        let left = AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Abstraction(
                "x".to_string(),
                Box::new(AstNode::Variable("x".to_string())),
            )),
        );
        let right = AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Abstraction(
                "y".to_string(),
                Box::new(AstNode::Variable("x".to_string())),
            )),
        );
        assert!(!ctx.check_alpha_isomorphism(&left, &right));
    }

    #[test]
    fn alpha_shadowing_same_target_is_equivalent() {
        let mut ctx = AlphaContext::new();
        // λx.λx.x ≡ λa.λb.b — ambos corpo → binder interno (de Bruijn λ_.λ_.0)
        let left = AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Abstraction(
                "x".to_string(),
                Box::new(AstNode::Variable("x".to_string())),
            )),
        );
        let right = AstNode::Abstraction(
            "a".to_string(),
            Box::new(AstNode::Abstraction(
                "b".to_string(),
                Box::new(AstNode::Variable("b".to_string())),
            )),
        );
        assert!(ctx.check_alpha_isomorphism(&left, &right));
    }

    #[test]
    fn alpha_free_vs_bound_mismatch() {
        let mut ctx = AlphaContext::new();
        // λx.y (y livre) vs λx.x (y é x ligado)
        let left = AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Variable("y".to_string())),
        );
        let right = identity("x");
        assert!(!ctx.check_alpha_isomorphism(&left, &right));
    }

    #[test]
    fn alpha_free_variables_preserved() {
        let mut ctx = AlphaContext::new();
        // λx.y ≡ λz.y (mesma variável livre y)
        let left = AstNode::Abstraction(
            "x".to_string(),
            Box::new(AstNode::Variable("y".to_string())),
        );
        let right = AstNode::Abstraction(
            "z".to_string(),
            Box::new(AstNode::Variable("y".to_string())),
        );
        assert!(ctx.check_alpha_isomorphism(&left, &right));
    }

    // ============================================================
    // Testes: Integridade do AlphaContext (rebobinamento estrito)
    // ============================================================

    #[test]
    fn context_state_restored_after_check() {
        let mut ctx = AlphaContext::new();
        // Após checagem, escopos devem estar limpos e depth zerada
        let _ = ctx.check_alpha_isomorphism(&k_combinator(), &k_combinator());
        assert_eq!(ctx.depth, 0);
        assert!(ctx.bindings_left.is_empty());
        assert!(ctx.bindings_right.is_empty());
    }

    #[test]
    fn context_state_restored_on_failure() {
        let mut ctx = AlphaContext::new();
        // Falha também deve restaurar estado (rebobinamento parcial correto)
        let _ = ctx.check_alpha_isomorphism(&identity("x"), &AstNode::Constant(1));
        assert_eq!(ctx.depth, 0);
        assert!(ctx.bindings_left.is_empty());
        assert!(ctx.bindings_right.is_empty());
    }

    #[test]
    fn deep_nesting_restores_all_scopes() {
        let mut ctx = AlphaContext::new();
        // λa.λb.λc.a b c — profundidade 3
        let deep = AstNode::Abstraction(
            "a".to_string(),
            Box::new(AstNode::Abstraction(
                "b".to_string(),
                Box::new(AstNode::Abstraction(
                    "c".to_string(),
                    Box::new(AstNode::Application(
                        Box::new(AstNode::Application(
                            Box::new(AstNode::Variable("a".to_string())),
                            Box::new(AstNode::Variable("b".to_string())),
                        )),
                        Box::new(AstNode::Variable("c".to_string())),
                    )),
                )),
            )),
        );
        assert!(ctx.check_alpha_isomorphism(&deep, &deep));
        assert_eq!(ctx.depth, 0);
        assert!(ctx.bindings_left.is_empty());
        assert!(ctx.bindings_right.is_empty());
    }

    #[test]
    fn sequential_checks_independent() {
        let mut ctx = AlphaContext::new();
        // Segunda checagem não deve herdar escopos da primeira
        assert!(ctx.check_alpha_isomorphism(&identity("x"), &identity("y")));
        assert!(ctx.check_alpha_isomorphism(&identity("x"), &identity("y")));
        assert!(ctx.check_alpha_isomorphism(&k_combinator(), &k_combinator()));
    }

    // ============================================================
    // Testes: Cálculo de Complexidade
    // ============================================================

    #[test]
    fn complexity_constants_and_variables() {
        let v = OrigoAstValidator::new(100);
        assert_eq!(v.complexity_of(&AstNode::Constant(0)), 1);
        assert_eq!(v.complexity_of(&AstNode::Constant(999)), 1);
        assert_eq!(v.complexity_of(&AstNode::Variable("x".to_string())), 1);
    }

    #[test]
    fn complexity_abstraction() {
        let v = OrigoAstValidator::new(100);
        // λx.x = 2 + 1 = 3
        assert_eq!(v.complexity_of(&identity("x")), 3);
        // K = 2 + (2 + 1) = 5
        assert_eq!(v.complexity_of(&k_combinator()), 5);
    }

    #[test]
    fn complexity_application() {
        let v = OrigoAstValidator::new(100);
        // (λx.x)(λy.y) = 1 + 3 + 3 = 7
        assert_eq!(v.complexity_of(&identity_application()), 7);
    }

    #[test]
    fn complexity_monotonic_in_depth() {
        let v = OrigoAstValidator::new(1000);
        // Invariante: cada nível de abstração soma 2
        let c1 = v.complexity_of(&identity("x"));
        let c2 = v.complexity_of(&k_combinator());
        assert!(c2 == c1 + 2);
    }

    // ============================================================
    // Testes: Contenção Krajicek (Falha de Colagem Lógica)
    // ============================================================

    #[test]
    fn krajicek_within_threshold() {
        let v = OrigoAstValidator::new(100);
        assert!(v.validate_proof_complexity(&k_combinator()).is_ok());
    }

    #[test]
    fn krajicek_threshold_exceeded_rejected() {
        // complexidade(K) = 5, rho_T = 4 → 5 > 4 → rejeitado
        let v = OrigoAstValidator::new(4);
        let result = v.validate_proof_complexity(&k_combinator());
        assert!(result.is_err());
        let err = result.unwrap_err();
        assert!(err.contains("Krajicek"));
        assert!(err.contains("Complexidade (5)"));
    }

    #[test]
    fn krajicek_boundary_exact_passes() {
        let v = OrigoAstValidator::new(5);
        // Fronteira exata: complexidade == rho_T deve passar (não excede)
        assert!(v.validate_proof_complexity(&k_combinator()).is_ok());
    }

    #[test]
    fn krajicek_boundary_minus_one() {
        let v = OrigoAstValidator::new(4);
        // Um abaixo do limite deve falhar
        assert!(v.validate_proof_complexity(&k_combinator()).is_err());
    }

    #[test]
    fn krajicek_returns_complexity_on_success() {
        let v = OrigoAstValidator::new(100);
        assert_eq!(v.validate_proof_complexity(&k_combinator()).unwrap(), 5);
        assert_eq!(v.validate_proof_complexity(&identity("x")).unwrap(), 3);
    }

    #[test]
    fn krajicek_accessor() {
        let v = OrigoAstValidator::new(42);
        assert_eq!(v.rho_t(), 42);
    }
}
