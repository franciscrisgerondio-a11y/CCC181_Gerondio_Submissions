import re
import secrets
import string

CODE_LENGTH = 8
CODE_PATTERN = re.compile(rf"[A-Za-z0-9]{{{CODE_LENGTH}}}")
ALPHABET = string.ascii_uppercase + string.ascii_lowercase + string.digits


def new_code():
    """Return an 8 character code made of letters (upper and lower case) and numbers.
    Every code has at least one uppercase letter, one lowercase letter and one digit."""
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        if (any(c.isupper() for c in code) and any(c.islower() for c in code)
                and any(c.isdigit() for c in code)):
            return code


def looks_like_code(value):
    return bool(CODE_PATTERN.fullmatch(value or ""))
