from pathlib import Path
import tomllib


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_fresh_clone_test_dependencies_include_httpx2() -> None:
    configuration = tomllib.loads(
        (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    development_dependencies = configuration["project"]["optional-dependencies"][
        "dev"
    ]

    assert any(
        dependency.startswith("httpx2>=")
        for dependency in development_dependencies
    )
