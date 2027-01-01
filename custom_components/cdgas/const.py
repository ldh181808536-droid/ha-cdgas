"""成都燃气集成常量。"""

DOMAIN = "cdgas"
NAME = "成都燃气"
PLATFORMS = ["sensor", "binary_sensor", "button"]

CONF_MOBILE = "mobile"
CONF_PASSWORD = "password"
CONF_AUTH_TYPE = "auth_type"
CONF_TOKEN = "token"
CONF_DOMAIN_ID = "domain_id"

AUTH_PASSWORD = "password"
AUTH_SMS = "sms"

DEFAULT_SCAN_INTERVAL_MINUTES = 720
IDLE_SCAN_INTERVAL_MINUTES = (660, 780)  # 11～13 小时随机，约 12 小时一次