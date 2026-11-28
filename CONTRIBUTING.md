# Contributing

Issues and pull requests are welcome.

## Set up
```bash
git clone https://github.com/bmaged23/MemTrellis && cd MemTrellis
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev,server]'
```

## Before a pull request
```bash
pytest
ruff check .
mypy src --python-version 3.10 --ignore-missing-imports
python tools/check_licenses.py
python tools/make_diagrams.py --check
```

## Principles
- The core keeps **no required dependencies**; anything extra is an optional extra.
- Tests run offline. Never commit keys, personal data or downloaded datasets.
- Add a test for every fix.
- State only what was measured; put raw results in `evaluation/results/`.
