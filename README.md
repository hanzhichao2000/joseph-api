# joseph-api

Shared data model and API for the joseph-* family. Bottom of the dependency DAG: this package
imports nothing from other joseph packages; every package may import it.

Holds instruments (Instrument / Future / Option / Exchange / AssetType), contract specs, the
bar / tick / settlement / margin / fee DTOs, OrderCommand, LogicalOrder, PhysicalOrder,
OrderBookSnapshot and ExecutionReport DTOs, and the revision-record DTOs
(capability, version, source, revision id, digest, receipt plus immutable relative-path file list).

Does not hold: the DAL interface or preflight (joseph-dal), canonical JO order commands
(joseph-mini), factor definitions (joseph-alpha), vendor field mappings (provider plugins).

QuantLib: `Option` carries `exercise_style` (CFFEX index options are European) so it maps onto
QuantLib instruments; conversion helpers, if wanted, live in an optional `joseph-api[quantlib]`
extra and never in the core package.

`ExecutionReport` optionally carries a nonnegative `fee` on fills and optional
`SyntheticFillMetadata` describing the synthesis method, unmet constraints, actual VWAP
(volume-weighted average price) deviation in basis points, and review warning. These fields
are optional for compatibility with existing venue reports; non-fill reports cannot carry them.

Order commands preserve the original decision `as_of` without carrying a fill policy; matching
policy belongs to the configured gateway session. Exactly one of positive `quantity`, positive
`cash_budget`, or nonempty `funding_order_ids` is required; the latter two are buy-only. `after`
expresses ordering, not funding. Logical and physical orders preserve the command form.

A quantity command or fill may carry `exact_quantity` as a positive canonical decimal string
(plain notation, no sign, exponent, leading integer zeros, trailing fractional zeros, or trailing
decimal point). Its float projection must equal `quantity`; JSON retains the exact string.
Fills may carry a boolean `terminal`. These fields are optional on the stateless DTOs for legacy
compatibility: the order owner and gateway enforce the context-specific requirement for exact
spot quantities and explicitly terminal exact amount fills, as well as report lifecycle rules.
Amount commands have no preset quantity. Non-fill reports cannot carry these fill fields.

Execution clocks opt in to `EpochNanosecond(epoch_ns)` for signed UTC epoch nanoseconds
in the range `-2**63 + 1` through `2**63 - 1`. Use `parse` for UTC RFC3339 strings with
7–9 fractional digits or `from_datetime` to lift an aware UTC Python datetime. `isoformat()`
returns nine fractional digits. `OrderCommand.as_of`, `PhysicalOrder.deadline`, and
`ExecutionReport.venue_clock` serialize this opt-in value as
`{"type":"epoch_ns_v1","epoch_ns":"123456789"}` and accept the same tagged object.
Built-in Python datetimes and ISO timestamps with up to six fractional digits retain
their existing JSON representation. The same precision limit applies to UTF-8 bytes.
Execution fields reject other datetime subclasses, booleans and floating-point epochs.
A nanosecond difference that
cannot fit Python's microsecond-resolution `timedelta` raises an error; use `epoch_ns` for exact
integer arithmetic. Exact clocks are immutable and UTC-only.

Public contracts are maintained in the public documentation repository.

## Local hooks

```sh
uv sync --locked --extra dev && .venv/bin/pre-commit install && .venv/bin/pre-commit install --hook-type pre-push
```

`keywords/public-boundary.txt` holds publishable markers only; private-term scanning runs in the private hub on the PR head.

### Intraday opening fees

`Fee` and `CostConfig` carry optional `intraday_open_rate` (a fraction of notional)
and `intraday_open_fixed_per_lot` (currency per lot), independently of the legacy
`fee_unit`. Zero is explicit. Null means unspecified. These fields describe
opening fees for intraday trades in either direction and do not select a settlement rule.

## Crypto market records

