"""Never count a developer's test run as participation."""

import os

os.environ["DO_NOT_TRACK"] = "1"
