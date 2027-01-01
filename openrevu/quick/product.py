"""What the app is called and where its releases are. No imports from Qt: the release script reads this too."""
import re
import sys

NAME = "OpenRevu"
REPOSITORY = "JordanCieslinski/openrevu"
BUNDLE = "org.openrevu.OpenRevu.quick"
TAG_PREFIX = "openrevu-app-v"                                  # "v1.0.0" is a release of the classic application
TAG = re.compile(re.escape(TAG_PREFIX) + r"(\d+)\.(\d+)\.(\d+)")
FILES = {"darwin": "OpenRevu-Mac.zip", "win32": "OpenRevu-Windows.zip"}
FILE = FILES.get(sys.platform, "")
SOURCE = f"https://github.com/{REPOSITORY}"
ORIGINAL = "https://github.com/vineetpadia/openrevu"
