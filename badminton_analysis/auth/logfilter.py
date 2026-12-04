"""Keep live sign-in tokens out of the server log.

The werkzeug access log prints the request line, and ``GET /auth/verify?t=<token>`` carries a token that is
valid for 15 minutes. ``RedactTokenFilter`` replaces the value of a ``t`` query parameter with ``[redacted]``.
"""
import logging
import re

_TOKEN = re.compile(r'([?&]t=)[^&\s"\']+')


def redact(text):
    return _TOKEN.sub(r'\1[redacted]', text)


class RedactTokenFilter(logging.Filter):
    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        return True


def install(logger_name='werkzeug'):
    """Add the filter once to the logger that writes the access log."""
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, RedactTokenFilter) for f in logger.filters):
        logger.addFilter(RedactTokenFilter())
