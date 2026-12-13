"""Implementaciones in-memory de todos los puertos.

Permiten probar los casos de uso sin Postgres, Stripe ni Firebase, y modelar con
precision los escenarios de concurrencia y de reintento de webhooks.
"""

from tests.fakes.auth_links import FakeAuthActionLinks
from tests.fakes.clock import FakeClock, SequentialIdGenerator, SequentialSecrets
from tests.fakes.email import FakeEmailSender
from tests.fakes.payments import FakePaymentGateway
from tests.fakes.phone_verification import FAKE_CODE, FakePhoneVerifier
from tests.fakes.repositories import (
    InMemoryAccessTokenRepository,
    InMemoryCategoryRepository,
    InMemoryCreditLedgerRepository,
    InMemoryFeatureFlagRepository,
    InMemoryInvoiceRepository,
    InMemoryLeadRepository,
    InMemoryOutboundEmailRepository,
    InMemoryPostalCodeRepository,
    InMemoryProcessedEventRepository,
    InMemoryProfessionalAccountRepository,
    InMemoryProfessionalRepository,
    InMemoryPurchaseRepository,
    InMemoryPurchaseReviewRepository,
    InMemoryRateLimiter,
    InMemorySubscriptionPriceRepository,
    InMemoryUnitOfWork,
    InMemoryUserRepository,
)
from tests.fakes.storage import FakeStorage
from tests.fakes.token_verifier import FakeTokenVerifier

__all__ = [
    "FAKE_CODE",
    "FakeAuthActionLinks",
    "FakeClock",
    "FakeEmailSender",
    "FakePaymentGateway",
    "FakePhoneVerifier",
    "FakeStorage",
    "FakeTokenVerifier",
    "InMemoryAccessTokenRepository",
    "InMemoryCategoryRepository",
    "InMemoryCreditLedgerRepository",
    "InMemoryFeatureFlagRepository",
    "InMemoryInvoiceRepository",
    "InMemoryLeadRepository",
    "InMemoryOutboundEmailRepository",
    "InMemoryPostalCodeRepository",
    "InMemoryProcessedEventRepository",
    "InMemoryProfessionalAccountRepository",
    "InMemoryProfessionalRepository",
    "InMemoryPurchaseRepository",
    "InMemoryPurchaseReviewRepository",
    "InMemoryRateLimiter",
    "InMemorySubscriptionPriceRepository",
    "InMemoryUnitOfWork",
    "InMemoryUserRepository",
    "SequentialIdGenerator",
    "SequentialSecrets",
]
