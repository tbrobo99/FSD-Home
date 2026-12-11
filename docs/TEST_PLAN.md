# Test plan

This file records what was actually run, not what we hoped would pass. The original results below were recorded on `main`.
The approval safety enhancement results were recorded separately
on the local contribution branch. To reproduce:

```bash
python -m unittest discover -s tests -v
python -m eval.run
```

Latest local regression run: 509 tests OK (2026-12-05).
Previous intent-parser regression: 68/68 (100.0%); not rerun in this validation.

## 1. Unit / integration test cases

Grouped by module. The "Actual" column is the observed result of running that
module; the original full suite was run as a whole (364 tests, OK).
The latest local regression results are documented below.

| # | Test case | Expected behavior | Actual behavior | Status |
|---|---|---|---|---|
| 1 | NLU — device & action resolution (`test_nlu`, 38 tests) | A home command resolves the right device and actions; unknown devices are named back, not guessed | 38/38 passed | PASS |
| 2 | NLU — heat-risk wording regression | "kitchen heat risk" / "dryer adding heat" must NOT become a heating command; "heat the bedroom" must | 3 added regression tests passed | PASS |
| 3 | Phase 2 safety (FR-4/5/6) (`test_fr456`, 15 tests) | Per-action approval, revalidation, cooktop guards, append-only audit | 15/15 passed | PASS |
| 4 | Phase 2 end-to-end scenarios (`test_phase2`, 41 tests) | Two separate Tier-2 cards, expiry, quiet period, dryer restart is reminder-only | 41/41 passed | PASS |
| 5 | Chat / command split (`test_chat`, 28 tests) | Greetings get a text-only reply with no tools and no device write; commands stay on the rule path | 28/28 passed | PASS |
| 6 | Agent core (`test_agent`, 53 tests) | Intent handling, whitelist, audit, fallback | 53/53 passed | PASS |
| 7 | Agent loop (`test_agent_loop`, 53 tests) | Sensors → risk → policy → act/ask loop stays deterministic | 53/53 passed | PASS |
| 8 | Cascade vs Agent mode (`test_agent_mode`, 21 tests) | Same sentence answered by both modes; rules decide when model is absent | 21/21 passed | PASS |
| 9 | Food / scene helpers (`test_food` 35, `test_scenes` 15) | Scene and helper logic returns expected structures | 50/50 passed | PASS |
| 10 | Demo password gate (`test_auth`, 11 tests) | Off by default; wrong password rejected; signed cookie; rotation invalidates sessions; cookie flags set | 11/11 passed | PASS |
| 11 | Live notifications (`test_events`, 8 tests) | Event fan-out, unsubscribe, bounded queue, late subscriber, SSE framing | 8/8 passed | PASS |
| 12 | Intent-parser regression (`eval.run`) | ≥95% intent accuracy | 68/68 = 100.0% | PASS |
| 13 | Savings report (`test_savings`) | Energy / cost / CO2 estimates use sourced figures | Passed after merge | PASS |
| 14 | Heat & energy indices (`test_heat_energy`) | HSI / PLI indices score as specified | Passed after merge | PASS |

### Level 2 approval safety enhancement

Validation date: 2026-12-05.

The approval queue now follows a fail-closed policy when an approval
deadline is invalid or missing. Such requests are closed as expired
rather than confirmed or left pending.

Both confirmation and periodic expiry processing record the blocking
reason in the append-only audit trail.

| Test case | Expected behavior | Actual behavior | Status |
|---|---|---|---|
| Confirmation after decline | Previously declined approval cannot be confirmed | Passed | PASS |
| Concurrent confirmations | Only one confirmation succeeds | Passed | PASS |
| Approval queue restart simulation | Previous approval ID is rejected by a new queue | Passed | PASS |
| Unknown approval ID | Unknown requests cannot be confirmed or declined | Passed | PASS |
| Invalid deadline | Confirmation is blocked | Passed | PASS |
| Missing deadline | Confirmation is blocked | Passed | PASS |
| Invalid deadline sweep | Invalid pending request is expired | Passed | PASS |
| Missing deadline sweep | Request without a deadline is expired | Passed | PASS |
| Valid pending approval | Valid request remains pending | Passed | PASS |
| Confirmation audit trail | Approval ID and blocking reason are recorded | Passed | PASS |
| Expiry sweep audit trail | Approval ID and blocking reason are recorded | Passed | PASS |

