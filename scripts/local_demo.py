"""Disposable loopback API for an independent developer. No model, no persistent data."""
import os
from pathlib import Path
import secrets
import sys
import tempfile

def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "backend"))
    with tempfile.TemporaryDirectory(prefix="lumora-demo-") as temp:
        old = Path.cwd()
        try:
            os.chdir(temp)
            for name in list(os.environ):
                if name.upper().startswith("LUMORA_"):
                    del os.environ[name]
            os.environ.update(
                LUMORA_DATA_DIR=temp, LUMORA_BACKUP_DIR=str(Path(temp)/"backups"),
                LUMORA_WRITE_TOKEN=secrets.token_urlsafe(32), LUMORA_READ_TOKEN=secrets.token_urlsafe(32),
                LUMORA_SCHEDULER_ENABLED="false", LUMORA_AI_ENABLED="false",
                LUMORA_CLASSIFIER_ENABLED="false", LUMORA_PLANNER_ENABLED="false",
                LUMORA_APNS_ENABLED="false",
            )
            import uvicorn
            from app.main import create_app
            print("Local demo write token",os.environ["LUMORA_WRITE_TOKEN"],flush=True)
            uvicorn.run(create_app(),host="127.0.0.1",port=18021,access_log=False)
        finally:
            os.chdir(old)

if __name__ == "__main__":
    main()
