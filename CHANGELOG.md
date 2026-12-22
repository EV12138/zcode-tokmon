# Changelog

All notable changes to Tokmon are documented here.

## 1.1.24 — 2026-12-22

- Rename the 80~160 t/s rate tier from "良好" to "一般" (range unchanged).

## 1.1.23 — 2026-12-22

- Rate color tiers simplified from 6 tiers to 4: 慢 (<80 t/s, amber), 良好
  (80~160 t/s, lime), 快 (160~240 t/s, green), 极快 (≥240 t/s, cyan). Integer
  boundaries go to the higher tier; "极慢" and "一般" tiers removed.
- Added `tests/test_rate_tiers.cjs` to CI for rate-tier boundary checks.

## 1.1.22 — 2026-12-18

- **Floating status bar without touching `ZCode.app` (macOS)**: new `watch.py`
  (LaunchAgent `ai.tokmon.attach`) + `attach.py` attach `inject-main.cjs` into a
  running ZCode main process via Electron's temporary local inspector channel
  (`SIGUSR1` on macOS), seed the active session id, and immediately close the
  inspector. Survives ZCode updates and never trips Gatekeeper ("app is damaged").
- **Removed `app.asar` injection**: `patch_asar.py` and `auto_repair.py` are
  retired; modified ZCode bundles are rejected by Gatekeeper on macOS and the old
  rollback repack was not guaranteed to be byte-identical.
- **Context-window fallback to ZCode's built-in catalog**: when no personal or
  legacy model rule sets `contextWindow` (e.g. ZCode prunes a rule once it matches
  the built-in value), resolve the window from the highest-revision
  `zcode-builtin.json` using the same ordered, case-insensitive full-match
  semantics as ZCode, so the context percentage no longer disappears.
- **Per-turn usage chips** (unreleased 1.1.16–1.1.21): completed turns from
  `turn_usage` appear as compact chips in assistant action rows with a hover/click
  detail card (input, cache read/write, uncached input, output, duration, hit rate).
- **Remote freshness & recovery**: startup warm-up + independent background
  refresh loop keeps remote data fresh while idle; 1 s probing for failing targets
  with exponential backoff (5 s → 10 s → 20 s → 40 s → `neg_cache_s`); default
  `control_persist_s` raised to 900 s; pump heartbeat 1.6 s.
- **Log rotation**: `inject.log` rotates at 256 KB (keeping one `.1` file)
  instead of going silent once full.
- **Fix**: start the `serve()` remote warm-up thread after `maybe_refresh` is
  defined, eliminating a startup `NameError` in `inject.log`.
- **Tests**: replaced `test_auto_repair.py` with `test_attach_watch.py`, extended
  `test_model_context.py` for built-in fallback, and added `turn_usage` coverage
  to `test_data.py`.

## 1.1.15 — 2026-10-21

- Added the current session's today average speed: weighted average of all
  completed requests since local midnight (total output / total generation
  time).
- Shown alongside the today peak in the rate tooltip and details panel, with
  the number of completed requests for the day.

## 1.1.14 — 2026-10-21

- Rate tooltip now states the peak range: the highest single-request tok/s
  among the last 5 completed requests; the request count is the session total.
- Added the current session's today peak (all completed requests since local
  midnight) to the tooltip and details panel.
- Hover tooltips are more robust during task execution: per-group
  mouseenter/mouseleave instead of mouseover/mouseout, and the open tip is
  restored after the bar is reinserted by React.

## 1.1.13 — 2026-10-20

- macOS auto-repair agent: `patch_asar.py install` installs a LaunchAgent that
  watches `app.asar` and re-injects the status bar after ZCode updates.
- If ZCode was already launched by the updater, the agent restarts it once when
  it is within 5 minutes of launch and no request is running.
- `patch_asar.py install --no-auto-repair` opts out; `remove` uninstalls the
  agent; the `auto_repair` config flag can disable repairs.
- `auto_repair.py status` shows the agent state; logs go to `auto-repair.log`.
- Added `tests/test_auto_repair.py` and CI coverage.

## 1.1.12 — 2026-10-19

- All percentage values in the status bar, hover tooltips and details panel now
  use exactly one decimal place (e.g. 45.0%, 88.0% instead of 45%, 88%).

## 1.1.11 — 2026-10-19

- Hover tooltips stay open while the chat auto-scrolls during streaming, and
  follow the data bar when it moves; they no longer disappear on every scroll.
- Re-entering the same data group after the tip was hidden reopens it instead
  of being blocked by stale hover state.

## 1.1.10 — 2026-10-19

- Switching the model in the current chat immediately recalculates the context
  percentage against the newly selected model's window.