Test file: `tests/test_approval_safety.py`

Before the safety fix, the initial six tests produced four passes and
two failures. After the fix and additional coverage, all eleven
approval safety tests passed.

Full regression suite: 509/509 tests passed in 105.219 seconds
using Python 3.13.17.

These results were obtained locally on the safety enhancement branch.
The tests use a temporary database and do not verify physical
appliance operation or the deployed cloud interface.

## 2. Manual / demo test cases (run by a human)

These cannot be honestly reported as "pass" from this environment: they need a
browser or a phone. Status is recorded as **NOT RUN** until someone actually
executes them. Do not mark them PASS without evidence.

| # | Test case | Expected behavior | Actual behavior | Status |
|---|---|---|---|---|
| 15 | Live demo opens over HTTPS | `https://fsd-home-demo.duckdns.org/?ui=v6` loads the dark v6 console | Verified reachable earlier (HTTP 200); re-check before presenting | NOT RUN (this run) |
| 16 | Password gate on public demo | With `DEMO_PASSWORD` set, an anonymous visitor sees the sign-in page; wrong password is rejected; correct password opens the app | End-to-end HTTP flow verified locally (8/8 steps); cloud config not yet applied | NOT RUN (cloud) |
| 17 | Two approval cards, oven scenario | `--scenario oven` shows two independent cards with different `approval_id`; answering one leaves the other pending | Verified in earlier walkthrough; not part of this automated run | NOT RUN (this run) |
| 18 | Voice input on phone | Tap mic, speak, stop → text appears in the input for review, not auto-sent; re-tapping keeps the draft | Fixed earlier; needs a real phone browser to re-confirm | NOT RUN |
| 19 | Push notification on phone | With alerts enabled and the page open, a Tier-2 approval shows a system notification | SSE delivery verified end-to-end locally; browser notification needs a real device | NOT RUN |
| 20 | UI version switch | `?ui=v6` loads Mission Console; switching to v5 and back works | Implemented; needs a browser to re-confirm after the latest changes | NOT RUN |

## 3. What is proven vs what is claimed

- **Proven by commands in this file:** all 364 unit tests, the 68-case intent
  regression, the auth HTTP flow, and the SSE delivery.
- **Implemented but needs a device/browser to demo:** password gate on the
  cloud host, system notifications, phone voice, UI switching.

- **Proven by the 2026-12-05 local regression run:** all 509 tests,
  including 11 additional approval safety tests.
- **Not verified in this run:** physical appliance operation,
  cloud deployment, browser behavior, and the separate intent-parser
  evaluation.

## Level 2 Approval UI Safety Enhancement

Date: 2026-12-06

### Implementation

- Display an individual countdown for each pending approval.
- Reject missing, malformed, and expired approval deadlines.
- Disable both approval buttons while a request is processing.
- Prevent duplicate and conflicting approval submissions.
- Preserve uncertain approval locks after communication failures.
- Prevent older refresh responses from overwriting newer state.
- Display approval, decline, expiry, and safety-block feedback.

### Automated Verification

Run:

    node --test tests/test_approval_ui.cjs
    python -m unittest discover -s tests -v

| Test category | Passed | Failed |
|---|---:|---:|
| Approval deadline validation | 10 | 0 |
| Approval and decline event handling | 7 | 0 |
| Server refresh and recovery | 6 | 0 |
| Python regression suite | 509 | 0 |
| Total | 532 | 0 |

Environment:
- Windows 11
- Python 3.13.17
- Node.js 24.21.0

Python regression runtime: 122.121 seconds.

### Manual Browser Verification

