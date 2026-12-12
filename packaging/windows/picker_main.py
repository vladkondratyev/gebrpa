"""GebRPA Picker.exe — выбор элементов на своём компьютере. Адрес сервера можно передать аргументом."""
import sys


def selftest() -> int:
    """Проверка сборки в CI: все части на месте, экран и дерево элементов читаются."""
    import cv2  # noqa: F401
    import tkinter

    from PIL import ImageTk  # noqa: F401
    from pywinauto.uia_defines import IUIA

    IUIA()
    tkinter.Tk().destroy()
    from rpa_robot.picker import Scene

    scene = Scene.capture()
    return 0 if scene.img.width > 0 and scene.wins else 3


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    from rpa_robot.picker import window

    sys.exit(window(sys.argv[1] if len(sys.argv) > 1 else ""))
