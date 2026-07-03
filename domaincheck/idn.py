"""IDNA / punycode helpers for internationalized domain names."""

from __future__ import annotations


def to_unicode(name: str) -> str:
    """Render an IDNA/punycode name in its native script for display.

    e.g. 'xn--vermgensberatung-pwb' -> 'vermögensberatung',
         'xn--80asehdb'             -> 'онлайн'.
    Non-IDN labels pass through unchanged; undecodable labels are left as-is.
    """
    out = []
    for label in name.split("."):
        if label.startswith("xn--"):
            try:
                out.append(label[4:].encode("ascii").decode("punycode"))
            except (UnicodeError, ValueError):
                out.append(label)
        else:
            out.append(label)
    return ".".join(out)


def to_ascii(name: str) -> str:
    """Convert a possibly-Unicode name to its ASCII (punycode) form for the wire.

    e.g. 'кофе.онлайн' -> 'xn--...' labels. ASCII labels pass through unchanged.
    """
    out = []
    for label in name.split("."):
        try:
            label.encode("ascii")
            out.append(label)
        except UnicodeEncodeError:
            out.append("xn--" + label.encode("punycode").decode("ascii"))
    return ".".join(out)