Environment: local mock simulator, oven scenario,
LLM disabled, no real LG device connection.

Observed results:
- Level 2 approval sheet displayed correctly.
- Individual countdowns displayed for multiple requests.
- Remaining time decreased during observation.
- Approval success feedback displayed correctly.
- Decline success feedback displayed correctly.
- Approval sheet disappeared after the waiting period.
- Normal Home interface remained accessible.

### Verification Limitations

- JavaScript tests use mocked API responses and UI dependencies.
- Visual button disabling during processing was not directly observed.
- The exact expiry transition was not directly observed.
- Different simultaneous approval deadlines were not manually tested.
- Real appliance execution and AWS deployment were not tested.
- Intent evaluation and simulated-week evaluation were not rerun.
- JavaScript tests were executed locally, not through GitHub Actions.

## Level 2 Approval Connection Safety and Result Feedback

Date: 2026-12-07

### Connection Safety Improvements

- Block approval and decline requests when server status
  is unavailable or outdated.
- Require verified approval status before accepting answers.
- Apply a 10-second approval status freshness threshold.
- Restore approval availability after a valid status update,
  subject to existing deadline and uncertainty checks.
- Prevent older successful responses from overriding
  newer connection failures.

### Approval Result Feedback Improvements

- Display recent approval results alongside existing
  toast notifications.
- Distinguish approved, declined, blocked, expired,
  and unverified outcomes.
- Retain up to three recent results, newest first.
- Display request descriptions, result messages,
  and local processing times in English format.
- Allow users to clear recent results.
- Keep result history in page memory, separate from
  the persistent server audit trail.
- Update browser asset cache versions.

### Automated Verification

Run:

    node --check app/web/hub/hub.js
    node --test tests/test_approval_ui.cjs
    python -m unittest discover -s tests -v

| Test category | Passed | Failed |
|---|---:|---:|
| Existing approval UI safety tests | 23 | 0 |
| Connection safety tests | 10 | 0 |
| Approval result feedback tests | 10 | 0 |
| Python regression suite | 509 | 0 |
| Total | 552 | 0 |

Environment:
- Windows 11
- Python 3.13.17
- Node.js 24.21.0

Python regression runtime: 112.448 seconds.

### Manual Browser Verification

Environment: local mock simulator, oven scenario,
LLM disabled, no real LG device connection.

Observed results:
- Level 2 approval requests displayed correctly.
- Approval and decline result cards displayed correctly.
- Recent results remained visible after toast notifications.
- Newest results appeared first.
- Previous results remained visible.
- Clear button removed the result panel.
- New results appeared again after clearing.
- Processing times displayed in English format.
- Browser reload cleared the temporary result history.
- Home interface remained accessible.

### Verification Limitations

- JavaScript tests use mocked API responses and UI dependencies.
- The three-result retention limit was verified automatically,
  not manually in the browser.
- Connection failure and stale-status behavior were verified
  through automated tests, not manual network interruption.
- Server audit persistence after clearing UI results was
  not independently verified in the browser.
- Real appliance execution and AWS deployment were not tested.
- Intent and simulated-week evaluations were not rerun.
- GitHub Actions integration remains pending.

## Level 2 Compact Approval UI and Recommendation Evidence

Date: 2026-12-07

### Design Objectives

- Reduce cognitive load and approval fatigue.
- Present essential information at a glance.
- Minimize unnecessary text and scrolling.
- Preserve individual approval decisions and safety warnings.
- Apply progressive disclosure to recommendation evidence.

### UI Improvements

- Group approval requests by risk type.
- Display current risk scores and relevant context tags.
- Use device-specific icons and action-specific buttons.
- Combine device names and recommendation purposes.
- Display essential safety warnings outside expandable details.
- Provide expandable recommendation evidence.
- Distinguish current risk scores from scores when proposed.
- Place countdowns alongside collapsed evidence controls.
- Reduce card spacing and unnecessary text.
- Maintain existing font sizes and button touch targets.
- Preserve individual approval deadlines and safety checks.
- Update browser asset cache versions.

