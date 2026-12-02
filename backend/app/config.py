from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    api_access_token: str = ""
    app_env: str = "development"
    log_buffer_size: int = 1000

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)


settings = Settings()
