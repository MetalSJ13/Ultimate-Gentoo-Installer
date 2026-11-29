import sys

if sys.version_info < (3, 11):
    sys.exit("Ultimate Gentoo Installer needs Python 3.11 or newer.")

from .cli import main  # noqa: E402

raise SystemExit(main())
