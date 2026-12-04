"""SAP Gateway OData access (read-only), configured entirely from environment variables."""

from .client import ODataClient, ODataError
from .config import ODataConfig
from .reader import ODataSAPReader

__all__ = ["ODataClient", "ODataConfig", "ODataError", "ODataSAPReader"]
