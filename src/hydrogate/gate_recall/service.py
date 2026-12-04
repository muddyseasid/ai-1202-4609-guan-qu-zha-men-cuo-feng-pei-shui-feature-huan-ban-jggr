from typing import Sequence

from hydrogate.canal_intent.contracts import SluiceGateParsedQuery
from hydrogate.sluice_catalog.contracts import SluiceGateCatalogItem
from hydrogate.water_right_gate.contracts import SluiceGateVisibilitySnapshot
from hydrogate.gate_recall.contracts import SluiceGateRecallResult
from hydrogate.gate_recall.branch_matcher import hyd_execute_recall


class SluiceGateRecallService:
    def retrieve_hyd_candidates(
        self,
        hyd_parsed: SluiceGateParsedQuery,
        gate_units: Sequence[SluiceGateCatalogItem],
        hyd_vis: SluiceGateVisibilitySnapshot,
        hyd_tzone: str = "",
        hyd_bscale: float = 1.0,
        hyd_sscale: float = 1.0,
    ) -> SluiceGateRecallResult:
        hyd_vset = set(hyd_vis.hyd_visible_ids)
        hyd_vitems = [it for it in gate_units if it.sluice_id in hyd_vset]
        return hyd_execute_recall(
            hyd_vis_items=hyd_vitems,
            hyd_qterms=hyd_parsed.hyd_terms,
            hyd_tzone=hyd_tzone,
            hyd_all_masked=hyd_vis.hyd_all_masked,
            hyd_mreason=hyd_vis.hyd_mask_reason,
            hyd_bscale=hyd_bscale,
            hyd_sscale=hyd_sscale,
        )
