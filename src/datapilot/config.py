from functools import lru_cache
from typing import Literal

import httpx
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DATAPILOT_",
        extra="forbid",
    )

    app_name: str = "DataPilot API"
    environment: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_url: SecretStr | None = None
    model_url: str | None = None
    model_name: str | None = None
    model_api_key: SecretStr | None = None
    ark_api_key: SecretStr | None = None
    ark_model: str = Field(default="", pattern=r"^(?:doubao-seed-[a-z0-9.-]+|ep-[a-z0-9-]+)?$")

    query_max_rows: int = Field(default=200, ge=1, le=1000)
    query_timeout_seconds: int = Field(default=10, ge=1, le=60)

    @field_validator("ark_model", mode="before")
    @classmethod
    def normalize_ark_model(cls, value):
        aliases = {
            "doubao-seed-2.1-lite": "doubao-seed-2-1-lite-260915",
            "doubao-seed-2.0-lite": "doubao-seed-2-0-lite-260428",
        }
        return (
            aliases.get(value.strip().lower(), value.strip()) if isinstance(value, str) else value
        )

    @field_validator("model_url")
    @classmethod
    def expand_bailian_base_url(cls, value: str | None) -> str | None:
        if not value:
            return value
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            return value
        if url.host.endswith(".aliyuncs.com") and url.path.rstrip("/") == "/compatible-mode/v1":
            return str(url.copy_with(path="/compatible-mode/v1/chat/completions"))
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


MODELS = {
    "qwen": "qwen-plus",
    "deepseek": "deepseek-v4.1-flash",
    "doubao": "doubao-seed-2-0-lite-260428",
}


def provider_settings(settings: Settings, provider: str) -> Settings:
    if provider == "doubao":
        if not settings.ark_api_key or not settings.ark_api_key.get_secret_value().strip():
            raise ValueError("豆包需要本地 DATAPILOT_ARK_API_KEY")
        return settings.model_copy(
            update={
                "model_url": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
                "model_api_key": settings.ark_api_key,
                "model_name": settings.ark_model or MODELS[provider],
            }
        )
    try:
        host = httpx.URL(settings.model_url or "").host
    except httpx.InvalidURL as exc:
        raise ValueError("百炼地址格式错误") from exc
    if host != "dashscope.aliyuncs.com" and not host.endswith(".cn-beijing.maas.aliyuncs.com"):
        raise ValueError("千问和 DeepSeek 使用百炼北京地址与同地域密钥")
    return settings.model_copy(update={"model_name": MODELS[provider]})