### Backend Improvements

- Include candidate recommendation reasons in serialized data.
- Preserve recommendation evidence in approval requests.
- Preserve empty reasons without inventing evidence.
- Keep existing approval authorization logic unchanged.

### Automated Verification

Run:

    node --check app/web/hub/hub.js
    node --test tests/test_approval_ui.cjs
    python -m unittest discover -s tests -v

| Test category | Passed | Failed |
|---|---:|---:|
| Existing approval UI safety tests | 23 | 0 |
| Connection safety tests | 10 | 0 |
| Approval result feedback tests | 10 | 0 |
| Compact approval data tests | 12 | 0 |
| Compact approval HTML tests | 8 | 0 |
| Live risk context tests | 8 | 0 |
| Existing Python regression suite | 509 | 0 |
| Approval evidence tests | 3 | 0 |
| Total | 583 | 0 |

Environment:
- Windows 11
- Python 3.13.17
- Node.js 24.21.0

Final test runtimes:
- Python: 137.839 seconds.
- JavaScript: 250.9979 milliseconds.

### Manual Browser Verification

Environment: local mock simulator, oven scenario,
LLM disabled, no real LG device connection.

Observed results:
- Multiple approval requests were grouped by risk type.
- Current risk scores and context tags displayed correctly.
- Device-specific icons and action labels displayed correctly.
- Essential safety warnings remained visible.
- Backend recommendation evidence displayed correctly.
- Risk scores when proposed displayed correctly.
- Individual countdowns updated correctly.
- Expanded evidence remained open during periodic updates.
- Collapsing evidence reduced the card height.
- Individual approval and decline actions worked correctly.
- Approval and decline result cards displayed correctly.
- Expired requests disappeared after the waiting period.
- Compact layout reduced unnecessary text and scrolling.
- Final browser verification checklist: 6 of 6 passed.

### Design Iteration

The initial compact layout was reviewed in the browser.
Although the information was understandable, individual
approval cards occupied too much vertical space.

A second iteration combined related information, shortened
nonessential text, and placed evidence controls and countdowns
on the same row when space allowed.

The revised layout improved visibility of multiple requests
while preserving essential safety information, readable text,
and individual approval controls.

### Verification Limitations

- JavaScript tests use mocked API responses and UI dependencies.
- Card height reduction was not quantitatively measured.
- Scrolling may still be required on smaller screens.
- Usability improvements were not validated with external users.
- Recommendation evidence reflects conditions when proposed.
- Estimated appliance values are based on policy rules,
  not independent physical measurements.
- Connection interruption was not manually tested.
- Exact deadline-transition button disabling was not observed.
- Real appliance execution and AWS deployment were not tested.
- Intent and simulated-week evaluations were not rerun.
- Formal accessibility verification remains pending.
- GitHub Actions integration remains pending.

## Level 2 Approval Accessibility

**Date:** 2026-12-07

### Objective

Improve keyboard accessibility and assistive technology
support while preserving per-action approval safety.

### Implementation

- Added descriptive accessible labels to approval buttons
  and recommendation details.
- Identified the approval sheet as a non-modal dialog.
- Preserved keyboard focus during approval sheet updates.
- Prevented focus from automatically moving to another
  approval button when a request disappears.
- Restored focus to the current navigation tab when
  all approval requests were removed.
- Added state-based live announcements without announcing
  every countdown tick.
- Added textual risk levels alongside risk colors.

### Automated Test Results

| Test suite | Passed | Failed |
|---|---:|---:|
| Python regression tests | 512 | 0 |
| JavaScript approval UI tests | 94 | 0 |
| Total | 606 | 0 |

Added 23 JavaScript accessibility tests covering risk
labels, accessible action names, focus management,
and state-based announcements.

### Manual Verification

Environment: Windows 11, local mock-device backend.

