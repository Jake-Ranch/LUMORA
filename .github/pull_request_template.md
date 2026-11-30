## What does this PR do?

<!-- One paragraph. Link the issue: Closes #123 -->

## Type

- [ ] Bug fix
- [ ] New feature (host / pi / firmware / hardware / docs)
- [ ] Protocol change (backward compatible?)
- [ ] Documentation / translation
- [ ] Refactor / CI

## How was it tested?

<!-- Commands you ran, hardware you used, before/after numbers. -->

```bash
python -m ruff check host pi
python -m pytest -q host/tests pi/tests
```

- [ ] Tested on real hardware (which panels / rpm?)
- [ ] Only tested on PC (no device)

## Checklist

- [ ] New behaviour has a test or documentation update
- [ ] No credentials, private IPs, personal paths or third-party assets added
- [ ] If the protocol changed: `docs/protocol.md` + all three implementations updated
- [ ] If hardware changed: STEP + STL included, `hardware/cad/README.md` updated
- [ ] Commit messages are readable

## Screenshots / video (optional)

<!-- A picture of the panel actually showing it is worth a thousand words. -->
