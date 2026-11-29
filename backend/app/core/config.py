import os
from pathlib import Path
from pydantic_settings import BaseSettings

BACKEND_DIR = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    PROJECT_NAME: str = "Intelligent Behavior Support Dashboard"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", os.getenv("VERCEL_ENV", "production"))
    # Resolve local credentials independently of the process working directory.
    # Production still prefers GOOGLE_SERVICE_ACCOUNT_JSON in the Sheets client.
    GOOGLE_CREDENTIALS_FILE: str = str(BACKEND_DIR / "service_account.json")
    SHEET_URL: str = "https://docs.google.com/spreadsheets/d/1pMQIowYYBIk-6owcJqCNK5mA8GtssEEr6XdUq8gC9Cs/edit"
    DAILY_LOG_SHEET: str = "평가문장"
    # 그림말누리제(PW_*·평가문장) 탭은 별도 파일에 둔다(2026-11-01 분리)
    PW_SHEET_URL: str = "https://docs.google.com/spreadsheets/d/1ItIEu6UzF_IIpYJoQgp0Bmsd6ANR8BCCdK06aiTD_5c/edit"
    GEMINI_API_KEY: str = ""
    GAS_WEB_APP_URL: str = ""
    LOCAL_LLM_URL: str = "http://localhost:1234/v1"
    LOCAL_LLM_MODEL: str = "gemma-4-E4B-it-GGUF"
    AUTH_SECRET: str = os.getenv("AUTH_SECRET", "")
    AUTH_TOKEN_TTL_MINUTES: int = int(os.getenv("AUTH_TOKEN_TTL_MINUTES", "480"))
    AUTH_COOKIE_NAME: str = "pbst_session"
    SSO_SECRET: str = os.getenv("SSO_SECRET", "")
    SSO_TOKEN_TTL_SECONDS: int = int(os.getenv("SSO_TOKEN_TTL_SECONDS", "120"))
    # 개인정보 보호 단계: 2026_HYBRID_RBAC(기본, 별칭 표시) | 2027_FULL_ZERO_PII(익명코드·사유 선택·동의 필터)
    PRIVACY_MODE: str = os.getenv("PRIVACY_MODE", "2026_HYBRID_RBAC")
    
    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()