- PASS: High risk level displayed with text and color.
- PASS: Tab and Shift+Tab keyboard navigation.
- PASS: Visible keyboard focus indicators.
- PASS: Focus retained during periodic updates.
- PASS: Approval countdown updates.
- PASS: Expired requests removed from the approval sheet.
- PASS: Requests declined using the Enter key.
- PASS: No automatic focus transfer to another
  device's approval button.
- PASS: Focus returned to the current navigation tab
  after all requests were removed.
- PASS: Other navigation tabs remained accessible
  while approvals were pending.
- PASS: Pending requests and countdowns remained
  available during navigation.

### Limitations

- Actual screen reader speech output was not verified.
- An intermittent keyboard selection issue resolved
  during testing, but its cause was not established.
- Automated accessibility tests use mocked DOM helpers.
- Full WCAG compliance and cross-browser accessibility
  were not evaluated.
- No physical appliances or AWS deployment were tested.
- GitHub Actions execution has not yet been verified.

## Level 2 Approval UI Continuous Integration

**Date:** 2026-12-07

### Objective

Automatically verify approval UI safety and accessibility
when code changes are submitted.

### Implementation

- Extended the existing GitHub Actions workflow.
- Added an independent approval-ui test job.
- Configured Node.js 24 on Ubuntu and Windows.
- Preserved the existing Python test matrix, intent parser
  evaluation, and server smoke tests.
- Retained the existing workflow triggers.
- No additional third-party project dependencies required.

### Test Command

    node --test tests/test_approval_ui.cjs

### Verification Status

- Local JavaScript tests: 94 passed, 0 failed.
- Local Python regression tests: 512 passed, 0 failed.
- GitHub Actions execution: pending remote verification.

### Limitations

- Cross-platform CI results have not yet been verified.
- Automated tests do not replace browser-based accessibility
  or physical appliance verification.

## Level 2 Approval Timing, Network Recovery and Final Verification

Date: 2026-12-08

### Objective

Improve approval safety under network interruptions,
delayed responses, and inconsistent client clocks.
Verify approval behavior across the UI, simulator,
and audit trail.

### Implementation

- Use server-based time and a monotonic client clock
  for approval expiration checks.
- Apply a conservative one-second allowance for
  server timestamp precision.
- Block approval decisions when connection status
  is unavailable or stale.
- Invalidate approval status on browser offline events.
- Require refreshed server status after reconnection.
- Apply a 10-second timeout to approval requests
  and related status requests.
- Prevent automatic retries of uncertain decisions.
- Reject outdated refresh responses.

### Final Regression Results

| Test suite | Passed | Failed |
| --- | ---: | ---: |
| Python | 512 | 0 |
| JavaScript approval UI | 104 | 0 |
| Total | 616 | 0 |

Environment:
- Windows 11
- Python 3.13.17
- Node.js 24.21.0
- Local mock backend

Execution time:
- Python: 153.602 seconds
- JavaScript: 328.6714 milliseconds

### Manual Verification

| Verification item | Result |
| --- | --- |
| Approval buttons disabled during offline mode | PASS |
| Approval availability restored after reconnection | PASS |
| Dryer approval and simulator power change | PASS |
| Cooktop decline and simulator power remains off | PASS |
| Completed requests removed from pending approvals | PASS |
| Approval result feedback displayed | PASS |
| Mobile emulation card scrolling | PASS |
| Mobile evidence expansion and collapse | PASS |
| Approval confirmation audit record | PASS |
| Action intent and execution audit records | PASS |
| Decline and blocked action audit records | PASS |
| Activity view consistent with audit records | PASS |

### Findings and Limitations

- CLI scenario initialization directly calls
  sensors.apply_scenario(), while browser scenario
  reset also synchronizes mock devices.
  This is a likely cause of the observed simulator
  and mock adapter state mismatch.
  No backend change was made for this finding.
- Approval cards can obscure device content on
  smaller screens.
- The 10-second freshness and timeout thresholds
  are provisional engineering choices.
- A client-side timeout does not guarantee
  cancellation of server-side execution.
- Actual request timeout and near-expiry behavior
  were not manually verified in the browser.
- Terminal character encoding inconsistency was
  observed; its exact cause was not confirmed.
