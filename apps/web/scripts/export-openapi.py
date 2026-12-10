import json

from app.core.config import Settings

Settings.model_config["env_file"] = None

from app.main import app  # noqa: E402

print(json.dumps(app.openapi()))
