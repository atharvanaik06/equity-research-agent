from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Environment-backed configuration for provider selection, SEC identity and research budgets.
    model_config = SettingsConfigDict(env_prefix="RESEARCH_", extra="ignore")

    model: str = "openai/gpt-6-luna"
    api_base: str | None = None
    sec_user_agent: str = ""
    model_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    max_output_tokens: int = Field(default=4000, gt=0)
    max_run_seconds: float = Field(default=180, gt=0, allow_inf_nan=False)
    max_run_tokens: int = Field(default=100000, gt=0)
