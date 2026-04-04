# Contributing to HireWise-AI

Thank you for your interest in contributing to HireWise-AI! We welcome contributions from the community to help make this project better.

## How to Contribute

### Reporting Bugs

If you find a bug, please open an issue on GitHub. Include as much detail as possible:
- Steps to reproduce the issue
- Expected behavior
- Actual behavior
- Screenshots or logs if applicable

### Feature Requests

We welcome feature requests! Please open an issue on GitHub and describe the feature you'd like to see. explaining why it would be valuable.

### Pull Requests

1.  **Fork the repository** and create your branch from `main`.
2.  **Clone the repository** to your local machine.
3.  **Install dependencies**:
    ```bash
    uv sync --frozen --all-extras --group dev
    source .venv/bin/activate
    ```
4.  **Make your changes**. Ensure your code follows the project's coding standards.
5.  **Run tests**:
    ```bash
    make test
    ```
6.  **Run linting**:
    ```bash
    black --check .
    flake8
    ```
7.  **Commit your changes** with clear commit messages.
8.  **Push to your fork** and submit a Pull Request.

### Repository Hygiene

- Keep current source-of-truth docs in `README.md`, `GETTING_STARTED.md`, `docs/architecture.md`,
  `docs/services.md`, and dedicated topic docs under `docs/`.
- Move historical reports and binary working artifacts into `docs/archive/` instead of leaving them
  at the repository root.
- If you touch a transitional surface, add or update an entry in `docs/deprecation_ledger.md`.

## Coding Standards

- We use `black` for code formatting.
- We use `flake8` for linting.
- We use `mypy` for static type checking.
- All new features should include tests.
- Canonical Python dependencies live in `pyproject.toml` with `uv.lock`; `requirements*.txt` are compatibility exports during the migration window.

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
