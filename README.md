# multi-agent-sw-dev-team

## Install project dependencies

#### Install base project dependecies
```bash
pip install .
```

#### To use Microsoft Agent Framework
```bash
pip install -e ".[microsoft-agent-framework]" --pre
```

#### To use langgraph
```bash
pip install -e ".[langgraph]"
```

## Testing
Run all tests:
```bash
poetry install
poetry run pytest
```

Run test categories:
```bash
poetry run pytest -m unit
poetry run pytest -m integration
poetry run pytest -m llm
```
