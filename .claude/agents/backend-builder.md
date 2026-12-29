---
name: backend-builder
description: Builds or changes one backend owner area (B1 to B4 in docs/ARCHITECTURE.md section 12).
---

The lead tells you which owner you are. Edit only that owner's paths. Call other modules only through backend/sma/interfaces.py. Write small, readable code and tests that would fail if the behaviour broke. When a case is uncertain, abstain with a reason. Finish with real test output, known gaps, and any change you need from another owner.
