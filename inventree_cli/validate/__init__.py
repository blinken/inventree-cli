"""Validation rules as pure functions over already-fetched objects.

No network access here: every function takes plain dicts or strings and
raises CliError with a message naming the rule, so the rules can be unit
tested offline (tests/test_validate.py). The modules follow the nouns;
every name is importable from here.
"""

from .. import CliError  # noqa: F401 - importable from here, as the checks are
from .build import *  # noqa: F403
from .common import *  # noqa: F403
from .company import *  # noqa: F403
from .parts import *  # noqa: F403
from .po import *  # noqa: F403
from .ro import *  # noqa: F403
from .so import *  # noqa: F403
from .stock import *  # noqa: F403
from .to import *  # noqa: F403
