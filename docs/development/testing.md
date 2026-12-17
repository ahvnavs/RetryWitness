# Testing Strategy

## Current Bootstrap Tests
Run the full standard-library test suite from the repository root:

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q retrywitness tests
```

## Principles
- Use `unittest` and `sys.executable` for subprocess CLI tests.
- Never mock away behavior that should be verified through real execution.
- Add regression tests for every defect fixed.
- Keep simulated evidence (`Engine`) and real local experiment evidence (`Lab`) strictly separated.
