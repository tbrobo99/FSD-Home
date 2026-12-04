# Documentation index

This page separates presentation-ready material from milestone and historical material. It does
not infer a final submission from a filename or modification date.

## Presentation-ready references

| Material | Location | Notes |
|---|---|---|
| Project overview | [`../README.md`](../README.md) | Main entry point and current feature description |
| Team | [`../README.md#team`](../README.md#team) | Four members and contact details |
| Architecture | [`figures/architecture-v5.png`](figures/architecture-v5.png) | Current deployment and component architecture shown in the README |
| Architecture source | [`figures/src/architecture-v5.html`](figures/src/architecture-v5.html) | Source for regenerating the current diagram |
| Report architecture | [`figures/architecture-v4.png`](figures/architecture-v4.png) | Detailed five-layer diagram with data formats, used by the report source |
| Report architecture source | [`figures/src/architecture-v4.html`](figures/src/architecture-v4.html) | Source for regenerating the report diagram |
| Demo | [Hosted Hub](https://fsd-home-demo.duckdns.org/hub/#home) and [`../README.md#fsd-demo-scenarios`](../README.md#fsd-demo-scenarios) | Verify the hosted endpoint immediately before presenting |
| Core code | [`../app/`](../app/) | Server, agent, policy, budget, audit, UI, and device adapters |
| Configuration example | [`../config.example.json`](../config.example.json) | Example only; the private runtime `config.json` stays at the project root |
| Run and deployment | [`../README.md#links`](../README.md#links), [`DEPLOY.md`](DEPLOY.md), [`APP.md`](APP.md) | Run locally is one row in the README Links table; deployment and app notes are optional |
| Tests | [`../README.md#verification`](../README.md#verification), [`TEST_PLAN.md`](TEST_PLAN.md), [`../tests/`](../tests/) | Unit suite, evaluation, and historical test plan |
| Evaluation | [`eval/week.md`](eval/week.md), [`eval/week.svg`](eval/week.svg), [`eval/week.json`](eval/week.json) | Reproducible simulated-week outputs |

## Report and slides status

| Material | Status |
|---|---|
| Latest report source | [`project_specifications_final.tex`](project_specifications_final.tex) is present and referenced by the README |
| Latest compiled report PDF | **Missing from the repository**; do not substitute the Phase 2 PDF without team confirmation |
| Presentation slide deck | **Missing from the repository**; no `.ppt`, `.pptx`, or final slide PDF is tracked |
| Phase 2 report | [`archive/phase2/Phase 2 Project_C&D.pdf`](<archive/phase2/Phase 2 Project_C&D.pdf>) is retained and explicitly labelled as Phase 2 |

## Reference and historical material

- Optional Android packaging is grouped under [`../mobile/`](../mobile/); the hosted demo does not use it.
- [`archive/phase2/SPECIFICATION.md`](archive/phase2/SPECIFICATION.md) and
  [`archive/phase2/DECISION-ENGINE-SPEC.md`](archive/phase2/DECISION-ENGINE-SPEC.md)
  describe the Phase 2 specification and decision subsystem.
- [`archive/phase2/tex/part-a.tex`](archive/phase2/tex/part-a.tex) and
  [`archive/phase2/tex/part-b.tex`](archive/phase2/tex/part-b.tex) are earlier report sources.
- [`archive/phase2/tex/project_specifications.tex`](archive/phase2/tex/project_specifications.tex) is an earlier specification source.
- [`archive/phase2/DEMO.md`](archive/phase2/DEMO.md) is an older three-minute script for an earlier UI and scheduler-focused
  demo. Keep it for history; use the current README scenarios for the December presentation.
- Current `v5-` screenshots remain under [`figures/`](figures/) because the latest report source
  refers to them. Unreferenced v3/v4 screenshots and earlier team-slide exports are retained under
  [`archive/`](archive/) for traceability. Phase 2 documents and old visual exports are grouped
  under [`archive/phase2/`](archive/phase2/); nothing was deleted solely because it looked old.

## Before presenting

1. Add the team-approved final report PDF and slide deck, then link both from the root README.
2. Open every presentation link from GitHub, not only from a local clone.
3. Verify the hosted demo and keep the README's offline run ready as a fallback.
4. Run the unit suite and intent evaluation from a clean checkout.
5. Confirm the professor's required naming and submission format; no format is assumed here.
