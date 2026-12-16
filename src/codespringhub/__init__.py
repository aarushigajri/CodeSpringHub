"""CodeSpringHub v2: connects Claude to CSHL knowledge, people's data and BSR's pipelines.

Layers (decision B3):
    tools/     what Claude sees: names, inputs, descriptions, reply wording
    services/  the real work: knowledge, data, csp, storage, portal
    core/      shared basics: config, identity, reply envelope, errors, IDs, logging
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("codespringhub")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0"
