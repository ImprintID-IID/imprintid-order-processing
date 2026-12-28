"""Vendor modules. To add a vendor, write one module and list it here."""

from .base import VendorWorkflow
from .china import ChinaWorkflow
from .iid import IidWorkflow
from .mango import MangoWorkflow
from .uspp import UsppWorkflow
from .xbrands import XbrandsWorkflow

WORKFLOWS: dict[str, VendorWorkflow] = {
    w.key: w for w in (IidWorkflow(), UsppWorkflow(), XbrandsWorkflow(), ChinaWorkflow(), MangoWorkflow())
}

__all__ = ["WORKFLOWS", "VendorWorkflow"]
