"""Excepciones de negocio.

Cada una lleva un `code` estable que el middleware de errores traduce a un status
HTTP y que el frontend usa para elegir el mensaje traducido. El dominio nunca
conoce HTTP: solo declara el codigo.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base de todos los errores de negocio."""

    code = "DOMAIN_ERROR"
    status = 400

    def __init__(self, message: str | None = None, **details: object) -> None:
        super().__init__(message or self.__class__.__doc__ or self.code)
        self.message = message or (self.__class__.__doc__ or self.code).strip()
        self.details = details


class NotFoundError(DomainError):
    """El recurso solicitado no existe."""

    code = "NOT_FOUND"
    status = 404


class ValidationError(DomainError):
    """Los datos recibidos no cumplen las reglas de negocio."""

    code = "VALIDATION_ERROR"
    status = 422


class PermissionDeniedError(DomainError):
    """No tienes permiso para realizar esta accion."""

    code = "PERMISSION_DENIED"
    status = 403


# --------------------------- Leads y compras -----------------------------


class LeadNotFoundError(NotFoundError):
    """La solicitud no existe o ya no esta disponible."""

    code = "LEAD_NOT_FOUND"


class LeadNotPurchasableError(DomainError):
    """La solicitud no esta disponible para compra."""

    code = "LEAD_NOT_PURCHASABLE"
    status = 409


class LeadCapReachedError(LeadNotPurchasableError):
    """Esta solicitud ya alcanzo el maximo de profesionales que pueden comprarla."""

    code = "LEAD_CAP_REACHED"


class LeadAlreadyPurchasedError(LeadNotPurchasableError):
    """Ya compraste el contacto de esta solicitud."""

    code = "LEAD_ALREADY_PURCHASED"


class CategoryMismatchError(LeadNotPurchasableError):
    """La solicitud no pertenece a ninguno de tus oficios."""

    code = "CATEGORY_MISMATCH"


class ContactLockedError(PermissionDeniedError):
    """Debes comprar el contacto antes de ver los datos del cliente."""

    code = "CONTACT_LOCKED"


class PurchaseNotFoundError(NotFoundError):
    """La compra no existe."""

    code = "PURCHASE_NOT_FOUND"


class PurchaseNotPayableError(DomainError):
    """La compra no se encuentra en un estado que admita confirmacion de pago."""

    code = "PURCHASE_NOT_PAYABLE"
    status = 409


# --------------------------- Perfiles y catalogo -------------------------


class ProfessionalProfileIncompleteError(DomainError):
    """Completa tu perfil (zona y oficios) antes de continuar."""

    code = "PROFILE_INCOMPLETE"
    status = 409


class ProfessionalNotApprovedError(DomainError):
    """Tu perfil todavia no esta aprobado: podras comprar contactos cuando lo validemos."""

    code = "PROFESSIONAL_NOT_APPROVED"
    status = 403


class ProfessionalRejectedError(DomainError):
    """Tu solicitud de alta fue rechazada."""

    code = "PROFESSIONAL_REJECTED"
    status = 403


class VerificationTransitionError(DomainError):
    """Ese cambio de estado de la validacion no es posible ahora."""

    code = "INVALID_VERIFICATION_TRANSITION"
    status = 409


class RejectionAwaitingPaymentError(DomainError):
    """El primer cobro de la recarga sigue en proceso: no se puede rechazar todavia.

    Un adeudo SEPA en proceso no se puede anular: se confirmaria despues del rechazo,
    abonando saldo a un rechazado sin que nadie lo reembolse.
    """

    code = "REJECTION_AWAITING_PAYMENT"
    status = 409


class VerificationLockedError(DomainError):
    """Estos datos ya se enviaron a revision y no se pueden cambiar."""

    code = "VERIFICATION_LOCKED"
    status = 409


class ProfessionalNotFoundError(NotFoundError):
    """El profesional no existe."""

    code = "PROFESSIONAL_NOT_FOUND"


class CategoryNotFoundError(NotFoundError):
    """La categoria de oficio no existe o esta inactiva."""

    code = "CATEGORY_NOT_FOUND"


class ServiceNotFoundError(NotFoundError):
    """El servicio no existe en esa categoria."""

    code = "SERVICE_NOT_FOUND"


class CatalogNameInvalidError(ValidationError):
    """El nombre es obligatorio, debe tener letras o numeros y no puede ser tan largo."""

    # `min`/`max` viajan en `details`: el frontend los pone en el texto traducido.
    code = "CATALOG_NAME_INVALID"


class FeaturedServiceNeedsImageError(ValidationError):
    """Un servicio destacado en la landing necesita su foto."""

    code = "FEATURED_SERVICE_NEEDS_IMAGE"


class CatalogImageTypeNotAllowedError(ValidationError):
    """La foto de un servicio debe ser JPG, PNG o WebP."""

    code = "CATALOG_IMAGE_TYPE_NOT_ALLOWED"