- Mobile testing used browser emulation rather
  than physical mobile devices.
- Real appliances and AWS were not tested.
- GitHub Actions is disabled in the repository;
  remote CI execution remains unverified.

## Scenario Synchronization and Level 2 Approval Usability

### Implementation

- Unified CLI scenario loading and mock device synchronization
  through ProactiveEngine.load_scenario().
- Preserved the existing scenario reset behavior.
- Restricted scenario device synchronization to the mock backend.
- Moved the Level 2 approval panel from the bottom overlay
  to a sticky position below the application header.
- Added a collapsible approval panel with pending request count
  and nearest expiration time.
- Preserved the collapsed state across periodic refreshes
  and tab navigation.
- Automatically expanded the panel when a new approval arrived.
- Preserved individual approval controls, safety warnings,
  recommendation evidence, and result feedback.
- Improved focus restoration for the collapsible panel.
- Prioritized connection errors over deadline errors
  when approval status is unavailable.
- Used a shared message state for visible status messages
  and accessibility announcements.
- Preserved existing fail-closed approval conditions.

### Automated Verification

Environment: Windows 11, Python 3.13, Node.js 24.

Python:
- Existing regression tests: 512
- New scenario synchronization tests: 6
- Total: 518 passed, 0 failed
- Runtime: 106.359 seconds

JavaScript:
- Existing approval UI tests: 104
- New collapsible panel tests: 12
- New message priority tests: 8
- Total: 124 passed, 0 failed
- Runtime: 398.5976 milliseconds

Combined result: 642 tests passed, 0 failed.

### Manual Browser Verification

Environment: local mock backend, LLM disabled.

- Verified that the oven scenario initialized the mock dryer
  in the running state.
- Verified dryer shutdown through an approved Level 2 request.
- Confirmed the approval panel appeared at the top of the UI.
- Verified collapse and expansion behavior.
- Verified countdown updates while the panel was collapsed.
- Confirmed collapsed state persisted during refreshes
  and navigation to the Devices tab.
- Confirmed improved visibility of the device list.
- Verified individual approval and decline operations.
- Confirmed approval results appeared after processing.
- Checked expanded and collapsed layouts using Chrome
  mobile emulation.
- Simulated network disconnection using Chrome DevTools.
- Confirmed approval and decline controls were disabled.
- Verified connection recovery restored active controls.
- Corrected misleading invalid-deadline messages during
  network disconnection and verified the updated UI.

### Approval Expiration and Audit Verification

Test scenario: oven, December 10, 2026.

Two Level 2 requests were allowed to expire without approval.

1. Dryer shutdown:
   - Approval ID: ba4f3178d8
   - Final mock device state: power = true
   - Audit records: 403, 405, 406

2. Cooktop preheating:
   - Approval ID: 0a306fc9b7
   - Final mock device state: power = false
   - Audit records: 404, 407, 408

Both requests recorded approval.proposed, approval.expired,
and action.blocked events.

No action.executed event associated with either approval ID
was found in the inspected audit records.

The pending approval queue was empty after expiration.
The approval panel disappeared and the quiet period was shown.

Result: PASS. Both mock devices retained their original
power states without user authorization.

### Verification Scope and Limitations

- All manual device tests used the local mock backend.
- Real appliances and AWS deployment were not tested.
- Mobile verification used browser emulation rather than
  physical smartphones.
- Detailed horizontal overflow checks remain outstanding.
- The expanded panel may require internal scrolling when
  multiple approval requests are present.
- Existing keyboard accessibility behavior was retained
  and covered by automated tests. Additional manual keyboard
  testing was deferred in favor of mobile usability.
- Screen reader testing was not performed.
- Exact near-expiration submission races and actual browser
  request timeouts were not manually verified.
- Automatic expansion for newly arriving requests was
  verified through automated tests.
- Remote CI execution was not verified.

## Network Reconnection and Approval Edge-Case Verification

Date: 2026-12-11

### Implementation

