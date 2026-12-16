"""Lightweight, deterministic User-Agent parser for click analytics."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ParsedUserAgent:
    """Extracted device type, browser family, and OS family."""

    device_type: str
    browser: str
    os: str


_BOT_TOKENS = (
    "bot",
    "crawler",
    "spider",
    "curl/",
    "wget/",
    "python-requests",
    "httpx",
    "postman",
    "go-http-client",
)


def parse_user_agent(user_agent: str | None) -> ParsedUserAgent:
    """Classify device_type, browser, and OS from a raw User-Agent header."""
    if not user_agent or not user_agent.strip():
        return ParsedUserAgent(device_type="unknown", browser="unknown", os="unknown")

    ua = user_agent.lower()

    if any(token in ua for token in _BOT_TOKENS):
        device_type = "bot"
    elif "ipad" in ua or "tablet" in ua or ("android" in ua and "mobile" not in ua):
        device_type = "tablet"
    elif "mobi" in ua or "iphone" in ua or "ipod" in ua or ("android" in ua and "mobile" in ua):
        device_type = "mobile"
    elif any(tok in ua for tok in ("windows", "macintosh", "x11", "linux", "cros")):
        device_type = "desktop"
    else:
        device_type = "unknown"

    if "edg/" in ua or "edge/" in ua:
        browser = "Edge"
    elif "opr/" in ua or "opera" in ua:
        browser = "Opera"
    elif "firefox/" in ua or "fxios/" in ua:
        browser = "Firefox"
    elif "chrome/" in ua or "crios/" in ua:
        browser = "Chrome"
    elif "safari/" in ua and "chrome/" not in ua:
        browser = "Safari"
    elif "curl/" in ua:
        browser = "curl"
    elif "httpx" in ua:
        browser = "httpx"
    elif device_type == "bot":
        browser = "Bot"
    else:
        browser = "unknown"

    if "iphone" in ua or "ipad" in ua or "ipod" in ua:
        os_name = "iOS"
    elif "android" in ua:
        os_name = "Android"
    elif "windows" in ua:
        os_name = "Windows"
    elif "mac os x" in ua or "macintosh" in ua:
        os_name = "macOS"
    elif "cros" in ua:
        os_name = "ChromeOS"
    elif "linux" in ua:
        os_name = "Linux"
    else:
        os_name = "unknown"

    return ParsedUserAgent(device_type=device_type, browser=browser, os=os_name)
