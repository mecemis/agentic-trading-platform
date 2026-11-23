"""Gateway ↔ llm-research request-model mirror contract (i18n P2 guard).

The gateway's thin proxies dump their body model and forward it — any
downstream request field missing from the proxy model is SILENTLY dropped,
never forwarded (the documented gotcha in the proxy files). This bit the
``language`` field's design review, so the contract is now pinned: every
downstream analyze/synthesize/fuse/propose field must exist on its proxy
mirror, and ``language`` must default to ``en`` on both sides.
"""

from __future__ import annotations

import pytest
from api_gateway.routes import bot_plans as gw_bot_plans
from api_gateway.routes import earnings_analysis as gw_earnings
from api_gateway.routes import equity_sector_analysis as gw_equity_sectors
from api_gateway.routes import market_analysis as gw_market
from api_gateway.routes import narrative_analysis as gw_narrative
from api_gateway.routes import news as gw_news
from llm_research_svc.bot_plan import api as svc_bot_plans
from llm_research_svc.earnings_analysis import api as svc_earnings
from llm_research_svc.equity_sector_analysis import api as svc_equity_sectors
from llm_research_svc.market_analysis import api as svc_market
from llm_research_svc.narrative_analysis import api as svc_narrative
from llm_research_svc.news import api as svc_news
from pydantic import BaseModel

pytestmark = pytest.mark.unit

#: (downstream request model, gateway proxy mirror) — every proxied POST body.
MIRRORS: list[tuple[type[BaseModel], type[BaseModel]]] = [
    (svc_market.AnalyzeRequest, gw_market.AnalyzeProxyRequest),
    (svc_market.FuseRequest, gw_market.FuseProxyRequest),
    (svc_news.AnalyzeRequest, gw_news.AnalyzeProxyRequest),
    (svc_news.SynthesizeRequest, gw_news.SynthesizeProxyRequest),
    (svc_narrative.AnalyzeRequest, gw_narrative.AnalyzeProxyRequest),
    (svc_bot_plans.ProposeRequest, gw_bot_plans.ProposeProxyRequest),
    (svc_bot_plans.AutoProposeRequest, gw_bot_plans.AutoProposeProxyRequest),
    # The equity lane's two analyses. The sector pair predates this contract
    # test and was never listed — an omission this file exists to prevent.
    (svc_equity_sectors.AnalyzeRequest, gw_equity_sectors.AnalyzeProxyRequest),
    (svc_earnings.AnalyzeRequest, gw_earnings.AnalyzeProxyRequest),
]


@pytest.mark.parametrize(("downstream", "proxy"), MIRRORS, ids=lambda m: f"{m.__module__}.{m.__name__}")
def test_proxy_mirrors_every_downstream_field(downstream: type[BaseModel], proxy: type[BaseModel]) -> None:
    missing = set(downstream.model_fields) - set(proxy.model_fields)
    assert not missing, f"{proxy.__name__} does not mirror {sorted(missing)} — the gateway would silently drop them"


@pytest.mark.parametrize(("downstream", "proxy"), MIRRORS, ids=lambda m: f"{m.__module__}.{m.__name__}")
def test_language_defaults_to_english_on_both_sides(downstream: type[BaseModel], proxy: type[BaseModel]) -> None:
    for model in (downstream, proxy):
        assert model.model_fields["language"].default == "en"


def test_proxy_accepts_turkish_language() -> None:
    body = gw_market.AnalyzeProxyRequest.model_validate({"language": "tr"}).model_dump()
    assert body["language"] == "tr"
