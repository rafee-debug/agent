import sys
from helioloop_device.desktop import main

if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        import tkinter as tk
        from helioloop_device.desktop import Studio

        root = tk.Tk()
        root.withdraw()
        app = Studio(root)
        app.run()
        app.future.result(timeout=120)
        app.finish()
        assert app.data is not None and len(next(iter(app.data.values()))) == 41
        root.update()
        app.close()
    else:
        main()
