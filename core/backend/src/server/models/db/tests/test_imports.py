"""
Plain-import smoke tests.

These guard against a class of bug that is invisible to normal unit tests
(which typically mock the DB session instead of really importing the model
layer) and to code review: a model class that is defined in a submodule of
`src.server.models.db` but never re-exported from `models/db/__init__.py`.
If that happens, every module that imports the aliased `...DBModel` name
directly from the package (e.g. `from src.server.models.db import
IncidentAlertDBModel`) fails at import time -- which, transitively, can take
down the entire application (both the FastAPI app and the RQ workers) since
`server/web.py` and `triage/triage_job.py` are both on that import path.
"""


def test_models_db_package_imports():
    """All DB model re-exports in `models/db/__init__.py` must resolve."""
    import src.server.models.db  # noqa: F401


def test_web_app_imports():
    """The FastAPI app module (and every router it registers) must import."""
    import src.server.web  # noqa: F401


def test_triage_job_imports():
    """The core alert-triage pipeline must import independently of the app."""
    import src.triage.triage_job  # noqa: F401


def test_incident_intelligence_service_imports():
    import src.server.services.incident_intelligence  # noqa: F401


def test_runbook_generation_service_imports():
    import src.server.services.runbook_generation  # noqa: F401


def test_incidents_router_imports():
    import src.server.apis_v1.incidents  # noqa: F401


def test_runbook_proposals_router_imports():
    import src.server.apis_v1.runbook_proposals  # noqa: F401


def test_group_triage_job_imports():
    import src.server.async_workers.group_triage_job  # noqa: F401
