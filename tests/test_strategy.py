import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from almanak.framework.market.models import TokenBalance
from almanak.framework.market.testing import seeded
from almanak.framework.teardown import TeardownMode
from strategy import AaveV3DaiSupplyStrategy

DAI = "0x6b175474e89094c44da98b954eedeac495271d0f"
POOL = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def config() -> dict:
    return json.loads((Path(__file__).parent.parent / "config.json").read_text())


def make_strategy(config: dict, **overrides: str) -> AaveV3DaiSupplyStrategy:
    effective_config = {**config, **overrides}
    return AaveV3DaiSupplyStrategy(
        config=effective_config,
        chain="ethereum",
        wallet_address="0x" + "1" * 40,
    )


def market(*, balance: str = "1000", price: str = "1"):
    return seeded(
        chain="ethereum",
        wallet_address="0x" + "1" * 40,
        prices={DAI: Decimal(price)},
        balances={DAI: TokenBalance(symbol=DAI, balance=Decimal(balance), balance_usd=Decimal(balance) * Decimal(price))},
        timestamp=T0,
    )


def intent_type(intent) -> str:
    return getattr(intent.intent_type, "value", str(intent.intent_type))


def assert_exact_pool_intent(intent, expected_type: str) -> None:
    assert intent_type(intent) == expected_type
    assert intent.protocol == "aave_v3"
    assert intent.token.lower() == DAI
    assert intent.chain == "ethereum"
    assert intent.expected_pool.lower() == POOL


def test_entry_caps_to_approved_ten_percent(config: dict) -> None:
    strategy = make_strategy(config)
    intent = strategy.decide(market(balance="1000"))

    assert_exact_pool_intent(intent, "SUPPLY")
    assert intent.amount == Decimal("100")
    assert intent.use_as_collateral is False


def test_max_exposure_caps_larger_portfolio_target(config: dict) -> None:
    strategy = make_strategy(config, portfolio_pct="0.25", max_exposure_pct="0.10")
    intent = strategy.decide(market(balance="1000"))

    assert_exact_pool_intent(intent, "SUPPLY")
    assert intent.amount == Decimal("100")


@pytest.mark.parametrize("balance", ["0", "-1"])
def test_non_positive_balance_holds(config: dict, balance: str) -> None:
    strategy = make_strategy(config)
    intent = strategy.decide(market(balance=balance))

    assert intent_type(intent) == "HOLD"


def test_missing_balance_holds(config: dict) -> None:
    strategy = make_strategy(config)
    empty_market = seeded(chain="ethereum", wallet_address="0x" + "1" * 40, timestamp=T0)

    intent = strategy.decide(empty_market)

    assert intent_type(intent) == "HOLD"


def test_successful_supply_prevents_repeat_entry(config: dict) -> None:
    strategy = make_strategy(config)
    entry = strategy.decide(market())
    strategy.on_intent_executed(entry, True, None)

    later = strategy.decide(market())

    assert intent_type(later) == "HOLD"


def test_stop_loss_boundary_withdraws_exact_live_position(config: dict) -> None:
    strategy = make_strategy(config)
    strategy._supplied = True
    strategy._supplied_amount = Decimal("100")
    strategy._entry_price_usd = Decimal("1")

    intent = strategy.decide(market(price="0.90"))

    assert_exact_pool_intent(intent, "WITHDRAW")
    assert intent.withdraw_all is True


def test_stop_loss_above_boundary_and_missing_price_hold(config: dict) -> None:
    strategy = make_strategy(config)
    strategy._supplied = True
    strategy._supplied_amount = Decimal("100")
    strategy._entry_price_usd = Decimal("1")

    assert intent_type(strategy.decide(market(price="0.9001"))) == "HOLD"
    no_price = seeded(
        chain="ethereum",
        wallet_address="0x" + "1" * 40,
        balances={DAI: TokenBalance(symbol=DAI, balance=Decimal("1000"), balance_usd=Decimal("1000"))},
        timestamp=T0,
    )
    assert intent_type(strategy.decide(no_price)) == "HOLD"


def test_state_round_trip_reports_and_redeems_supply(config: dict) -> None:
    original = make_strategy(config)
    original._supplied = True
    original._supplied_amount = Decimal("100")
    original._entry_price_usd = Decimal("1")

    restored = make_strategy(config)
    restored.load_persistent_state(original.get_persistent_state())

    summary = restored.get_open_positions()
    assert len(summary.positions) == 1
    assert summary.positions[0].position_type.value == "SUPPLY"
    intents = restored.generate_teardown_intents(TeardownMode.SOFT)
    assert len(intents) == 1
    assert_exact_pool_intent(intents[0], "WITHDRAW")
    assert intents[0].withdraw_all is True


def test_forced_supply_and_withdraw_paths_are_non_hold(config: dict) -> None:
    supply_strategy = make_strategy(config, force_action="supply")
    supply = supply_strategy.decide(market())
    assert_exact_pool_intent(supply, "SUPPLY")

    withdraw_strategy = make_strategy(config, force_action="withdraw")
    withdraw = withdraw_strategy.decide(market())
    assert_exact_pool_intent(withdraw, "WITHDRAW")


def test_rejects_any_unapproved_target(config: dict) -> None:
    with pytest.raises(ValueError, match="approved Ethereum DAI"):
        make_strategy(config, supply_token_address="0x0000000000000000000000000000000000000001")
    with pytest.raises(ValueError, match="approved Ethereum Aave V3 Pool"):
        make_strategy(config, expected_pool="0x0000000000000000000000000000000000000001")
