from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Comma-separated list of tokens callers must present (Authorization: Bearer <token>).
    access_tokens: str = ""

    # Cloudflare account that owns every zone, and the master token used to manage it.
    cf_account_id: str = ""
    cf_api_token: str = ""
    cf_api_base: str = "https://api.cloudflare.com/client/v4"
    cf_timeout: float = 30.0

    # Permission groups granted to each per-user token (names or 32-char ids, comma-separated).
    cf_token_permissions: str = "Zone Read,DNS Read,DNS Write"
    cf_token_name_prefix: str = "kylin"

    database_path: str = "data/kylin.db"

    # When a zone already exists in the account but is not bound to any user, bind it instead of failing.
    allow_adopt_existing_zone: bool = False
    # Delete the Cloudflare zone when a user removes a domain (otherwise only unbind it).
    delete_zone_on_remove: bool = True

    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "info"

    @property
    def access_token_list(self) -> list[str]:
        return [t.strip() for t in self.access_tokens.split(",") if t.strip()]

    @property
    def token_permission_list(self) -> list[str]:
        return [p.strip() for p in self.cf_token_permissions.split(",") if p.strip()]
