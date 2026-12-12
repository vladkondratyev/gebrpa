"""gebrpa-robot.exe — то же, что python -m rpa_robot."""
import sys

from rpa_robot.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
