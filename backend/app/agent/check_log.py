import logging

from app.models.plan import Problem

logger = logging.getLogger(__name__)


def log_check(problems: list[Problem]) -> None:
    failed = [problem.check for problem in problems if problem.severity == "error"]
    fields = {
        "errors": len(failed),
        "warnings": len(problems) - len(failed),
        "failed": ",".join(sorted(set(failed))) or "none",
    }
    logger.info("Plan checked", extra={"fields": fields})
