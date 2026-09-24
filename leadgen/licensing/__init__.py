"""LeadGen licensing client (Milestone L). No UI, no Qt. See docs/LICENSING.md and docs/LICENSE_API.md.

Typical use::

    from leadgen.licensing import guard
    guard.require_license()          # at startup; raises LicenseError with a plain-language message
    if guard.feature_enabled("scheduler"): ...
"""
from .errors import LicenseError, message_for  # noqa: F401
