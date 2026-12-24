pub enum FactKind {
    Rsi,
    Atr,
}

pub struct CanonicalMarketSnapshot;
pub struct SignalDefinition;
pub struct ManagementDirective;

pub struct PlanEvaluation {
    pub signal: Option<SignalDefinition>,
    pub directives: Vec<ManagementDirective>,
}

pub struct RsiEvaluator;

impl PlanEvaluator for RsiEvaluator {
    fn kind(&self) -> PlanKind {
        PlanKind::Rsi
    }

    fn evaluate(
        &self,
        snapshot: &CanonicalMarketSnapshot,
    ) -> Result<PlanEvaluation, PlanError> {
        let _ = (snapshot, FactKind::Rsi, FactKind::Atr);
        unreachable!()
    }
}
