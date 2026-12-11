# Level 2 Approval Requirements Traceability

## Purpose

This document connects Level 2 approval requirements
to implementation and automated verification.

## Requirements and Verification Matrix

| ID | Requirement | Implementation | Verification |
|---|---|---|---|
| AR-01 | Require explicit user consent before execution | app/approval.py, app/proactive.py | test_phase2.py, test_fr456.py |
| AR-02 | Reject expired or invalid approvals | app/approval.py | test_approval_safety.py |
| AR-03 | Prevent duplicate approval execution | app/approval.py | test_approval_safety.py, test_approval_integration.py |
| AR-04 | Keep individual approval decisions independent | app/proactive.py | test_fr456.py, test_approval_integration.py |
| AR-05 | Preserve device state after rejection or expiry | app/proactive.py | test_approval_integration.py |
| AR-06 | Reject approval IDs from previous engine instances | app/approval.py | test_approval_integration.py |
| AR-07 | Display approval deadlines and safety warnings | app/web/hub/hub.js | test_approval_ui.cjs |
| AR-08 | Block decisions when server status is unavailable | app/web/hub/hub.js | test_approval_ui.cjs |
| AR-09 | Prevent unsafe resubmission after uncertain responses | app/web/hub/hub.js | test_approval_ui.cjs |
| AR-10 | Preserve approval locks across same-tab reloads | app/web/hub/hub.js | test_approval_ui.cjs |
| AR-11 | Provide visible approval result feedback | app/web/hub/hub.js | test_approval_ui.cjs |
| AR-12 | Keep approval decisions traceable through audit records | app/proactive.py | test_fr456.py |
| AR-13 | Synchronize simulated and mock device states | app/proactive.py, run.py | test_scenario_sync.py |
| AR-14 | Keep pending approvals visible and accessible | app/web/hub/index.html, hub.css, hub.js | test_approval_ui.cjs |

## Verification Scope

- Backend integration tests use stateful mock devices.
- Frontend automated tests use a JavaScript VM environment.
- Engine recreation tests do not represent a complete server restart.
- Reload protection uses sessionStorage within the same browser tab.
- Storage failures retain in-memory locks but cannot guarantee
  persistence across reloads.
- Real appliance execution, production deployment, and formal
  accessibility compliance are outside this verification scope.

## Related Documentation

- [Test Plan](TEST_PLAN.md)
- [Application Guide](APP.md)

The AR identifiers are local traceability labels introduced
for this document, not official project requirement numbers.
