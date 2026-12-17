"""Constants for the Typhur integration."""

from typing import Final

DOMAIN: Final = "typhur"
CONF_PASSWORD_MD5: Final = "password_md5"
CONF_REGION: Final = "region"
CONF_COUNTRY: Final = "country"
CONF_DEVICE_SN: Final = "device_sn"
# No message for this long: the probe values are unavailable (thermometer off or out of range)
STALE_AFTER: Final = 600  # seconds
EVENT_TARGET_REACHED: Final = "typhur_target_reached"
