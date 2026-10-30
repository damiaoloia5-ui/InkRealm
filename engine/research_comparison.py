"""One fixed scene with and without selected research, retaining both outcomes."""
from typing import Annotated, Literal
from pydantic import Field
from engine.detection_evidence import Contract, Hash
from engine.memory_contract import Id
from engine.library import LibraryError
from engine.preference_comparison import PreferenceComparison


class ResearchComparisonReview(Contract):
    request_id: Id
    pair_hash: Hash
    choice: Literal['A','B','tie','neither']
    reviewer: Annotated[str,Field(min_length=1,max_length=200)]
    reason: Annotated[str,Field(min_length=1,max_length=4000)]
    research_misapplied: bool
    factual_regression: bool
    author_edit_seconds: dict[Literal['A','B'],Annotated[int,Field(ge=0,le=864000)]]
    confirmed: bool


class ResearchComparison(PreferenceComparison):
    event_prefix='research_compare'
    review_model=ResearchComparisonReview

    def arm_request(self,scene,arm):
        if scene.research is None:raise LibraryError('请先为当前场景选择固定案例和使用理由。')
        return {**scene.model_dump(),'research':scene.research.model_dump() if arm=='enabled' else None}

    def report(self,project,comparison):
        report=super().report(project,comparison)
        report.pop('preference_revision')
        report.pop('automatic_preference_change')
        return {**report,'research':report['arms']['enabled']['scene']['research'],
                'automatic_knowledge_change':False}
