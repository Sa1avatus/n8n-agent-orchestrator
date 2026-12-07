"""Board agent package: the package name resolves to the commands module."""

import sys

from . import commands

# shortcut: the package is the commands module itself, so a name patched on the package is the
# name the functions read; upgrade to explicit re-exports when the loop moves to its own module
# submodules (host_bridge) stay importable: the replaced package keeps the real path
commands.__path__ = __path__
sys.modules[__name__] = commands
