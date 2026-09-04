"""Registry of ATS names and their complete-catalogue fetcher classes."""

from .amazon import AmazonFetcher
from .apple import AppleFetcher
from .ashby import AshbyFetcher
from .bamboohr import BambooHRFetcher
from .eightfold import EightfoldFetcher
from .generic import GenericFetcher
from .google import GoogleFetcher
from .greenhouse import GreenhouseFetcher
from .lever import LeverFetcher
from .meta import MetaFetcher
from .oracle import OracleFetcher
from .personio import PersonioFetcher
from .pinpoint import PinpointFetcher
from .phenom import PhenomFetcher
from .recruitee import RecruiteeFetcher
from .salesforce import SalesforceFetcher
from .smartrecruiters import SmartRecruitersFetcher
from .successfactors import SuccessFactorsFetcher
from .talentbrew import TalentBrewFetcher
from .tiktok import TikTokFetcher
from .teamtailor import TeamtailorFetcher
from .uber import UberFetcher
from .workable import WorkableFetcher
from .workday import WorkdayFetcher


class ATSFetcherRegistry:
    """Resolve a detected ATS name to its dedicated fetcher implementation."""

    _FETCHER_CLASSES = {
        "greenhouse": GreenhouseFetcher,
        "lever": LeverFetcher,
        "ashby": AshbyFetcher,
        "workday": WorkdayFetcher,
        "eightfold": EightfoldFetcher,
        "successfactors": SuccessFactorsFetcher,
        "workable": WorkableFetcher,
        "smartrecruiters": SmartRecruitersFetcher,
        "oracle": OracleFetcher,
        "recruitee": RecruiteeFetcher,
        "personio": PersonioFetcher,
        "bamboohr": BambooHRFetcher,
        "teamtailor": TeamtailorFetcher,
        "pinpoint": PinpointFetcher,
        "talentbrew": TalentBrewFetcher,
        "apple": AppleFetcher,
        "uber": UberFetcher,
        "amazon": AmazonFetcher,
        "meta": MetaFetcher,
        "google": GoogleFetcher,
        "tiktok": TikTokFetcher,
        "salesforce": SalesforceFetcher,
        "phenom": PhenomFetcher,
    }

    @classmethod
    def classes(cls) -> dict:
        """Return a copy so callers cannot mutate the process-wide registry."""
        return dict(cls._FETCHER_CLASSES)

    @classmethod
    def resolve(cls, ats_type: str):
        """Return the fallback generic fetcher when no dedicated adapter exists."""
        return cls._FETCHER_CLASSES.get(ats_type, GenericFetcher)
