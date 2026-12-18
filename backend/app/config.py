from pydantic import Field, AliasChoices
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str
    redis_url: str = "redis://redis:6379/0"
    cors_origins: str = "http://localhost:3000"
    admin_api_key: str = "change-me"
    admin_username: str = "admin"
    admin_password: str = "pass123"
    openai_api_key: str = Field(default="", validation_alias=AliasChoices("openai_api_key", "grok_api_key", "xai_api_key"))
    openai_base_url: str = Field(default="https://api.openai.com/v1", validation_alias=AliasChoices("openai_base_url", "grok_base_url", "xai_base_url"))
    llm_model: str = Field(default="gpt-4o-mini", validation_alias=AliasChoices("llm_model", "grok_model", "xai_model"))
    elevenlabs_api_key: str = ""
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    embedding_model: str = "text-embedding-3-small"
    embedding_api_key: str = ""
    embedding_base_url: str = ""
    neo4j_uri: str = ""
    neo4j_user: str = Field(default="neo4j", validation_alias=AliasChoices("neo4j_user", "neo4j_username"))
    neo4j_password: str = "change-this-neo4j-password"

    # Abuse protection, rate limiting & spend guardrails
    max_daily_ai_spend_usd: float = 5.0
    max_turns_per_minute: int = 20
    max_login_attempts_per_minute: int = 10
    max_audio_upload_bytes: int = 10 * 1024 * 1024
    max_knowledge_upload_bytes: int = 10 * 1024 * 1024
    max_query_chars: int = 4000
    max_prompt_memories: int = 20
    max_prompt_records: int = 12

    def model_post_init(self, __context):
        # Auto-detect Grok / xAI key format (keys start with 'xai-')
        if self.openai_api_key and self.openai_api_key.strip().startswith("xai-"):
            if self.openai_base_url == "https://api.openai.com/v1":
                self.openai_base_url = "https://api.x.ai/v1"
            if self.llm_model.startswith("gpt-"):
                self.llm_model = "grok-2-latest"

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

settings = Settings()