class CatalogImageTooLargeError(ValidationError):
    """La foto de un servicio supera el tamano maximo."""

    # `max` (en MB) viaja en `details`: el frontend lo pone en el texto traducido.
    code = "CATALOG_IMAGE_TOO_LARGE"


class CatalogSlugTakenError(DomainError):
    """Ya existe una categoria o un servicio con ese nombre."""

    code = "CATALOG_SLUG_TAKEN"
    status = 409


class CatalogItemInUseError(DomainError):
    """Hay solicitudes o profesionales que lo usan: desactivalo en vez de borrarlo."""

    code = "CATALOG_ITEM_IN_USE"
    status = 409


class UnknownPostalCodeError(ValidationError):
    """No reconocemos ese codigo postal."""

    code = "UNKNOWN_POSTAL_CODE"


class InvalidTaxIdError(ValidationError):
    """El NIF, NIE o CIF no es valido: revisa la letra o el digito de control."""

    code = "INVALID_TAX_ID"


class InvalidServiceError(ValidationError):
    """El servicio elegido no pertenece a la categoria de la solicitud."""

    code = "INVALID_SERVICE"


class PostalCodeNotCoveredError(ValidationError):
    """Todavia no damos servicio en ese codigo postal."""

    code = "POSTAL_CODE_NOT_COVERED"


class InvalidSalePriceError(ValidationError):
    """El precio de venta indicado no es valido."""

    code = "INVALID_SALE_PRICE"


class CurrencyMismatchError(ValidationError):
    """El precio debe estar en la misma divisa que el oficio."""

    code = "CURRENCY_MISMATCH"


class ConsentRequiredError(ValidationError):
    """Debes aceptar la politica de privacidad para publicar la solicitud."""

    code = "CONSENT_REQUIRED"


class InvalidPhoneError(ValidationError):
    """El telefono no tiene un formato valido."""

    code = "INVALID_PHONE"


class InvalidEmailError(ValidationError):
    """El email no tiene un formato valido."""

    code = "INVALID_EMAIL"


class ClientEmailRequiredError(ValidationError):
    """Un lead organico necesita el email del cliente (para avisarle de las compras)."""

    code = "CLIENT_EMAIL_REQUIRED"


class InvalidPostalCodeError(ValidationError):
    """El codigo postal no tiene un formato valido."""

    code = "INVALID_POSTAL_CODE"


class ClientNameRequiredError(ValidationError):
    """El nombre del cliente es obligatorio."""

    code = "CLIENT_NAME_REQUIRED"


class TitleLengthError(ValidationError):
    """El titulo no tiene una longitud valida."""

    # `min`/`max` viajan en `details`: el frontend los pone en el texto traducido.
    code = "TITLE_LENGTH_INVALID"


class DescriptionLengthError(ValidationError):
    """La descripcion no tiene una longitud valida."""

    code = "DESCRIPTION_LENGTH_INVALID"


class ConsentDateInFutureError(ValidationError):
    """La fecha del consentimiento no puede estar en el futuro."""

    code = "CONSENT_DATE_IN_FUTURE"


# --------------------------- Recarga y saldo -----------------------------


class SubscriptionNotAvailableError(DomainError):
    """La mensualidad todavia no esta disponible: el admin no ha fijado su importe."""

    code = "SUBSCRIPTION_NOT_AVAILABLE"
    status = 409


class SubscriptionRequiredError(DomainError):
    """Activa la recarga mensual para poder comprar contactos."""

    code = "SUBSCRIPTION_REQUIRED"
    status = 402


class SubscriptionAlreadyExistsError(DomainError):
    """Ya tienes una recarga mensual en curso. Gestionala desde tu cuenta."""

    code = "SUBSCRIPTION_ALREADY_EXISTS"
    status = 409


class CreditDebtOutstandingError(DomainError):
    """Una recarga tuya fue devuelta por el banco y tienes un importe pendiente.

    Se salda sola con la siguiente recarga cobrada.
    """

    code = "CREDIT_DEBT_OUTSTANDING"
    status = 402


class InsufficientCreditError(DomainError):
    """No tienes saldo suficiente para esta operacion."""

    code = "INSUFFICIENT_CREDIT"
    status = 409


class ProfessionalAccountNotFoundError(NotFoundError):
    """No encontramos la cuenta de recarga del profesional."""

    code = "ACCOUNT_NOT_FOUND"


class PhoneNotMobileError(ValidationError):
    """Para verificar el telefono por SMS hace falta un movil espanol."""

    code = "PHONE_NOT_MOBILE"


class PhoneNotVerifiedError(ValidationError):
    """El codigo de verificacion del telefono no es correcto o ha caducado."""

    code = "PHONE_NOT_VERIFIED"


