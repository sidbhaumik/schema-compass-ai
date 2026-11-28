# Contributing

Thanks for helping improve Schema Compass.

## Development setup

```bash
git clone https://github.com/sidbhaumik/schema-compass-ai.git
cd schema-compass-ai
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -c requirements.lock
python -m unittest discover -s tests -v
python -m schema_compass.cli serve
```

## Making a change

1. Open an issue first for anything larger than a small fix, so we can agree on the approach.
2. Keep pull requests focused, and add or update tests in `tests/`.
3. If you change matching behavior, run the accuracy check on every sample (`tests/test_samples.py` does this) and mention any change in the pull request.
4. If you change dependencies, update `requirements.txt` and regenerate `requirements.lock` with the command at the top of that file.
5. Update `README.md` and `CHANGELOG.md` (under "Unreleased") when behavior users can see changes.

## Sample data

Samples must be fictional. Don't add real company names, people, or data records. Metadata only.

## Security

Report vulnerabilities privately. See [SECURITY.md](SECURITY.md).
