"""Generate the secrets for the hosted deployment (Render + Vercel + Azure SQL) into git-ignored files.

    cd server && uv run python ../tools/gen_deploy_env.py

Writes:
    deploy/render.env        paste into Render -> service -> Environment -> "Add from .env", then fill the <...> values
    deploy/agent.cloud.env   lets your LOCAL agent forward to the hosted server:
                             cd agent; $env:AGENT_ENV_FILE="../deploy/agent.cloud.env"; uv run uvicorn agent.main:create_app --factory --port 8100

Never overwrites existing files (re-running would invalidate the agent token, push subscriptions and logins).
Separate keys from local development on purpose: a leaked dev .env does not open the hosted system.
"""

import secrets
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dev_setup import vapid_keypair  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deploy"


def demo_password() -> str:
    """Readable but strong: shared with interviewers by email, never committed."""
    alphabet = string.ascii_letters + string.digits
    return "Fe-" + "".join(secrets.choice(alphabet) for _ in range(10)) + "!7"


def write(path: Path, content: str) -> None:
    if path.exists():
        print(f"keep     {path.relative_to(ROOT)} (delete it to regenerate)")
        return
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"wrote    {path.relative_to(ROOT)}")


def main() -> None:
    agent_token = secrets.token_urlsafe(32)
    public, private = vapid_keypair()

    write(OUT / "render.env", f"""DB_HOST=<your-server>.database.windows.net
DB_NAME=<your-database-name>
DB_USER=<your-sql-admin-login>
DB_PASSWORD=<your-sql-admin-password>
JWT_SECRET={secrets.token_urlsafe(48)}
AGENT_TOKEN={agent_token}
VAPID_PUBLIC_KEY={public}
VAPID_PRIVATE_KEY={private}
CORS_ORIGINS=["https://<your-app>.vercel.app"]
DEMO_PASSWORD_DISPATCHER={demo_password()}
DEMO_PASSWORD_TECHNICIAN={demo_password()}
""")

    write(OUT / "agent.cloud.env", f"""SERVER_URL=https://<your-service>.onrender.com
AGENT_TOKEN={agent_token}
OUTBOX_PATH=outbox.cloud.sqlite3
SOURCES_FILE=sources.json
REQUEST_TIMEOUT_SECONDS=60
""")


if __name__ == "__main__":
    main()
