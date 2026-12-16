"""Request bodies of the API."""
from typing import Optional

from pydantic import BaseModel

from ui import config


class JobRequest(BaseModel):
    """The `settings` form field of POST /api/jobs."""
    engine: str = config.DEFAULT_ENGINE
    preset: str = "fast"
    overrides: dict = {}
    force: bool = False
    # only with PDF_UI_TEST_HOOKS=1 (5.8 tests): block this long at the start of that step
    test_block_s: Optional[float] = None
    test_block_step: int = 4


class RetryRequest(BaseModel):
    preset: Optional[str] = None
