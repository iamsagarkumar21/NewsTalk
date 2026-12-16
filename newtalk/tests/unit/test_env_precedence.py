import subprocess
import sys


def test_process_env_wins_over_dotenv_for_database_url():
    code = "from newtalk.config import settings; print(settings.DATABASE_URL)"
    env = {
        "DATABASE_URL": "sqlite:////tmp/newzring_env_precedence.db",
        "PATH": "/usr/bin:/bin",
    }
    out = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "sqlite:////tmp/newzring_env_precedence.db"