- The selected model is read from the composer picker and the persisted model
  selection; no completed request or new session is needed.
- Remote sessions use the remote host's own model window table.
- The tooltip notes that token usage still comes from the last completed
  request until the next send.

## 1.1.9 — 2026-10-19

- Context window now comes from the selected model's own ZCode configuration
  (model rules first, then the provider model's `limit.context`), matched by
  provider + model.
- Provider rules and the builtin catalog are fallbacks only; a 300k model is no
  longer displayed or graded against 1M.
- Local and SSH remote agents each read their own machine's model config.

## 1.1.8 — 2026-10-18

- Context colors now use the actual usage percentage; the 25% baseline is gone.
- 45% now shows chartreuse (正常) instead of green, matching the displayed number.
- `context_baseline_pct` is removed from the default config and the data payload.

## 1.1.7 — 2026-10-18

- Rate and context tooltips now explain color tiers with swatches: each level shows a color block, its name and range, with the current tier highlighted.
- Textual color descriptions removed from the tooltips.

## 1.1.6 — 2026-10-18

- Context percentage now displays the actual usage; the 25% baseline applies only to color grading.
- Tooltip and panel show both the actual percentage and the color-grading value.

## 1.1.5 — 2026-10-18

- Context color tiers corrected: <30% green, 30–50% chartreuse, 50–70% amber, 70–85% orange-red, ≥85% deep red.

## 1.1.4 — 2026-10-18

- Context color thresholds: <50% green, 50–70% amber, 70–85% orange-red, ≥85% deep red.
- The chartreuse tier is no longer used for context (still used for rate).

## 1.1.3 — 2026-10-18

- Context usage percentage now starts from 25% by default: `(raw% - 25) / 75 × 100`.
- Values at or below 25% show 0%; raw 100% shows 100%; tooltip shows both raw and adjusted.
- Configurable via `context_baseline_pct` (set 0 to use the raw percentage).
- Color tier uses the same rounded percentage as the displayed value (fixes 70%/85%/95% boundary mismatches).

## 1.1.2 — 2026-10-18

- Rate chip color tiers: <15 deep red, 15–30 orange-red, 30–50 amber, 50–80 chartreuse, 80–150 emerald, >150 cyan.
- Context usage color tiers: <50% green, 50–70% chartreuse, 70–85% amber, 85–95% orange-red, ≥95% deep red.
- Tier labels added to hover cards and details panel.

## 1.1.1 — 2026-10-18

- Cache hit rate shown after session total, source-specific today, and combined today.
- Cache hit rate breakdown (local / remote) in the details panel.

## 1.1.0 — 2026-10-18

- Model breakdown (`/usage models[:days]`) with cache hit rate and average TTFT.
- Recent request details (`/usage recent[:N]`) with rate, TTFT, retries and tool calls.
- Context window percentage from the ZCode model catalog, with 80% / 95% warnings.
- Dynamic remote target reload when `config.json` or ZCode `setting.json` changes.
- Fixed remote agent deploy when passing stdin (input/stdin conflict).

## 1.0.0 — 2026-10-18

First open-source release.

- Local + SSH remote token usage and generation-rate monitoring.
- MCP tool `token_monitor(scope)`, slash commands `/usage`, `/usage-watch`, `/usage-bar`.
- Optional floating status bar under the composer: rate, session total, context length,
  source-specific today, combined local + SSH today, remote health, details panel.
- Auto-deploy and SHA256-verify the remote agent over SSH; ControlMaster connection reuse.
- Read-only SQLite access; zero client-file modification for core features.
- Rate semantics: output tokens ÷ generation window, reasoning/Claude from `started_at`,
  200 ms–1 h guard, weighted aggregation, 20-row scan-back for last valid rate.
- Data verification: unit tests plus independent SQL cross-checks.
- Status bar injection is opt-in; removal restores `app.asar` byte-for-byte.

## 0.3.x

- Data-layer audit: today/session/context/rate/delta semantics pinned by tests.
- Background remote refresh (SSH latency never blocks the UI).
- SQL aggregation for window totals (no sample truncation).
- SSH subprocess stdin isolation (fixes data-pump EOF restarts).
- Serve restart race fixed (stale exit callbacks no longer clear the live child).
- Portable remote SHA check (`sha256sum` or `shasum`), cached per target.

## 0.2.x

- Per-session routing by exact session id (local and remote databases are separate).
- Context length display.
- Status bar UI rewrite: line icons, hover explanation cards, details panel.
- In-place DOM updates (no layout jitter).

## 0.1.x

- Initial query core, MCP server, terminal dashboard, remote auto-deploy.
