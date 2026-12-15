#!/usr/bin/python3

"""
Predefined User Agent Strings
~~~~~~~~~~~~~~~~~~~~~
Smart, Asynchronous Link Tester with Database backend (SALTED)
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

# Predefined user agent strings to help avoid basic bot detection.
# REFRESH PERIODICALLY: a years-old browser version is itself a bot signal.
# Last refreshed: 2026-12 (Chrome 159, Edge 159, Firefox 162) and 2026-09
# (Safari 27).
# Safari has reported macOS as 10_15_7 since Safari 15, whatever the real
# macOS version, so that part of the string stays fixed.
USER_AGENTS = {
    'chrome': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
    'firefox': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) Gecko/20100101 Firefox/162.0',
    'edge': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0',
    'safari': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.0 Safari/605.1.15',
    'chrome-mac': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
    'chrome-linux': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
}


def get_user_agent(preset: str) -> str:
    """
    Get a predefined user agent string by preset name.

    Args:
        preset: Name of the preset (e.g., 'chrome', 'firefox', 'edge', 'safari')

    Returns:
        User agent string for the specified preset

    Raises:
        ValueError: If preset name is not recognized
    """
    if preset.lower() not in USER_AGENTS:
        available = ', '.join(USER_AGENTS.keys())
        raise ValueError(
            f"Unknown user agent preset: '{preset}'. "
            f"Available presets: {available}"
        )
    return USER_AGENTS[preset.lower()]


def resolve_user_agent(value: str) -> str:
    """
    Translate a user_agent setting into the string to send.

    Used for the command line and the config file alike, so that both accept
    the same values.

    Args:
        value: Name of a preset (e.g., 'chrome') or a custom user agent string

    Returns:
        The preset's user agent string, or the value unchanged if it is not
        the name of a preset
    """
    return USER_AGENTS.get(value.lower(), value)


def list_presets() -> list:
    """
    Get a list of available user agent preset names.

    Returns:
        List of preset names
    """
    return list(USER_AGENTS.keys())
