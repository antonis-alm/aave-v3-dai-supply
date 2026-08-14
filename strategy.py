"""Exact Ethereum Aave V3 DAI supply strategy."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Any

from almanak.framework.data import MarketSnapshotError, PriceUnavailableError
from almanak.framework.intents import AnyIntent, Intent
from almanak.framework.market import MarketSnapshot
from almanak.framework.strategies import IntentStrategy, almanak_strategy

logger = logging.getLogger(__name__)

_DATA_ERRORS = (PriceUnavailableError, MarketSnapshotError, ValueError, KeyError)


@almanak_strategy(
    name="aave_v3_dai_supply",
    description="One-time DAI supply to the asserted Ethereum Aave V3 Pool with manual teardown.",
    version="1.0.0",
    author="Almanak SDK",
    tags=["lending", "aave_v3", "dai", "supply"],
    supported_chains=["ethereum"],
    supported_protocols=["aave_v3"],
    intent_types=["SUPPLY", "WITHDRAW", "HOLD"],
    default_chain="ethereum",
    quote_asset="USD",
)
class AaveV3DaiSupplyStrategy(IntentStrategy):
    """Supply DAI once and redeem it only for a risk stop or manual teardown."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        def get_config(key: str, default: Any) -> Any:
            if isinstance(self.config, dict):
                return self.config.get(key, default)
            return getattr(self.config, key, default)

        self.lending_protocol = str(get_config("lending_protocol", "aave_v3"))
        self.supply_token = str(get_config("supply_token", "DAI"))
        self.supply_token_address = str(get_config("supply_token_address", ""))
        self.expected_pool = str(get_config("expected_pool", ""))
        self.portfolio_pct = Decimal(str(get_config("portfolio_pct", "0.10")))
        self.max_exposure_pct = Decimal(str(get_config("max_exposure_pct", "0.10")))
        self.stop_loss_pct = Decimal(str(get_config("stop_loss_pct", "0.10")))
        self.force_action = str(get_config("force_action", "") or "").lower()

        if self.chain != "ethereum":
            raise ValueError("This strategy is approved only for ethereum")
        if self.lending_protocol != "aave_v3":
            raise ValueError("This strategy is approved only for aave_v3")
        if self.supply_token_address.lower() != "0x6b175474e89094c44da98b954eedeac495271d0f":
            raise ValueError("supply_token_address must be the approved Ethereum DAI address")
        if self.expected_pool.lower() != "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2":
            raise ValueError("expected_pool must be the approved Ethereum Aave V3 Pool")
        for name, value in (
            ("portfolio_pct", self.portfolio_pct),
            ("max_exposure_pct", self.max_exposure_pct),
            ("stop_loss_pct", self.stop_loss_pct),
        ):
            if not Decimal("0") < value <= Decimal("1"):
                raise ValueError(f"{name} must be in (0, 1]")

        self._supplied = False
        self._supplied_amount = Decimal("0")
        self._entry_price_usd: Decimal | None = None
        self._pending_entry_price_usd: Decimal | None = None

    def _balance_and_price(self, market: MarketSnapshot) -> tuple[Decimal, Decimal]:
        balance = Decimal(str(market.balance(self.supply_token_address).balance))
        price = Decimal(str(market.price(self.supply_token_address)))
        if balance <= Decimal("0"):
            raise ValueError("No DAI available for supply")
        if price <= Decimal("0"):
            raise ValueError("DAI price is non-positive")
        return balance, price

    def _supply_amount(self, market: MarketSnapshot, *, require_price: bool) -> tuple[Decimal, Decimal | None]:
        balance = Decimal(str(market.balance(self.supply_token_address).balance))
        if balance <= Decimal("0"):
            raise ValueError("No DAI available for supply")
        allocation_pct = min(self.portfolio_pct, self.max_exposure_pct)
        amount = min(balance, balance * allocation_pct).quantize(Decimal("0.000000000000000001"), rounding=ROUND_DOWN)
        if amount <= Decimal("0"):
            raise ValueError("Calculated DAI supply amount is zero")
        if not require_price:
            try:
                price = Decimal(str(market.price(self.supply_token_address)))
            except _DATA_ERRORS:
                return amount, None
            return amount, price if price > Decimal("0") else None
        _, price = self._balance_and_price(market)
        return amount, price

    def _create_supply_intent(self, amount: Decimal) -> AnyIntent:
        return Intent.supply(
            protocol=self.lending_protocol,
            token=self.supply_token_address,
            amount=amount,
            use_as_collateral=False,
            chain=self.chain,
            expected_pool=self.expected_pool,
        )

    def _create_withdraw_intent(self) -> AnyIntent:
        return Intent.withdraw(
            protocol=self.lending_protocol,
            token=self.supply_token_address,
            amount=Decimal("0"),
            withdraw_all=True,
            chain=self.chain,
            expected_pool=self.expected_pool,
        )

    def _forced_intent(self, market: MarketSnapshot) -> AnyIntent:
        if self.force_action == "supply":
            amount, price = self._supply_amount(market, require_price=False)
            self._pending_entry_price_usd = price
            return self._create_supply_intent(amount)
        if self.force_action == "withdraw":
            return self._create_withdraw_intent()
        raise ValueError(f"Unknown force_action: {self.force_action!r}")

    def decide(self, market: MarketSnapshot) -> AnyIntent:
        if self.force_action:
            return self._forced_intent(market)

        if self._supplied:
            if self._entry_price_usd is None:
                return Intent.hold(reason="DAI price baseline unavailable; manual teardown remains available")
            try:
                current_price = Decimal(str(market.price(self.supply_token_address)))
            except _DATA_ERRORS as error:
                return Intent.hold(reason=f"DAI price unavailable; unable to evaluate stop loss: {error}")
            if current_price <= Decimal("0"):
                return Intent.hold(reason="DAI price is non-positive; unable to evaluate stop loss")
            stop_price = self._entry_price_usd * (Decimal("1") - self.stop_loss_pct)
            if current_price <= stop_price:
                return self._create_withdraw_intent()
            return Intent.hold(reason="DAI supply active; manual teardown required unless stop loss triggers")

        try:
            amount, price = self._supply_amount(market, require_price=True)
        except _DATA_ERRORS as error:
            return Intent.hold(reason=f"DAI entry data unavailable: {error}")
        self._pending_entry_price_usd = price
        return self._create_supply_intent(amount)

    def on_intent_executed(self, intent: AnyIntent, success: bool, result: Any) -> None:
        if not success:
            logger.warning("%s execution failed", getattr(intent, "intent_type", "unknown"))
            return
        intent_type = getattr(getattr(intent, "intent_type", None), "value", "")
        if intent_type == "SUPPLY":
            self._supplied = True
            self._supplied_amount = Decimal(str(intent.amount))
            self._entry_price_usd = self._pending_entry_price_usd
            self._pending_entry_price_usd = None
        elif intent_type == "WITHDRAW":
            self._supplied = False
            self._supplied_amount = Decimal("0")
            self._entry_price_usd = None
            self._pending_entry_price_usd = None

    def get_persistent_state(self) -> dict[str, Any]:
        return {
            "supplied": self._supplied,
            "supplied_amount": str(self._supplied_amount),
            "entry_price_usd": str(self._entry_price_usd) if self._entry_price_usd is not None else None,
        }

    def load_persistent_state(self, state: dict[str, Any]) -> None:
        self._supplied = bool(state.get("supplied", False))
        self._supplied_amount = Decimal(str(state.get("supplied_amount", "0")))
        entry_price = state.get("entry_price_usd")
        self._entry_price_usd = Decimal(str(entry_price)) if entry_price is not None else None

    def get_status(self) -> dict[str, Any]:
        return {
            "strategy": self.STRATEGY_NAME,
            "chain": self.chain,
            "supplied": self._supplied,
            "supplied_amount": str(self._supplied_amount),
            "entry_price_usd": str(self._entry_price_usd) if self._entry_price_usd is not None else None,
        }

    def get_open_positions(self):
        from almanak.framework.teardown import PositionInfo, PositionType, TeardownPositionSummary

        positions = []
        if self._supplied and self._supplied_amount > Decimal("0"):
            positions.append(
                PositionInfo(
                    position_type=PositionType.SUPPLY,
                    position_id="aave-v3-dai-supply-ethereum",
                    chain=self.chain,
                    protocol=self.lending_protocol,
                    value_usd=Decimal("0"),
                    details={
                        "asset": self.supply_token_address,
                        "recorded_principal": str(self._supplied_amount),
                        "value_usd_unknown": True,
                    },
                )
            )
        return TeardownPositionSummary(
            deployment_id=getattr(self, "deployment_id", None) or self.STRATEGY_NAME,
            timestamp=datetime.now(UTC),
            positions=positions,
        )

    def generate_teardown_intents(self, mode=None, market=None) -> list[AnyIntent]:
        if not self._supplied:
            return []
        return [self._create_withdraw_intent()]

    def get_teardown_profile(self):
        from almanak.framework.teardown import TeardownAssetPolicy, TeardownProfile

        return TeardownProfile(
            natural_exit_assets=[self.supply_token_address],
            recommended_target=self.supply_token_address,
            estimated_steps=1,
            chains_involved=[self.chain],
            has_lending_positions=True,
            preferred_asset_policy=TeardownAssetPolicy.KEEP_OUTPUTS,
        )