Use `CryptoInstrument` with explicit base and quote assets. Pass `settlement_asset=Currency.USDT`
for a linear perpetual and omit settlement for spot. The raw venue code is `exchange_symbol`.
The registry requires the qualified route even when just one product is registered.
General instrument construction and both registry entry points require a crypto profile
when the asset type is explicitly `CRYPTO`. Registration requires typed exchange and crypto
profile fields. Use model validation to normalize a profile before registering it.
Lookups also check this requirement when a registered legacy instrument's asset type changes.
The generic symbol split preserves the full suffix, such as `LINEAR_PERP:BTCUSDT:USDT`.
For venue routing, use the `exchange_symbol` of the profile returned by
`InstrumentRegistry.get_crypto`. The legacy `InternalSymbolMixin` rejects crypto routes.

| Qualified route | Raw code | Base | Quote | Settlement |
| --- | --- | --- | --- | --- |
| `BINANCE.SPOT:BTCUSDT` | BTCUSDT | BTC | USDT | — |
| `BINANCE.LINEAR_PERP:BTCUSDT:USDT` | BTCUSDT | BTC | USDT | USDT |
| `BINANCE.SPOT:ETHUSDT` | ETHUSDT | ETH | USDT | — |
| `BINANCE.LINEAR_PERP:ETHUSDT:USDT` | ETHUSDT | ETH | USDT | USDT |

```python
from joseph_api import (
    CryptoBaseAsset, CryptoInstrument, CryptoProduct, Currency, InstrumentRegistry,
)

registry = InstrumentRegistry()
registry.register(CryptoInstrument.create(
    product=CryptoProduct.SPOT,
    exchange_symbol="BTCUSDT",
    base_asset=CryptoBaseAsset.BTC,
    quote_asset=Currency.USDT,
))
spot = registry.get_crypto("BINANCE.SPOT:BTCUSDT")
assert spot.exchange_symbol == "BTCUSDT"
assert CryptoInstrument.model_validate_json(spot.model_dump_json()) == spot
```

Build a `CryptoQuantityScope` with the qualified symbol, order type, source, rule version,
required filter IDs, effective event time and decision cutoff. Pass it to `check_crypto_quantity`
with a `CryptoQuantity` carrying the source decimal text and unit and the supplied rule records.
The function validates the quantity, scope and each rule, including nested clocks and values
set through unchecked copies. Constructing or reading a `CryptoQuantityCheck` validates the
same nested records. Rule iterables are validated item by item in iteration order. Reading
`status` or calling `project()` rechecks the evidence. Each required filter
needs one applicable step. Missing or ambiguous evidence is unverified. A failed step or a
float projection that becomes infinite or underflows to zero makes the result invalid.
A valid result's `project()` returns the positive finite `quantity` and canonical
`exact_quantity` used by execution. For example, the
source text `0.00003000` survives in the check while the projected exact field is `0.00003`.
Check price precision, notional and eligibility in the caller.

### Market evidence and visibility

Every observation pairs exact field values with source evidence. `SourceEvidence` carries the
source, dataset and an archive, REST or stream locator. Archive locators carry the
partition, verified file SHA-256 and row position. REST uses a request ID and row position.
Streams use a session ID and message position. Archive rows require a source revision, which
can be the verified file digest when it identifies the revision. The optional `publication`
field carries a separate `RevisionRecord`. Preserve both identities independently. Delivery
validation checks each item in a publication file iterable in iteration order.

`EpochTimestamp` carries the original signed integer and explicit `ms` or `us` unit and uses
checked signed 64-bit UTC microseconds for comparison. `UtcWindow` reads a half-open interval.
Timestamp comparisons, window membership and visibility checks require valid
`EpochTimestamp` values. Use `SourceInterval` for durations.
With `end_inclusive=True`, the exclusive end advances by one original source tick. Keep venue
event, receipt and first-known clocks in `ObservationClocks`, and trade or funding event time
in the observation. As-of use requires a known observation time at or before the cutoff, plus
`revision_first_known` for versioned sources. An archive with unknown availability is still
available for historical inspection.

