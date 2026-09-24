import os

__version__ = "0.1.0"

# PRIVACY: Selenium Manager (the tool Selenium uses to find/download chromedriver) sends anonymous usage statistics
# to plausible.io by default. LeadGen promises no analytics, so switch that off for every entry point.
# (docs/PRIVACY.md, item 3; enforced by tests/test_privacy_audit.py)
os.environ.setdefault("SE_AVOID_STATS", "true")
