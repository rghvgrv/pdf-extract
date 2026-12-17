"""Request bodies of the API."""
from typing import List, Optional

from pydantic import BaseModel

from ui import config


class JobRequest(BaseModel):
    """The `settings` form field of POST /api/jobs."""
    engine: str = config.DEFAULT_ENGINE           # docling, mineru or both (8.5)
    mineru_tier: str = config.MINERU_DEFAULT_TIER
    preset: str = "fast"
    overrides: dict = {}
    force: bool = False
    # only with PDF_UI_TEST_HOOKS=1 (5.8 tests): block this long at the start of that step
    test_block_s: Optional[float] = None
    test_block_step: int = 4
    # only with PDF_UI_TEST_HOOKS=1: run this command instead of the MinerU binary (fake MinerU, 5.8)
    test_mineru_cmd: Optional[List[str]] = None


class RetryRequest(BaseModel):
    preset: Optional[str] = None
