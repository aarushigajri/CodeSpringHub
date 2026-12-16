"""Who is using the Hub (decision C3).

Over SSH the Hub runs as the person's own cluster account, so the Unix login of this process is
the only identity that counts. A name sent by Claude or typed in chat is never trusted.
"""

from __future__ import annotations

import os
import pwd
from functools import cache


@cache
def current_user() -> str:
    """The cluster username running this process."""
    return pwd.getpwuid(os.getuid()).pw_name


def home_dir() -> str:
    """The person's home folder, from the account database rather than $HOME."""
    return pwd.getpwuid(os.getuid()).pw_dir
