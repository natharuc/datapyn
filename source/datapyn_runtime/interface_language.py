"""Report the reused application messages in the language of the interface."""

from __future__ import annotations

LOCALES = frozenset({"pt-BR", "en-US"})
# Same default as desktop/src/preferences.ts.
DEFAULT_LOCALE = "pt-BR"


def use_interface_language(locale=None):
    """Select the language of ``src.language`` in the current process.

    The preference lives in the interface, and the supervisor, each kernel and
    each background task own a separate copy of the messages. Requests that can
    report one therefore carry the current locale. Without a supported locale,
    as in internal jobs, the last language used by the process is kept.
    """
    from src.language import S

    if locale not in LOCALES:
        if S.is_initialized:
            return S.language_code
        locale = DEFAULT_LOCALE
    if not S.is_initialized or S.language_code != locale:
        S.init(locale)
    return locale
