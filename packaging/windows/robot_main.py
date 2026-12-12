"""gebrpa-robot.exe — то же, что python -m rpa_robot."""
import sys

from rpa_robot.__main__ import main

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # журнал по-русски, даже если вывод перенаправлен в файл на нерусской Windows
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
