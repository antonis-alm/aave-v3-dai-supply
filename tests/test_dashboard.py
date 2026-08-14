import sys
from decimal import Decimal
from types import ModuleType
from unittest.mock import MagicMock, patch


_streamlit = ModuleType("streamlit")
for _name in ("title", "subheader", "columns", "success", "warning", "info"):
    setattr(_streamlit, _name, MagicMock())
sys.modules.setdefault("streamlit", _streamlit)

from dashboard import ui


class _Column:
    def __init__(self) -> None:
        self.metric = MagicMock()


def _columns(count: int):
    return [_Column() for _ in range(count)]


def test_dashboard_renders_fixed_target_and_active_lifecycle() -> None:
    strategy_config = {
        "portfolio_pct": "0.10",
        "max_exposure_pct": "0.10",
        "stop_loss_pct": "0.10",
    }
    session_state = {
        "supplied": True,
        "supplied_amount": "100",
        "entry_price_usd": "1",
    }

    with (
        patch.object(ui.st, "title") as title,
        patch.object(ui.st, "subheader") as subheader,
        patch.object(ui.st, "columns", side_effect=_columns),
        patch.object(ui.st, "success") as success,
        patch.object(ui.st, "warning") as warning,
    ):
        ui.render_custom_dashboard("deployment", strategy_config, MagicMock(), session_state)

    title.assert_called_once_with("Aave V3 DAI Supply")
    assert [call.args[0] for call in subheader.call_args_list] == [
        "Fixed supply target",
        "Allocation and exposure",
        "Supply state",
        "Monitoring and stop status",
        "Manual redeem and teardown",
    ]
    assert any("Active" in call.args[0] for call in success.call_args_list)
    assert any("Manual redeem" in call.args[0] for call in warning.call_args_list)


def test_dashboard_reports_inactive_and_unavailable_teardown() -> None:
    with (
        patch.object(ui.st, "title"),
        patch.object(ui.st, "subheader"),
        patch.object(ui.st, "columns", side_effect=_columns),
        patch.object(ui.st, "info") as info,
    ):
        ui.render_custom_dashboard("deployment", {}, MagicMock(), {})

    messages = [call.args[0] for call in info.call_args_list]
    assert "Inactive — no DAI supply is recorded." in messages
    assert "Monitoring starts after a DAI supply is active." in messages
    assert "No active DAI supply is recorded for teardown." in messages


def test_decimal_helpers_preserve_financial_precision() -> None:
    assert ui._decimal("1.000000000000000001") == Decimal("1.000000000000000001")
    assert ui._percentage("0.10") == Decimal("10.00")
    assert ui._decimal("not-a-number") == Decimal("0")
