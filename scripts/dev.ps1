param(
    [Parameter(Position=0)]
    [ValidateSet("up", "down", "migrate", "seed", "test", "test-unit", "test-chaos", "eval", "lint")]
    [string]$Task = "up"
)

$ErrorActionPreference = "Stop"
$Compose = "docker-compose"
$ComposeFile = "infra/docker-compose.yml"
$Python = ".venv/Scripts/python.exe"
$Pytest = ".venv/Scripts/pytest.exe"
$Alembic = ".venv/Scripts/alembic.exe"

switch ($Task) {
    "up" { & $Compose -f $ComposeFile up -d --wait }
    "down" { & $Compose -f $ComposeFile down }
    "migrate" { & $Alembic upgrade head }
    "seed" {
        & $Alembic upgrade head
        & $Python evals/seed_corpus.py --load-db
    }
    "test" { & $Pytest tests/unit tests/integration }
    "test-unit" { & $Pytest tests/unit }
    "test-chaos" { & $Pytest tests/chaos }
    "eval" { & $Python evals/run_eval.py }
    "lint" { & ".venv/Scripts/ruff.exe" check apps packages evals tests }
}
