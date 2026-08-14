"""Focused dashboard for the exact Ethereum Aave V3 DAI supply strategy."""

from decimal import Decimal, InvalidOperation
from typing import Any

import streamlit as st

_TARGET_PROTOCOL = "Aave V3"
_TARGET_CHAIN = "Ethereum"
_TARGET_ASSET = "DAI"


def _decimal(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _percentage(value: Any) -> Decimal:
    return _decimal(value) * Decimal("100")


def _render_target() -> None:
    st.subheader("Fixed supply target")
    protocol, chain, asset = st.columns(3)
    protocol.metric("Protocol", _TARGET_PROTOCOL)
    chain.metric("Chain", _TARGET_CHAIN)
    asset.metric("Supply asset", _TARGET_ASSET)


def _render_allocation(strategy_config: dict[str, Any], session_state: dict[str, Any]) -> None:
    st.subheader("Allocation and exposure")
    portfolio_target = _percentage(strategy_config.get("portfolio_pct", "0"))
    exposure_cap = _percentage(strategy_config.get("max_exposure_pct", "0"))
    supplied_amount = _decimal(session_state.get("supplied_amount", "0"))

    target, cap, supplied = st.columns(3)
    target.metric("Portfolio allocation target", f"{portfolio_target:.2f}%")
    cap.metric("Maximum DAI exposure", f"{exposure_cap:.2f}%")
    supplied.metric("Recorded DAI supplied", f"{supplied_amount:,.18f}")


def _render_activity(session_state: dict[str, Any]) -> None:
    st.subheader("Supply state")
    supplied = bool(session_state.get("supplied", False))
    if supplied:
        st.success("Active — DAI is recorded as supplied to the fixed target.")
    else:
        st.info("Inactive — no DAI supply is recorded.")


def _render_monitoring(strategy_config: dict[str, Any], session_state: dict[str, Any]) -> None:
    st.subheader("Monitoring and stop status")
    supplied = bool(session_state.get("supplied", False))
    entry_price = session_state.get("entry_price_usd")
    stop_loss_pct = _percentage(strategy_config.get("stop_loss_pct", "0"))

    if not supplied:
        st.info("Monitoring starts after a DAI supply is active.")
        return
    if entry_price is None:
        st.warning("Active supply has no DAI price baseline; the stop cannot be evaluated.")
        return

    baseline = _decimal(entry_price)
    stop_price = baseline * (Decimal("1") - stop_loss_pct / Decimal("100"))
    st.success(
        f"Monitoring active — redeem all supplied DAI if its observed price is at or below ${stop_price:,.18f}."
    )


def _render_teardown_status(session_state: dict[str, Any]) -> None:
    st.subheader("Manual redeem and teardown")
    supplied = bool(session_state.get("supplied", False))
    amount = _decimal(session_state.get("supplied_amount", "0"))
    if supplied and amount > Decimal("0"):
        st.warning("Manual redeem is available and withdraws the full recorded DAI supply.")
    elif supplied:
        st.warning("Manual redeem remains available for the active DAI supply.")
    else:
        st.info("No active DAI supply is recorded for teardown.")


def render_custom_dashboard(
    deployment_id: str,
    strategy_config: dict[str, Any],
    api_client: Any,
    session_state: dict[str, Any],
) -> None:
    """Render the state of the single fixed Ethereum Aave V3 DAI supply."""
    del deployment_id, api_client
    st.title("Aave V3 DAI Supply")
    _render_target()
    _render_allocation(strategy_config, session_state)
    _render_activity(session_state)
    _render_monitoring(strategy_config, session_state)
    _render_teardown_status(session_state)
