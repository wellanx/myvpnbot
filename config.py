"""настройки бота, всё тянется из .env. сначала скопируй туда .env.example"""
import json
import os

from dotenv import load_dotenv

load_dotenv()


def _get_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


# телега
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
# юзернейм админа для кнопки связи, без @ если что
ADMIN_CONTACT_USERNAME = os.getenv("ADMIN_CONTACT_USERNAME", "").lstrip("@")

# оплата. можно вообще не заполнять
# если токена нет то юзер тыкает "я оплатил", а админ уже подтверждает руками
PROVIDER_TOKEN = os.getenv("PROVIDER_TOKEN", "")
CURRENCY = os.getenv("CURRENCY", "RUB")

# панель 3x-ui
XUI_BASE_URL = os.getenv("XUI_BASE_URL", "http://127.0.0.1:2053")  # в конце / не надо
XUI_WEB_BASE_PATH = os.getenv("XUI_WEB_BASE_PATH", "")  # сюда webBasePath типа /abc123, если он есть
XUI_USERNAME = os.getenv("XUI_USERNAME", "admin")
XUI_PASSWORD = os.getenv("XUI_PASSWORD", "admin")
XUI_INBOUND_ID = int(os.getenv("XUI_INBOUND_ID", "1"))

# это то что в итоге пойдёт в ссылку клиенту
# из панели не всегда нормально всё прилетает, особенно reality, поэтому руками
XUI_PUBLIC_HOST = os.getenv("XUI_PUBLIC_HOST", "example.com")
XUI_PUBLIC_PORT = os.getenv("XUI_PUBLIC_PORT", "443")

# тарифы всякие
# пробник
TRIAL_DAYS = int(os.getenv("TRIAL_DAYS", "3"))
TRIAL_GB = int(os.getenv("TRIAL_GB", "5"))

# платные планы. price тут в копейках/центах, не в рублях
PLANS = json.loads(os.getenv("PLANS_JSON", json.dumps([
    {"id": "1m", "title": "1 месяц", "days": 30, "gb": 50, "price": 15000},
    {"id": "3m", "title": "3 месяца", "days": 90, "gb": 150, "price": 40000},
    {"id": "12m", "title": "12 месяцев", "days": 365, "gb": 600, "price": 140000},
])))

DB_PATH = os.getenv("DB_PATH", "bot.db")

# раз в сколько секунд смотреть протухшие ключи
EXPIRY_CHECK_INTERVAL = int(os.getenv("EXPIRY_CHECK_INTERVAL", "3600"))

# за сколько часов напомнить что пора платить
REMINDER_HOURS_BEFORE = int(os.getenv("REMINDER_HOURS_BEFORE", "24"))
