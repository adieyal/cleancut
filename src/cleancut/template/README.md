# starter_app

Built from the cleancut starter. Replace the reservations module with your first real one.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
git init && pre-commit install
python -m starter_app.delivery.cli 5 2      # Remaining units: 3
python -m unittest discover -s tests -v
pre-commit run --all-files                  # the cleancut check
```

Rules: `cleancut standard`, or `cleancut explain CA013` for one rule.