`TradeDelivery` preserves a `RawCryptoTrade` and the evidence for one delivery. Price is in
quote per base, and each quantity uses its named asset. The venue trade ID is opaque. Optional
quote and aggressor evidence each need their own first-known clock to enter an as-of view.
The trade time, price and base quantity each require their own first-known clock.
Every required field, the delivery and any pinned source revision must be known at or before
the cutoff. Deliveries with incomplete timing evidence can be stored and inspected as history.
`TradeDelivery` construction validates nested trade, source and clock records. Its
`visible_trade_at(cutoff)` also validates the cutoff and revalidates the delivery before use.

`project_crypto_trades` validates its `EpochTimestamp` cutoff and optional `SourceRevisionPin`
before reading deliveries, even if the iterable is empty. It validates every delivery and its
nested trade, clocks and source evidence before applying visibility or revision filters.
The pin selects a source revision.
Omit it to select unversioned deliveries. Replay compares each independently visible field
in the supplied delivery order. A delivery that contradicts accepted visible evidence enters
the conflict list. Its remaining fields cannot supplement that execution. A qualified route and
raw trade ID contribute one execution once compatible evidence supplies its trade time, price
and base quantity. Consumers decide how conflicts affect coverage.

A `CryptoTradeProjection` carries its cutoff, pin and ordered input deliveries, including raw
observations held back at the cutoff, so it can be replayed. The `trade` on each
`CryptoTradeExecution` contains the eligible fields for consumption. Each execution also carries
the cutoff, pin and its compatible delivery evidence and can be validated independently.
Constructors and Python or JSON validation check the nested records and replay context before
replaying the supplied evidence to verify exact field values, compatible clock precision,
execution order and conflict attribution. Previously serialized projections require reconstruction
from the original deliveries and replay settings.

Replay validation checks consistency with the supplied inputs. The caller establishes the provenance
and ordering of the deliveries, the accuracy of the first-known clocks, and the expected cutoff
and source pin. Use independently verified inputs to establish coverage or make a decision.

### Candles and funding

`SpotClosedMinute` carries traded open, high, low and close, base and quote volumes, trade
count and the two taker-buy volumes. `SpotCandleUpdate` carries live OHLC and base volume.
For either spot record, supply the explicit source `closed` flag and a `field_clocks` entry
for `finality` and each required value. Every entry needs an independent `first_known` time
at or before the cutoff, along with eligible row and source revision evidence. A missing
flag, omitted or empty clock collection, or unknown or late field time blocks as-of use
while preserving the original values for historical inspection.

A provisional update with explicit `closed=False` and complete evidence can be
`is_visible_at(cutoff)`. A close requires `closed=True`, complete visible evidence and a
cutoff at or after the exclusive window end. Use `is_closed_at(cutoff)` on an update and
`is_visible_at(cutoff)` on a closed minute.

`PerpetualPriceCandle` identifies each `trade`, `mark` or `index` series by role, route, interval
and source evidence. The trade role requires base volume, including an explicit zero when
observed. Reference series have absent traded volume. An index candle requires its own
`index_reference`. Point-in-time use requires an ended window and separate first-known
evidence for OHLC and for the role's base volume or index reference when required.
Executable quotes require separate book evidence.

`PublishedFundingRate` preserves these fields:

| Field | Representation |
| --- | --- |
| `instrument` | Qualified USDT linear perpetual profile |
| `rate` | Exact signed dimensionless fraction. `-0.00010000` retains its sign and scale |
| `interval` | Positive source integer with declared `us`, `ms`, `s`, `m`, `h` or `d` unit |
| `event_time` | Actual event epoch and its original `ms` or `us` unit |
| `clocks` | Separate optional venue event, receipt and first-known UTC clocks |
| `source` | Dataset, locator, source revision and its availability when known, plus optional publication binding |

An explicit zero rate is valid. Availability requires independent evidence for the observation
and revision. Forecasts and account payments have separate contracts. Crypto decimal fields
use plain decimal strings to preserve source text exactly. The records are immutable, reject
unknown fields and use `model_dump_json()` and `model_validate_json()` for interchange.
