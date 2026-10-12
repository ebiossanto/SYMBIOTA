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

impl AlphaContext {
    pub fn new() -> Self {
        Self {
            bindings_left: HashMap::new(),
            bindings_right: HashMap::new(),
            depth: 0,
        }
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
                if let Some(v) = old_l { self.bindings_left.insert(l_var.clone(), v); } else { self.bindings_left.remove(l_var); }
                if let Some(v) = old_r { self.bindings_right.insert(r_var.clone(), v); } else { self.bindings_right.remove(r_var); }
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

    pub fn validate_proof_complexity(&self, ast: &AstNode) -> Result<usize, String> {
        let complexity = self.calculate_complexity(ast);
        if complexity > self.rho_t {
            return Err(format!("CRITICAL ERROR: Falha de Colagem Lógica. Complexidade ({}) excede o limiar Krajicek rho_T ({}).", complexity, self.rho_t));
        }
        Ok(complexity)
    }

    fn calculate_complexity(&self, ast: &AstNode) -> usize {
        match ast {
            AstNode::Constant(_) => 1,
            AstNode::Variable(_) => 1,
            AstNode::Abstraction(_, body) => 2 + self.calculate_complexity(body),
            AstNode::Application(f, x) => 1 + self.calculate_complexity(f) + self.calculate_complexity(x),
        }
    }
}
