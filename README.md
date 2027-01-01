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