class TooManyVerificationAttemptsError(DomainError):
    """Demasiados codigos pedidos para este telefono. Prueba mas tarde."""

    code = "TOO_MANY_VERIFICATION_ATTEMPTS"
    status = 429


class PhoneVerificationUnavailableError(DomainError):
    """No hemos podido enviar el SMS de verificacion."""

    code = "PHONE_VERIFICATION_UNAVAILABLE"
    status = 503


class EmailDeliveryUnavailableError(DomainError):
    """No hemos podido entregar el correo al proveedor de envio."""

    code = "EMAIL_DELIVERY_UNAVAILABLE"
    status = 503


class InvalidUnsubscribeTokenError(DomainError):
    """El enlace de baja no es valido: esta incompleto, manipulado o no es de ese aviso."""

    code = "INVALID_UNSUBSCRIBE_TOKEN"
    status = 400


class TooManyAuthEmailsError(DomainError):
    """Demasiados correos de cuenta pedidos. Prueba de nuevo mas tarde."""

    code = "TOO_MANY_AUTH_EMAILS"
    status = 429


class PaymentGatewayError(DomainError):
    """No hemos podido iniciar el pago. Intentalo de nuevo en unos minutos."""

    code = "PAYMENT_GATEWAY_ERROR"
    status = 503


class AuthenticationError(DomainError):
    """Credenciales invalidas o token expirado."""

    code = "UNAUTHENTICATED"
    status = 401


# ------------------------------- Roles ------------------------------------


class UserNotFoundError(NotFoundError):
    """El usuario no existe."""

    code = "USER_NOT_FOUND"


class CannotChangeOwnRoleError(DomainError):
    """Un admin no puede cambiar su propio rol: lo hace otro admin."""

    code = "CANNOT_CHANGE_OWN_ROLE"
    status = 409


class LastAdminError(DomainError):
    """No se puede degradar al ultimo admin: nadie podria gestionar la plataforma."""

    code = "LAST_ADMIN"
    status = 409


class FeatureDisabledError(NotFoundError):
    """Esta funcionalidad no esta disponible."""

    code = "FEATURE_DISABLED"


class AccessTokenNotFoundError(NotFoundError):
    """El token de acceso no existe o no es tuyo."""

    code = "ACCESS_TOKEN_NOT_FOUND"


class AccessTokenLimitError(DomainError):
    """Has alcanzado el maximo de tokens de acceso activos: revoca alguno."""

    code = "ACCESS_TOKEN_LIMIT"
    status = 409
    # `max` viaja en `details`: el frontend lo pone en el texto traducido.


__all__ = [
    "AccessTokenLimitError",
    "AccessTokenNotFoundError",
    "AuthenticationError",
    "CannotChangeOwnRoleError",
    "CatalogImageTooLargeError",
    "CatalogImageTypeNotAllowedError",
    "CatalogItemInUseError",
    "CatalogNameInvalidError",
    "CatalogSlugTakenError",
    "CategoryMismatchError",
    "CategoryNotFoundError",
    "ClientEmailRequiredError",
    "ClientNameRequiredError",
    "ConsentDateInFutureError",
    "ConsentRequiredError",
    "ContactLockedError",
    "CreditDebtOutstandingError",
    "CurrencyMismatchError",
    "DescriptionLengthError",
    "DomainError",
    "EmailDeliveryUnavailableError",
    "FeatureDisabledError",
    "FeaturedServiceNeedsImageError",
    "InsufficientCreditError",
    "InvalidEmailError",
    "InvalidPhoneError",
    "InvalidPostalCodeError",
    "InvalidSalePriceError",
    "InvalidServiceError",
    "InvalidTaxIdError",
    "InvalidUnsubscribeTokenError",
    "LastAdminError",
    "LeadAlreadyPurchasedError",
    "LeadCapReachedError",
    "LeadNotFoundError",
    "LeadNotPurchasableError",
    "NotFoundError",
    "PaymentGatewayError",
    "PermissionDeniedError",
    "PhoneNotMobileError",
    "PhoneNotVerifiedError",
    "PhoneVerificationUnavailableError",
    "PostalCodeNotCoveredError",
    "ProfessionalAccountNotFoundError",
    "ProfessionalNotApprovedError",
    "ProfessionalNotFoundError",
    "ProfessionalProfileIncompleteError",
    "ProfessionalRejectedError",
    "PurchaseNotFoundError",
    "PurchaseNotPayableError",
    "RejectionAwaitingPaymentError",
    "ServiceNotFoundError",
    "SubscriptionAlreadyExistsError",
    "SubscriptionNotAvailableError",
    "SubscriptionRequiredError",
    "TitleLengthError",
    "TooManyAuthEmailsError",
    "TooManyVerificationAttemptsError",
    "UnknownPostalCodeError",
    "UserNotFoundError",
    "ValidationError",
    "VerificationLockedError",
    "VerificationTransitionError",
]
