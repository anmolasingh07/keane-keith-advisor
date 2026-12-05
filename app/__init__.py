"""app/ holds the Larkhall Advisor (see app/README.md).

The repository root also has app.py (the Close workspace), which `import app` would otherwise no longer
reach. Re-export its names so `from app import Handler, Workspace, ...` keeps working; `python app.py`
still runs the Close workspace and `python -m app` runs the Advisor.
"""
import importlib.util as _util
from pathlib import Path as _Path

_spec = _util.spec_from_file_location("_close_app", _Path(__file__).resolve().parents[1] / "app.py")
_close_app = _util.module_from_spec(_spec)
_spec.loader.exec_module(_close_app)
globals().update({k: v for k, v in vars(_close_app).items() if not k.startswith("__")})
