"""
White-labelling: pages never show the platform's own name.

* "Powered by <platform>" becomes "Powered by ShefLabs CTF" and links to the site itself.
* The version line under it and HTML comments that name the platform are removed.
* Any other visible "CTFd" in page text or in title/placeholder/alt/aria-label attributes reads "CTF".

This runs on the HTML the server sends, so it survives updates of the platform's own templates.
Scripts, styles, <textarea>, <pre> and <code> blocks are left alone, so code keeps working and
admins editing page content see exactly what they saved. branding.js does the same for text
that scripts add to the page later.
"""
import re

POWERED_BY = "Powered by ShefLabs CTF"

_SKIP_BLOCK = re.compile(r"(<(script|style|textarea|pre|code)\b[\s\S]*?</\2\s*>)", re.I)
_TAG = re.compile(r"(<[^>]+>)")
_WORD = re.compile(r"\bCTFd\b(?![./:_\-\w])")
_ATTR = re.compile(r'(\b(?:title|placeholder|alt|aria-label|content)\s*=\s*")([^"]*)(")', re.I)
_COMMENT = re.compile(r"<!--(?:(?!-->)[\s\S])*?\bCTFd\b[\s\S]*?-->")
_POWERED = re.compile(r"Powered by\s+CTFd", re.I)
_VERSION = re.compile(r"<br>\s*Version\s+\d+(?:\.\d+)+", re.I)
_SITE_LINK = re.compile(r'href="https?://(?:www\.)?ctfd\.io/?"', re.I)
_VENDOR_LINK = re.compile(r'href="https?://(?:[\w-]+\.)*ctfd\.io[^"]*"', re.I)


def _fix_tag(tag):
    return _ATTR.sub(lambda m: m.group(1) + _WORD.sub("CTF", m.group(2)) + m.group(3), tag)


def _fix_markup(chunk):
    out = []
    for part in _TAG.split(chunk):
        if part.startswith("<"):
            out.append(_fix_tag(part))
        else:
            out.append(_WORD.sub("CTF", part))
    return "".join(out)


def rebrand(html):
    html = _COMMENT.sub("", html)
    html = _POWERED.sub(POWERED_BY, html)
    html = _VERSION.sub("", html)
    html = _SITE_LINK.sub('href="/"', html)
    html = _VENDOR_LINK.sub('href="#" hidden data-lab-hidden', html)   # e.g. the vendor's docs icon
    pieces = _SKIP_BLOCK.split(html)
    # split() with 2 groups yields: text, block, tagname, text, block, tagname, ...
    out = []
    i = 0
    while i < len(pieces):
        out.append(_fix_markup(pieces[i]))
        if i + 1 < len(pieces):
            out.append(pieces[i + 1])   # untouched block
        i += 3
    return "".join(out)


def init_app(app):
    @app.after_request
    def _rebrand_html(response):
        try:
            if response.mimetype == "text/html" and not response.direct_passthrough:
                body = response.get_data(as_text=True)
                if "CTFd" in body or "ctfd.io" in body:
                    response.set_data(rebrand(body))
        except Exception:  # noqa: BLE001 - never break a page over branding
            pass
        return response
