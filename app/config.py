import os
from dataclasses import dataclass, field
from pathlib import Path


def load_env_file(path: str = ".env") -> None:
    """Read a simple KEY=value file. Real environment variables win."""
    file = Path(path)
    if not file.exists():
        return
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _env(name: str, default: str = ""):
    return field(default_factory=lambda: os.environ.get(name, default))


@dataclass
class Settings:
    data_dir: str = _env("DATA_DIR", "data")
    demo: bool = field(default_factory=lambda: os.environ.get("DEMO", "") == "1")
    firm_password: str = _env("FIRM_PASSWORD")
    firm_name: str = _env("FIRM_NAME", "your accountant")

    wa_phone_number_id: str = _env("WA_PHONE_NUMBER_ID")
    wa_token: str = _env("WA_TOKEN")
    wa_app_secret: str = _env("WA_APP_SECRET")
    wa_verify_token: str = _env("WA_VERIFY_TOKEN")
    wa_api_version: str = _env("WA_API_VERSION", "v24.0")
    wa_base_url: str = _env("WA_BASE_URL", "https://graph.facebook.com")

    llm_base_url: str = _env("LLM_BASE_URL")
    llm_api_key: str = _env("LLM_API_KEY")
    llm_model: str = _env("LLM_MODEL")

    def check(self) -> None:
        if not self.firm_password and not self.demo:
            raise SystemExit("Set FIRM_PASSWORD, or DEMO=1 to try it locally.")