- Prevented refresh API requests while the browser is offline.
- Rejected refresh responses received during offline periods.
- Invalidated previous approval status and outstanding refresh
  sequences when the browser reconnects.
- Required a fresh, valid server response before restoring
  approval eligibility.
- Preserved uncertain approval locks across network transitions.

### Automated Regression Tests

Added 10 JavaScript regression tests:

- 6 network transition and reconnection safety tests.
- 3 approval deadline boundary tests.
- 1 approval timeout integration test.

The first three network regression tests reproduced the
identified issues before the implementation changes.
All tests passed after the fixes.

### Manual Mock Browser Verification

- Confirmed approval requests appear during normal connectivity.
- Confirmed approval controls are disabled while offline.
- Confirmed the collapsed approval panel remains collapsed
  during disconnection and reconnection.
- Confirmed the approval panel disappears after processing
  the approval and decline requests following reconnection.

### Mobile Layout Verification

- Checked responsive layouts at 320px and 390px widths.
- No document-level horizontal overflow was measured.
- No approval panel horizontal overflow was measured at 320px.
- Visual viewport scaling affected the 390px display.
- Experimental CSS changes were reverted because their
  benefits could not be reliably verified.

### Final Local Regression Results

- Python: 518/518 passed (179.321 seconds).
- JavaScript: 134/134 passed (464.0626 milliseconds).
- Total: 652/652 passed.
- Failures: 0.

### Verification Limitations

- Manual verification used the local mock device backend.
- Physical appliances and AWS deployment were not tested.
- Remote GitHub Actions execution was not verified.
- Physical smartphone testing remains outstanding.
- The timeout integration test used simulated timers.
- Client-side request abortion does not guarantee cancellation
  of an operation already started by the server.
- Device state and audit records were not independently
  rechecked during the final reconnection browser test.

## Final Approval Integration and Reload Safety Verification

Date: 2026-12-11

### Implementation

- Added stateful mock-device integration tests for Level 2 approvals.
- Verified device and sensor consistency after approval.
- Verified device safety after rejection and expiration.
- Verified approval isolation across engine recreation.
- Verified concurrent confirmation and conflicting decisions.
- Added same-tab approval lock persistence using sessionStorage.
- Restored interrupted approval requests as uncertain after reload.
- Verified lock retention and removal during server recovery.
- Added a requirements traceability matrix.
- Added Hub approval usage and troubleshooting documentation.

### Newly Added Automated Tests

| Category | Added tests | Result |
|---|---:|---|
| Stateful mock-device execution | 3 | PASS |
| Rejection and expiration | 3 | PASS |
| Engine recreation | 2 | PASS |
| Concurrent approval decisions | 2 | PASS |
| Approval lock persistence and restoration | 7 | PASS |
| Restored locks during server recovery | 3 | PASS |
| Total | 20 | PASS |

### Final Local Regression Results

| Test suite | Passed | Failed | Duration |
|---|---:|---:|---|
| Python unit and integration tests | 528 | 0 | 121.927 s |
| JavaScript approval UI tests | 144 | 0 | 325.7578 ms |
| Total | 672 | 0 | - |

Commands:

- python -m unittest discover -s tests -v
- node --test tests/test_approval_ui.cjs

All 672 local automated tests passed.

### Related Documentation

- APPROVAL_TRACEABILITY.md: requirements and verification matrix.
- APP.md: Hub approval usage, troubleshooting and recovery.

### Verification Scope and Limitations

- Device integration tests use MockAdapter, not physical appliances.
- Engine recreation is not a complete server process restart.
- Concurrent decisions are simulated using Python threads.
- Reload behavior is verified using JavaScript VM tests.
- Actual browser reload behavior was not manually verified
  during this final enhancement.
- Same-tab lock persistence depends on sessionStorage availability.
- Cross-tab persistence is not guaranteed.
- Server-side approval validation remains the authoritative
  safety mechanism.
- AWS deployment and remote CI execution were not verified
  during this final enhancement.
- Passing automated tests does not establish the absence
  of all possible defects.
